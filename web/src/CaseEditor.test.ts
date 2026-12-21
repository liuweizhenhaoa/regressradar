import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { test } from 'node:test';
import ts from 'typescript';
import * as safety from './editingSafety.ts';
import * as domain from './domain.ts';
import type { Assertion, TestCase } from './types.ts';

// Execute the actual component handlers without a DOM, browser, or extra packages.
// Only React hooks and UI/store boundaries are substituted; parsing/validation are real.
type Props = Record<string, any>;
type Element = { type: string | ((props: Props) => Element); props: Props };
const compiled = ts.transpileModule(readFileSync(new URL('./CaseEditor.tsx', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 },
}).outputText;
const rowEditorsCompiled = ts.transpileModule(readFileSync(new URL('./rowEditors.tsx', import.meta.url), 'utf8'), {
  compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022 },
}).outputText;
const basicDraft = { title: '草稿 A', systemId: 's1', moduleId: 'm1', type: 'API', priority: 'P1' };
const originalDraft = JSON.stringify({ version: 1, metadata: basicDraft }, null, 4);
const validItem = (assertions: Assertion[]): TestCase => ({
  id: 'case1',
  title: '测试用例',
  systemId: 's1',
  type: 'API',
  priority: 'P1',
  tags: [],
  steps: '',
  expected: '',
  automation: 'http',
  request: { method: 'GET', url: '/check', headers: {}, body: '', timeout: 30 },
  assertions,
  extract: [],
  browserSteps: [],
});

function editor(
  {
    item,
    draft = null,
    suggestions = null,
    suggestionError = '',
  }: { item?: TestCase; draft?: string | null; suggestions?: unknown; suggestionError?: string } = {},
) {
  const hookStates = new Map<string, unknown[]>();
  let active: unknown[] = [];
  let cursor = 0;
  const useState = (initial: unknown) => {
    const index = cursor++;
    const state = active;
    if (!(index in state)) state[index] = typeof initial === 'function' ? initial() : initial;
    return [
      state[index],
      (next: unknown) => {
        state[index] = typeof next === 'function' ? next(state[index]) : next;
      },
    ];
  };
  const storage = new Map<string, string>();
  if (draft !== null) storage.set(safety.CASE_DRAFT_KEY, draft);
  const writes: string[] = [];
  const prompts: string[] = [];
  const saved: TestCase[] = [];
  let accepted = false;
  let closed = 0;
  let released = 0;
  let error = '';
  let pending: Promise<void> = Promise.resolve();
  const apiCalls: string[] = [];
  const ui = Object.fromEntries(
    ['Alert', 'Button', 'EditableTitle', 'Field', 'FormFooter', 'Modal', 'SelectField', 'TextArea', 'TextField'].map((name) => [
      name,
      name,
    ]),
  );
  const modules: Props = {
    react: { useState, useEffect: () => {}, useRef: (initial: unknown) => useState(() => ({ current: initial }))[0] },
    'react/jsx-runtime': {
      jsx: (type: Element['type'], props: Props) => ({ type, props }),
      jsxs: (type: Element['type'], props: Props) => ({ type, props }),
      Fragment: 'Fragment',
    },
    'lucide-react': { Plus: 'Plus', Trash2: 'Trash2' },
    './editingSafety': safety,
    './domain': domain,
    './ui': {
      ...ui,
      options: (values: string[]) => values,
      useUnsavedChanges: () => () => {
        released++;
      },
    },
    './store': {
      useData: () => ({
        systems: [{ id: 's1', name: '系统' }],
        modules: [{ id: 'm1', systemId: 's1', domainId: 'd1' }],
        domains: [],
        cases: [],
        scenarios: [],
        environments: [],
      }),
      useStore: () => ({
        save: async (_entity: string, payload: TestCase) => {
          saved.push(payload);
          return payload;
        },
        notify: () => {},
      }),
      useAction: () => ({
        busy: false,
        error,
        setError: (value: string) => {
          error = value;
        },
        act: (fn: () => Promise<void>) => {
          error = '';
          pending = fn().catch((e: Error) => {
            error = e.message;
          });
          return pending;
        },
      }),
    },
    './api': {
      api: async (path: string) => {
        apiCalls.push(path);
        if (suggestionError) throw new Error(suggestionError);
        return suggestions;
      },
    },
  };
  const exports: Props = {};
  const requireShim = (name: string) => {
    assert.ok(name in modules, `unexpected dependency: ${name}`);
    return modules[name];
  };
  // 结构化行编辑器已抽到 rowEditors.tsx：用同一套 hook / UI 替身真实执行，不跳过解析逻辑。
  const rowEditorsExports: Props = {};
  modules['./rowEditors'] = rowEditorsExports;
  new Function('require', 'exports', rowEditorsCompiled)(requireShim, rowEditorsExports);
  new Function('require', 'exports', 'localStorage', 'window', compiled)(
    requireShim,
    exports,
    {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, value: string) => {
        writes.push(value);
        storage.set(key, value);
      },
      removeItem: (key: string) => storage.delete(key),
    },
    {
      confirm: (message: string) => {
        prompts.push(message);
        return accepted;
      },
    },
  );
  function renderComponent(component: (props: Props) => Element, props: Props, path: string): Element {
    active = hookStates.get(path) || [];
    hookStates.set(path, active);
    cursor = 0;
    return component(props);
  }
  function visit(node: unknown, path: string, result: Element[]) {
    if (Array.isArray(node)) {
      node.forEach((child, i) => visit(child, `${path}.${i}`, result));
      return;
    }
    if (!node || typeof node !== 'object' || !('props' in node)) return;
    const element = node as Element;
    if (typeof element.type === 'function') {
      visit(renderComponent(element.type, element.props, path), `${path}.rendered`, result);
      return;
    }
    result.push(element);
    visit(element.props.children, `${path}.children`, result);
    if (element.props.heading) visit(element.props.heading, `${path}.heading`, result);
  }
  const elements = () => {
    const result: Element[] = [];
    visit(
      renderComponent(
        exports.CaseEditor,
        {
          item,
          onClose: () => {
            closed++;
          },
        },
        'editor',
      ),
      'root',
      result,
    );
    return result;
  };
  const find = (predicate: (e: Element) => boolean) => {
    const result = elements().find(predicate);
    assert.ok(result, 'expected editor control');
    return result.props;
  };
  const button = (label: string) => find((e) => e.type === 'Button' && e.props.children === label);
  const field = (label: string) => find((e) => e.props.label === label);
  const input = (label: string) => find((e) => e.props['aria-label'] === label);
  return {
    storage,
    writes,
    prompts,
    saved,
    apiCalls,
    elements,
    button,
    field,
    input,
    settle: () => pending,
    accept: (value: boolean) => {
      accepted = value;
    },
    close: () => {
      const modal = find((e) => e.type === 'Modal' && ['新建分支用例', '编辑分支用例'].includes(e.props.title));
      (modal.dirty && modal.onDirtyClose ? modal.onDirtyClose : modal.onClose)();
    },
    submit: async () => {
      find((e) => e.type === 'form').onSubmit({ preventDefault() {} });
      await pending;
    },
    get closed() {
      return closed;
    },
    get released() {
      return released;
    },
    get error() {
      return error;
    },
    get dirty() {
      return find((e) => e.type === 'Modal' && ['新建分支用例', '编辑分支用例'].includes(e.props.title)).dirty;
    },
  };
}

