import assert from 'node:assert/strict';
import { test } from 'node:test';
import { readFileSync } from 'node:fs';

const source = (name: string) => readFileSync(new URL(name, import.meta.url), 'utf8');
test('case editor exposes basic/execution/validation groups and explicit safe-draft choices', () => {
  const text = source('./CaseEditor.tsx');
  for (const fragment of [
    '<legend>基础信息</legend>',
    '<legend>执行配置</legend>',
    '<legend>校验与提取</legend>',
    '<summary>高级：断言 JSON</summary>',
    '<summary>高级：提取 JSON</summary>',
    '恢复基础草稿',
    '保留基础草稿并关闭',
    '清除基础草稿并关闭',
    'dirty={dirty}',
  ])
    assert.ok(text.includes(fragment), fragment);
});
test('settings separates daily AI configuration from operations and guards dirty state', () => {
  const text = source('./Settings.tsx');
  for (const fragment of ['useUnsavedChanges(', 'setBaseline(', '<summary>运维与企业集成</summary>', '日常 AI 配置'])
    assert.ok(text.includes(fragment), fragment);
  assert.equal(/localStorage|sessionStorage/.test(text), false);
});
test('quick request guards its edited request draft against unsaved navigation', () => {
  const text = source('./QuickRequest.tsx');
  for (const fragment of [
    'editSnapshot({ environmentId, method, url, headers, body, timeout })',
    'useUnsavedChanges(dirty',
    'setBaseline(',
    '{ silent: true }',
  ])
    assert.ok(text.includes(fragment), fragment);
  const storeText = source('./store.tsx');
  for (const fragment of ['options?: { silent?: boolean }', 'if (!options?.silent) notify(']) assert.ok(storeText.includes(fragment), fragment);
  const safetyText = source('./editingSafety.ts');
  for (const fragment of [
    "window.addEventListener('popstate', handlePopState)",
    'event.stopImmediatePropagation()',
    'window.history.go(lastHistoryIndex - current)',
  ])
    assert.ok(safetyText.includes(fragment), fragment);
});
test('import page and its subforms guard pasted import content against unsaved navigation', () => {
  const pageText = source('./ImportPostman.tsx');
  for (const fragment of [
    'editSnapshot({ importType, text, envText, systemId, moduleId })',
    'editSnapshot({ text, systemId })',
    'useUnsavedChanges(dirty, { busy })',
    'useUnsavedChanges(active && dirty',
    'onImported={markImported}',
  ])
    assert.ok(pageText.includes(fragment), fragment);
  const openApiText = source('./ImportOpenApi.tsx');
  for (const fragment of [
    'editSnapshot({ text, url, keys, systemChoice })',
    'useUnsavedChanges(active && dirty, { busy })',
    'onImported: () => void',
  ])
    assert.ok(openApiText.includes(fragment), fragment);
});
test('environment surface has name-based caution, configuration gap labels and actual address', () => {
  const text = source('./Environments.tsx');
  for (const fragment of [
    '名称含生产 / prod',
    '不能据此确认是真正生产环境',
    '待补充变量 / 密钥',
    'env.baseUrl',
    'useUnsavedChanges(',
    'dirty={dirty}',
  ])
    assert.ok(text.includes(fragment), fragment);
});

import * as safety from './editingSafety.ts';

test('close protection blocks busy work and asks only for actual changes', () => {
  assert.equal(typeof safety.allowLeave, 'function');
  let confirmations = 0;
  const confirm = () => {
    confirmations++;
    return false;
  };
  assert.equal(safety.allowLeave({ dirty: false, busy: false }, confirm), true);
  assert.equal(safety.allowLeave({ dirty: true, busy: true }, confirm), false);
  assert.equal(confirmations, 0);
  assert.equal(safety.allowLeave({ dirty: true, busy: false }, confirm), false);
  assert.equal(confirmations, 1);
  assert.equal(
    safety.allowLeave({ dirty: true, busy: false }, () => true),
    true,
  );
});

test('router guard cancels before push/replace/go and restores methods without history repair', () => {
  assert.equal(typeof safety.guardNavigator, 'function');
  const calls: unknown[][] = [];
  const navigator = {
    push(...args: unknown[]) {
      calls.push(['push', ...args]);
    },
    replace(...args: unknown[]) {
      calls.push(['replace', ...args]);
    },
    go(...args: unknown[]) {
      calls.push(['go', ...args]);
    },
  };
  const originals = { ...navigator };
  let dirty = true;
  let accepted = false;
  let confirmations = 0;
  const detach = safety.guardNavigator(
    navigator,
    () => ({ dirty, busy: false }),
    () => {
      confirmations++;
      return accepted;
    },
  );
  navigator.push('/cases', { source: 'test' }, { preventScrollReset: true });
  navigator.replace('/settings');
  navigator.go(-1);
  assert.deepEqual(calls, []);
  accepted = true;
  navigator.push('/cases', { source: 'test' }, { preventScrollReset: true });
  assert.deepEqual(calls, [['push', '/cases', { source: 'test' }, { preventScrollReset: true }]]);
  dirty = false;
  navigator.go(-1);
  assert.equal(confirmations, 4);
  detach();
  assert.deepEqual(navigator, originals);
});