test('stale full JSON asks before replacing newer form edits and preserves both on cancel', async () => {
  const view = editor({ item: validItem([]) });
  view.button('读取当前表单').onClick();
  const payload = JSON.parse(view.field('完整用例 JSON').value);
  payload.priority = 'P0';
  view.field('请求 URL *').onChange('/newer-request');
  view.field('完整用例 JSON').onChange(JSON.stringify(payload));
  view.button('应用到表单').onClick();
  assert.equal(view.prompts.length, 1);
  assert.equal(view.field('请求 URL *').value, '/newer-request');
  assert.equal(view.field('完整用例 JSON').value, JSON.stringify(payload));
  await view.submit();
  assert.equal(view.saved.length, 0);
  view.accept(true);
  view.button('应用到表单').onClick();
  assert.equal(view.field('请求 URL *').value, '/check');
  payload.priority = 'P2';
  view.field('完整用例 JSON').onChange(JSON.stringify(payload));
  view.button('应用到表单').onClick();
  assert.equal(view.prompts.length, 2, 'applying JSON again without intervening form changes needs no confirmation');
  await view.submit();
  assert.equal(view.saved[0].priority, 'P2');
});

test('unchanged tags containing separators survive ordinary editing', async () => {
  const view = editor({ item: { ...validItem([]), tags: ['smoke,payment', 'two words'] } });
  view.field('用例标题').onChange('新标题');
  await view.submit();
  assert.deepEqual(view.saved[0].tags, ['smoke,payment', 'two words']);
});