test('nested guards confirm once, busy wins, out-of-order cleanup remains guarded', () => {
  assert.equal(typeof safety.guardNavigator, 'function');
  let calls = 0;
  let confirmations = 0;
  let busy = true;
  const navigator = {
    push() {
      calls++;
    },
    replace() {},
    go() {},
  };
  const original = navigator.push;
  const confirm = () => {
    confirmations++;
    return true;
  };
  const removeOuter = safety.guardNavigator(navigator, () => ({ dirty: true, busy: false }), confirm);
  const removeInner = safety.guardNavigator(navigator, () => ({ dirty: true, busy }), confirm);
  navigator.push();
  assert.equal(calls, 0);
  assert.equal(confirmations, 0);
  busy = false;
  navigator.push();
  assert.equal(calls, 1);
  assert.equal(confirmations, 1);
  removeOuter();
  navigator.push();
  assert.equal(confirmations, 2);
  removeInner();
  assert.equal(navigator.push, original);
});

test('safe draft serializes and restores only explicit basic metadata', () => {
  assert.equal(typeof safety.encodeCaseDraft, 'function');
  const input = {
    title: '支付检查',
    systemId: 's1',
    moduleId: 'm1',
    type: 'API',
    priority: 'P1',
    request: { headers: { Authorization: 'secret' }, body: 'secret' },
    browserSteps: [{ action: 'fill', value: 'secret' }],
    steps: 'secret',
    expected: 'secret',
    tags: ['secret'],
    secrets: { token: 'secret' },
    apiKey: 'secret',
  };
  const encoded = safety.encodeCaseDraft(input);
  assert.equal(encoded.includes('secret'), false);
  assert.deepEqual(safety.decodeCaseDraft(encoded), { title: '支付检查', systemId: 's1', moduleId: 'm1', type: 'API', priority: 'P1' });
  const tampered = JSON.stringify({ version: 1, metadata: { ...input, request: { body: 'injected' } } });
  assert.equal(JSON.stringify(safety.decodeCaseDraft(tampered)).includes('injected'), false);
  assert.equal(safety.decodeCaseDraft('{broken'), null);
  assert.equal(safety.decodeCaseDraft(JSON.stringify({ version: 1, metadata: { ...input, type: 'OTHER' } })), null);
  assert.equal(safety.decodeCaseDraft(JSON.stringify({ version: 2, metadata: input })), null);
  assert.equal(safety.decodeCaseDraft(JSON.stringify({ version: 1, metadata: { ...input, type: ['API'] } })), null);
  assert.equal(safety.decodeCaseDraft(JSON.stringify({ version: 1, metadata: { ...input, priority: ['P1'] } })), null);
});

test('form snapshots compare values, include unchecked controls, and ignore disabled state', () => {
  assert.equal(typeof safety.formSnapshot, 'function');
  const controls = [
    { tagName: 'INPUT', type: 'text', value: 'initial', name: '', disabled: false },
    { tagName: 'INPUT', type: 'checkbox', value: 'on', checked: false },
    { tagName: 'SELECT', multiple: true, selectedOptions: [{ value: 'one' }] },
  ];
  const root = { querySelectorAll: () => controls } as unknown as HTMLElement;
  const baseline = safety.formSnapshot(root);
  controls[0].disabled = true;
  assert.equal(safety.formSnapshot(root), baseline);
  controls[0].value = 'changed';
  assert.notEqual(safety.formSnapshot(root), baseline);
  controls[0].value = 'initial';
  assert.equal(safety.formSnapshot(root), baseline);
  controls[1].checked = true;
  assert.notEqual(safety.formSnapshot(root), baseline);
});

test('parent modal snapshot ignores controls belonging to a nested dialog', () => {
  const root = { tagName: 'DIALOG', querySelectorAll: () => controls } as unknown as HTMLElement;
  const controls = [
    { tagName: 'INPUT', type: 'text', value: 'outer', closest: () => root },
    { tagName: 'INPUT', type: 'text', value: 'inner', closest: () => ({}) },
  ];
  const baseline = safety.formSnapshot(root);
  controls[1].value = 'changed';
  assert.equal(safety.formSnapshot(root), baseline);
});

test('structured assertion expected values preserve JSON types and reject invalid literals', () => {
  assert.equal(typeof safety.parseAssertionExpected, 'function');
  for (const value of [1, false, '2', null, { nested: [1, true] }, [null, 'value']]) {
    assert.deepEqual(safety.parseAssertionExpected('json', JSON.stringify(value)), value);
  }
  assert.equal(safety.parseAssertionExpected('status', '201'), 201);
  assert.equal(safety.parseAssertionExpected('contains', 'false'), 'false');
  for (const text of ['', 'plain text', '{', 'true false', '1e400', '{"value":1e400}']) {
    assert.throws(() => safety.parseAssertionExpected('json', text));
  }
});

test('semantic snapshots ignore object key order and JSON whitespace but retain invalid input', () => {
  assert.equal(typeof safety.editSnapshot, 'function');
  assert.equal(safety.editSnapshot({ a: 1, b: [2] }), safety.editSnapshot({ b: [2], a: 1 }));
  assert.deepEqual(safety.jsonEditorValue(' { "x": 1 } '), { x: 1 });
  assert.equal(safety.jsonEditorValue('{invalid'), '{invalid');
  assert.notEqual(safety.editSnapshot({ title: '' }), safety.editSnapshot({ title: 'x' }));
});