test('full JSON tags round trip and explicit tag text changes still split', async () => {
  const view = editor({ item: validItem([]) });
  view.button('读取当前表单').onClick();
  const payload = JSON.parse(view.field('完整用例 JSON').value);
  payload.tags = ['smoke,payment'];
  view.field('完整用例 JSON').onChange(JSON.stringify(payload));
  view.button('应用到表单').onClick();
  await view.submit();
  assert.deepEqual(view.saved[0].tags, ['smoke,payment']);
  view.field('标签').onChange('smoke, updated');
  await view.submit();
  assert.deepEqual(view.saved[1].tags, ['smoke', 'updated']);
});

function changeExpected(view: ReturnType<typeof editor>, text: string, row = 1) {
  view.input(`断言 ${row} 期望值`).onChange({ target: { value: text } });
}
function assertionsOf(view: ReturnType<typeof editor>): Assertion[] {
  return JSON.parse(view.field('断言 · JSON 数组').value);
}

test('keeping an untouched new form preserves draft A byte-for-byte without writing or confirming', () => {
  const view = editor({ draft: originalDraft });
  assert.equal(view.dirty, false);
  view.close();
  view.button('保留基础草稿并关闭').onClick();
  assert.equal(view.storage.get(safety.CASE_DRAFT_KEY), originalDraft);
  assert.deepEqual(view.writes, []);
  assert.deepEqual(view.prompts, []);
  assert.equal(view.closed, 1);
  assert.equal(view.released, 1);
});

test('cancelling a changed-form draft overwrite keeps draft A and the editor open', () => {
  const view = editor({ draft: originalDraft });
  view.field('用例标题').onChange('草稿 B');
  assert.equal(view.dirty, true);
  view.close();
  view.button('保留基础草稿并关闭').onClick();
  assert.equal(view.prompts.length, 1);
  assert.match(view.prompts[0], /替换|覆盖/);
  assert.equal(view.storage.get(safety.CASE_DRAFT_KEY), originalDraft);
  assert.deepEqual(view.writes, []);
  assert.equal(view.closed, 0);
  assert.equal(view.released, 0);
  assert.equal(view.field('用例标题').value, '草稿 B');
  assert.equal(
    view.elements().some((e) => e.props.title === '关闭前处理基础草稿'),
    false,
  );
});

test('confirming a changed-form overwrite saves only safe metadata then closes', () => {
  const view = editor({ draft: originalDraft });
  view.field('用例标题').onChange('草稿 B');
  view.field('请求体').onChange('secret-do-not-store');
  view.accept(true);
  view.close();
  view.button('保留基础草稿并关闭').onClick();
  assert.equal(view.prompts.length, 1);
  assert.equal(safety.decodeCaseDraft(view.storage.get(safety.CASE_DRAFT_KEY)!)?.title, '草稿 B');
  assert.equal(view.writes.length, 1);
  assert.equal(view.writes[0].includes('secret-do-not-store'), false);
  assert.equal(view.closed, 1);
  assert.equal(view.released, 1);
});

test('keeping with no existing draft creates a basic draft without an overwrite prompt', () => {
  const view = editor();
  view.field('用例标题').onChange('新草稿');
  view.close();
  view.button('保留基础草稿并关闭').onClick();
  assert.equal(safety.decodeCaseDraft(view.storage.get(safety.CASE_DRAFT_KEY)!)?.title, '新草稿');
  assert.equal(view.prompts.length, 0);
  assert.equal(view.closed, 1);
});

test('unapplied full JSON blocks saving and export until applied', async () => {
  const view = editor({ item: validItem([{ type: 'status', expected: 200 }]) });
  view.button('读取当前表单').onClick();
  const raw = JSON.parse(view.field('完整用例 JSON').value);
  raw.title = 'JSON 修改后的标题';
  const edited = JSON.stringify(raw);
  view.field('完整用例 JSON').onChange(edited);
  await view.submit();
  assert.equal(view.saved.length, 0);
  assert.equal(view.closed, 0);
  assert.match(view.error, /完整用例 JSON.*尚未应用/);
  view.button('读取当前表单').onClick();
  assert.equal(view.field('完整用例 JSON').value, edited);
  view.button('应用到表单').onClick();
  assert.equal(view.field('用例标题').value, raw.title);
  await view.submit();
  assert.equal(view.error, '');
  assert.equal(view.saved[0].title, raw.title);
});

test('invalid full JSON stays pending until explicitly discarded', async () => {
  const view = editor({ item: validItem([{ type: 'status', expected: 200 }]) });
  view.field('完整用例 JSON').onChange('{');
  view.button('应用到表单').onClick();
  await view.submit();
  assert.equal(view.saved.length, 0);
  view.button('放弃 JSON 修改').onClick();
  await view.submit();
  assert.equal(view.error, '');
  assert.equal(view.saved[0].title, '测试用例');
});

for (const [initial, literal, expected] of [
  [1, '2', 2],
  [true, 'false', false],
  ['old', '"2"', '2'],
  [null, 'null', null],
  [{ old: 1 }, '{"next":[2,false,null]}', { next: [2, false, null] }],
  [[1], '[2,"x",true]', [2, 'x', true]],
] as [unknown, string, unknown][]) {
  test(`JSON assertion literal ${literal} round-trips through rows, raw JSON and saved payload`, async () => {
    const view = editor({ item: validItem([{ type: 'json', path: 'data.value', expected: initial }]) });
    assert.equal(view.input('断言 1 期望值').value, JSON.stringify(initial));
    changeExpected(view, literal);
    assert.deepEqual(assertionsOf(view)[0].expected, expected);
    view.field('断言 · JSON 数组').onChange(JSON.stringify([{ type: 'json', path: 'data.other', expected }]));
    assert.equal(view.input('断言 1 期望值').value, JSON.stringify(expected));
    await view.submit();
    assert.equal(view.error, '');
    assert.equal(view.saved.length, 1);
    assert.deepEqual(view.saved[0].assertions, [{ type: 'json', path: 'data.other', expected }]);
  });
}

for (const literal of ['', '{', 'tru', 'unquoted', '1.']) {
  test(`invalid JSON literal ${JSON.stringify(literal)} remains editable and blocks save/export`, async () => {
    const view = editor({ item: validItem([{ type: 'json', path: 'value', expected: 1 }]) });
    changeExpected(view, literal);
    assert.equal(view.input('断言 1 期望值').value, literal);
    assert.equal(view.input('断言 1 期望值')['aria-invalid'], true);
    assert.equal(view.dirty, true);
    view.button('读取当前表单').onClick();
    assert.match(view.error, /断言 1.*JSON/);
    assert.equal(view.field('完整用例 JSON').value, '');
    await view.submit();
    assert.equal(view.saved.length, 0);
    assert.equal(view.closed, 0);
    assert.equal(view.released, 0);
    assert.match(view.error, /断言 1.*JSON/);
    changeExpected(view, '2');
    await view.submit();
    assert.equal(view.error, '');
    assert.equal(view.saved[0].assertions[0].expected, 2);
  });
}

test('status stays numeric and contains stays textual when using structured inputs', async () => {
  const view = editor({
    item: validItem([
      { type: 'status', expected: 200 },
      { type: 'contains', expected: 'ok' },
    ]),
  });
  changeExpected(view, '201');
  changeExpected(view, 'false', 2);
  await view.submit();
  assert.deepEqual(view.saved[0].assertions, [
    { type: 'status', expected: 201 },
    { type: 'contains', expected: 'false' },
  ]);
});

test('an invalid row survives other row changes/deletion, and replacing raw JSON clears it', async () => {
  const view = editor({
    item: validItem([
      { type: 'status', expected: 200 },
      { type: 'json', path: 'value', expected: true },
    ]),
  });
  changeExpected(view, '{', 2);
  changeExpected(view, '201');
  view.input('删除断言 1').onClick();
  assert.equal(view.input('断言 1 期望值').value, '{');
  await view.submit();
  assert.equal(view.saved.length, 0);
  view.field('断言 · JSON 数组').onChange('[{"type":"json","path":"value","expected":false}]');
  assert.equal(view.input('断言 1 期望值').value, 'false');
  await view.submit();
  assert.equal(view.error, '');
  assert.equal(view.saved[0].assertions[0].expected, false);
});

test('changing assertion type clears its invalid literal and uses the new type default', async () => {
  const view = editor({ item: validItem([{ type: 'json', path: 'value', expected: true }]) });
  changeExpected(view, '{');
  view.input('断言 1 类型').onChange({ target: { value: 'status' } });
  await view.submit();
  assert.equal(view.error, '');
  assert.deepEqual(view.saved[0].assertions, [{ type: 'status', expected: 200 }]);
});

test('invalid HTTP timeout shows a Chinese inline error and blocks submit before saving', async () => {
  const view = editor({ item: validItem([]) });
  const timeoutField = () =>
    view.elements().find((element) => element.type === 'Field' && element.props.label === '超时（秒）');
  const field = timeoutField();
  assert.ok(field);
  assert.equal(field.props.error, '');
  const input = field.props.children;
  assert.equal(input.props.min, 1);
  assert.equal(input.props.max, 60);
  input.props.onChange({ target: { value: '121' } });
  const invalidField = timeoutField();
  assert.ok(invalidField);
  assert.equal(invalidField.props.error, domain.TIMEOUT_SECONDS_ERROR);
  assert.equal(invalidField.props.children.props['aria-invalid'], true);
  await view.submit();
  assert.equal(view.saved.length, 0);
  assert.equal(view.closed, 0);
  assert.equal(view.error, '', 'invalid timeout stays inline without duplicating a top alert');
  invalidField.props.children.props.onChange({ target: { value: '60' } });
  assert.equal(timeoutField()?.props.error, '');
  assert.equal(view.error, '');
  await view.submit();
  assert.equal(view.error, '');
  assert.equal(view.saved.length, 1);
  assert.equal(view.saved[0].request.timeout, 60);
});

test('changing timeout clears a stale timeout error from the top alert', async () => {
  const view = editor({ item: validItem([]) });
  const raw = { ...validItem([]), id: undefined, request: { ...validItem([]).request, timeout: 121 } };
  view.field('完整用例 JSON').onChange(JSON.stringify(raw));
  view.button('应用到表单').onClick();
  assert.match(view.error, /1–60 秒/);
  const timeoutInput = () =>
    view.elements().find((element) => element.type === 'Field' && element.props.label === '超时（秒）')?.props.children;
  timeoutInput().props.onChange({ target: { value: '60' } });
  assert.equal(view.error, '');
  assert.equal(view.elements().find((element) => element.type === 'Field' && element.props.label === '超时（秒）')?.props.error, '');
});

const suggestionPayload = {
  caseId: 'case1',
  runId: 'run-9',
  runName: '任务 run-9',
  executedAt: '2026-12-20T12:00:00+00:00',
  responseStatus: 200,
  businessCode: 40000,
  suggestions: [
    { type: 'status', expected: 200, op: 'eq', source: 'run:run-9' },
    { type: 'json', path: 'code', expected: 40000, op: 'eq', source: 'run:run-9' },
  ],
  note: '建议取自最近一次执行的实际响应，代表当前行为而非确认契约；请人工核对后保存，并按需移除「断言待校验」标签。',
};

test('suggest assertions from last run fills rows with source markers and saves them', async () => {
  const view = editor({ item: validItem([]), suggestions: suggestionPayload });
  view.button('按最近执行建议断言').onClick();
  await view.settle();
  assert.deepEqual(view.apiCalls, ['/cases/case1/assertion-suggestions']);
  assert.equal(view.error, '');
  assert.equal(view.field('断言 · JSON 数组').value, domain.pretty(suggestionPayload.suggestions));
  assert.equal(view.input('断言 2 路径').value, 'code');
  const notice = view.elements().find((e) => e.type === 'Alert' && e.props.type === 'info' && String(e.props.children).includes('run-9'));
  assert.ok(notice, 'expected suggestion notice');
  assert.match(String(notice.props.children), /断言待校验/);
  assert.match(String(notice.props.children), /当前行为/);
  assert.equal(view.dirty, true);
  await view.submit();
  assert.deepEqual(view.saved[0].assertions, suggestionPayload.suggestions);
});

test('editing a suggested row keeps its source marker', async () => {
  const view = editor({ item: validItem([]), suggestions: suggestionPayload });
  view.button('按最近执行建议断言').onClick();
  await view.settle();
  view.input('断言 2 期望值').onChange({ target: { value: '0' } });
  const rows = JSON.parse(view.field('断言 · JSON 数组').value);
  assert.equal(rows[1].expected, 0);
  assert.equal(rows[1].source, 'run:run-9');
});

test('suggestion fetch failure surfaces the error and keeps current assertions', async () => {
  const view = editor({
    item: validItem([{ type: 'status', expected: 200 }]),
    suggestionError: '该用例尚无带响应的执行记录，请先执行一次再获取断言建议。',
  });
  view.button('按最近执行建议断言').onClick();
  await view.settle();
  assert.match(view.error, /尚无带响应的执行记录/);
  assert.deepEqual(JSON.parse(view.field('断言 · JSON 数组').value), [{ type: 'status', expected: 200 }]);
});

test('suggestion button only appears for saved http cases', () => {
  const hasButton = (view: ReturnType<typeof editor>) =>
    view.elements().some((e) => e.type === 'Button' && e.props.children === '按最近执行建议断言');
  assert.equal(hasButton(editor({})), false);
  assert.equal(hasButton(editor({ item: { ...validItem([]), automation: 'browser' } })), false);
  assert.equal(hasButton(editor({ item: validItem([]) })), true);
});
