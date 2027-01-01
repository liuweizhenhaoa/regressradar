import { useEffect, useRef, useState } from 'react';
import { CASE_DRAFT_KEY, decodeCaseDraft, editSnapshot, encodeCaseDraft, jsonEditorValue, parseAssertionExpected } from './editingSafety';
import { Plus, Trash2 } from 'lucide-react';
import {
  assertionSuggestionNotice,
  formatDatasetRows,
  isDynamicVariable,
  isRecord,
  parseDatasetRows,
  parseArray,
  parseJson,
  parseRows,
  parseStringMap,
  pretty,
  referencedVariables,
  splitList,
  timeoutSecondsError,
  TIMEOUT_MAX_SECONDS,
  TIMEOUT_MIN_SECONDS,
  TIMEOUT_SECONDS_ERROR,
  validateCase,
  validExtract,
  variableSources,
  variableSuggestions,
} from './domain';
import { useAction, useData, useStore } from './store';
import { api } from './api';
import { BrowserStepRows, ExtractRows, StringMapRows } from './rowEditors';
import { Alert, Button, EditableTitle, Field, FormFooter, Modal, SelectField, TextArea, TextField, options, useUnsavedChanges } from './ui';
import type { Assertion, AssertionOp, AssertionSuggestionPayload, BrowserStep, Extract, SetupStep, TestCase } from './types';
const defaults: Omit<TestCase, 'id'> = {
  title: '',
  systemId: '',
  moduleId: '',
  type: 'API',
  priority: 'P1',
  owner: '',
  tags: [],
  steps: '',
  expected: '',
  automation: 'http',
  request: { method: 'GET', url: '', headers: {}, body: '', timeout: 30 },
  assertions: [{ type: 'status', expected: 200 }],
  extract: [],
  browserSteps: [],
  datasets: [],
};
function AssertionRows({
  value,
  onChange,
  invalidInputs,
  onInvalidInputsChange,
}: {
  value: string;
  onChange: (v: string) => void;
  invalidInputs: Record<number, string>;
  onInvalidInputsChange: (v: Record<number, string>) => void;
}) {
  const parsedRows = parseRows<Assertion>(value);
  const rowsRef = useRef<Assertion[]>(parsedRows || []);
  if (parsedRows) rowsRef.current = parsedRows;
  if (!parsedRows) return <Alert type="warning">断言 JSON 当前无法解析为结构化行，请直接编辑下方 JSON。</Alert>;
  const rows = parsedRows;
  const commit = (next: Assertion[]) => {
    rowsRef.current = next;
    onChange(pretty(next));
  };
  const patchRow = (i: number, next: Assertion) => commit(rowsRef.current.map((r, n) => (n === i ? next : r)));
  const clearInvalid = (i: number) => {
    const next = { ...invalidInputs };
    delete next[i];
    onInvalidInputsChange(next);
  };
  const changeExpected = (i: number, text: string) => {
    let expected: unknown;
    try {
      expected = parseAssertionExpected(rowsRef.current[i].type, text);
    } catch {
      onInvalidInputsChange({ ...invalidInputs, [i]: text });
      return;
    }
    clearInvalid(i);
    patchRow(i, { ...rows[i], expected });
  };
  return (
    <div className="field">
      <span className="field-label">断言结构化编辑（与下方 JSON 同步）</span>
      <span className="field-hint">
        JSON 路径的期望值使用 JSON 字面量：数字 2、布尔 true / false、null、字符串 "2"、对象 {`{"id":2}`}、数组
        [1,2]；字符串必须带双引号。状态码为数字，包含文本无需引号。比较方式还支持：存在且非空（true / false）、
        类型为（"string" / "integer" / "number" / "boolean" / "array" / "object" / "null"）、属于枚举（["A","B"]）、
        大于等于 / 小于等于（数字边界）、正则匹配（"^ord-\d+$"）。异步接口选「轮询断言」，接口契约选「契约断言」，
        落库校验选「数据库断言」（只读 SELECT，连接取环境密钥 db.&lt;连接名&gt;）。
      </span>
      <div className="row-editor" role="group" aria-label="断言结构化编辑">
        {rows.map((a, i) => (
          <div className="stack" key={i}>
            <div className="row-editor-line">
              <select
                aria-label={`断言 ${i + 1} 类型`}
                value={a.type}
                onChange={(e) => {
                  clearInvalid(i);
                  patchRow(
                    i,
                    e.target.value === 'status'
                      ? { type: 'status', expected: 200 }
                      : e.target.value === 'json'
                        ? { type: 'json', path: a.path || '', expected: a.expected === undefined ? '' : a.expected }
                        : e.target.value === 'duration'
                          ? { type: 'duration', expected: [0, 1000] }
                          : e.target.value === 'eventually'
                            ? { type: 'eventually', poll: { maxSeconds: 30, intervalSeconds: 2 }, assertions: [{ type: 'status', expected: 200 }] }
                            : e.target.value === 'schema'
                              ? { type: 'schema', schema: { type: 'object' } }
                              : e.target.value === 'sql'
                                ? { type: 'sql', connection: 'demo', sql: 'SELECT status FROM demo_orders WHERE id = \'1001\'', expected: 'PAID' }
                                : { type: 'contains', expected: typeof a.expected === 'string' ? a.expected : '' },
                  );
                }}
              >
                <option value="status">状态码</option>
                <option value="contains">包含文本</option>
                <option value="json">JSON 路径</option>
                <option value="duration">耗时区间（毫秒）</option>
                <option value="eventually">轮询断言（异步接口）</option>
                <option value="schema">契约断言（schema）</option>
                <option value="sql">数据库断言（只读 SELECT）</option>
              </select>
              {a.type === 'json' && (
                <input
                  aria-label={`断言 ${i + 1} 路径`}
                  placeholder="data.id 或 $.data.id"
                  value={a.path || ''}
                  onChange={(e) => patchRow(i, { ...a, path: e.target.value })}
                />
              )}
              {(a.type === 'json' || a.type === 'sql') && (
                <select
                  aria-label={`断言 ${i + 1} 比较`}
                  value={a.op || 'eq'}
                  onChange={(e) => patchRow(i, { ...a, op: e.target.value as AssertionOp })}
                >
                  <option value="eq">等于</option>
                  <option value="ne">不等于</option>
                  <option value="exists">存在且非空</option>
                  <option value="type">类型为</option>
                  <option value="in">属于枚举</option>
                  <option value="gte">大于等于（≥）</option>
                  <option value="lte">小于等于（≤）</option>
                  <option value="matches">正则匹配</option>
                </select>
              )}
              {a.type === 'sql' && (
                <>
                  <input
                    aria-label={`断言 ${i + 1} 连接名`}
                    placeholder="demo（对应环境密钥 db.demo）"
                    value={a.connection || ''}
                    onChange={(e) => patchRow(i, { ...a, connection: e.target.value })}
                  />
                  <input
                    aria-label={`断言 ${i + 1} SQL`}
                    placeholder="SELECT status FROM demo_orders WHERE id = '1001'"
                    value={a.sql || ''}
                    onChange={(e) => patchRow(i, { ...a, sql: e.target.value })}
                  />
                  <input
                    aria-label={`断言 ${i + 1} 列名`}
                    placeholder="列名或 0（首列）"
                    value={a.path || ''}
                    onChange={(e) => patchRow(i, { ...a, path: e.target.value })}
                  />
                </>
              )}
              {a.type === 'eventually' && (
                <>
                  <input
                    aria-label={`断言 ${i + 1} 最长等待（秒）`}
                    type="number"
                    min={1}
                    max={300}
                    value={a.poll?.maxSeconds ?? 30}
                    onChange={(e) => patchRow(i, { ...a, poll: { maxSeconds: Math.max(1, Math.min(300, Number(e.target.value) || 30)), intervalSeconds: a.poll?.intervalSeconds ?? 2 } })}
                  />
                  <input
                    aria-label={`断言 ${i + 1} 轮询间隔（秒）`}
                    type="number"
                    min={1}
                    max={60}
                    value={a.poll?.intervalSeconds ?? 2}
                    onChange={(e) => patchRow(i, { ...a, poll: { maxSeconds: a.poll?.maxSeconds ?? 30, intervalSeconds: Math.max(1, Math.min(60, Number(e.target.value) || 2)) } })}
                  />
                </>
              )}
              {a.type !== 'eventually' && a.type !== 'schema' && (
                <input
                  aria-label={`断言 ${i + 1} 期望值`}
                  aria-invalid={invalidInputs[i] !== undefined}
                  type={a.type === 'status' ? 'number' : 'text'}
                  placeholder={a.type === 'status' ? '200' : a.type === 'json' || a.type === 'sql' ? (a.op === 'exists' ? 'true 或 false' : a.op === 'type' ? '"string" 等类型名' : a.op === 'in' ? '["PAID", "PENDING"]' : a.op === 'gte' || a.op === 'lte' ? '0' : a.op === 'matches' ? '"^ord-[0-9]+$"' : 'JSON 字面量，如 2、true、"ok"') : a.type === 'duration' ? '[4500, 15000]' : '期望内容'}
                  value={invalidInputs[i] ?? (a.type === 'json' || a.type === 'sql' || a.type === 'duration' ? (JSON.stringify(a.expected) ?? '') : String(a.expected ?? ''))}
                  onChange={(e) => changeExpected(i, e.target.value)}
                />
              )}
              <Button
                variant="ghost icon"
                aria-label={`删除断言 ${i + 1}`}
                onClick={() => {
                  onInvalidInputsChange(
                    Object.fromEntries(
                      Object.entries(invalidInputs)
                        .filter(([key]) => Number(key) !== i)
                        .map(([key, text]) => [Number(key) > i ? Number(key) - 1 : Number(key), text]),
                    ),
                  );
                  commit(rowsRef.current.filter((_, n) => n !== i));
                }}
              >
                <Trash2 size={14} />
              </Button>
            </div>
            {a.type === 'eventually' && (
              <Alert type="info">
                轮询断言会在时间窗内按间隔重发请求，直到子断言全部通过或超时（超时按最后一次响应给出失败摘要）。
                子断言请在下方「断言 JSON」里编辑该行的 assertions 数组；子断言不能再嵌套轮询断言。
              </Alert>
            )}
            {a.type === 'schema' && (
              <Alert type="info">
                契约断言把整个响应体按 JSON Schema 校验（支持 type / required / properties / items / enum /
                数值与长度边界等核心子集），失败时逐条列出违反点。请在下方「断言 JSON」里编辑该行的 schema 对象。
              </Alert>
            )}
            {a.type === 'sql' && (
              <Alert type="info">
                只读数据库断言在 HTTP 请求完成后执行：连接名对应环境密钥里的 db.&lt;连接名&gt;，SQL 仅允许单条 SELECT
                （不带分号与注释），按列名或列序号取首行值并与期望值比较；查询失败会在断言摘要中给出原因。
              </Alert>
            )}
            {invalidInputs[i] !== undefined && (
              <Alert>断言 {i + 1} 期望值：JSON 字面量无效或数字超出范围。当前输入尚未同步到下方 JSON，请修正后再保存。</Alert>
            )}
          </div>
        ))}
        <div>
          <Button variant="small" onClick={() => commit([...rows, { type: 'status', expected: 200 }])}>
            <Plus size={13} />
            添加断言
          </Button>
        </div>
      </div>
    </div>
  );
}
export function CaseEditor({
  item,
  onClose,
  onSaved,
  preset,
}: {
  item?: TestCase;
  onClose: () => void;
  onSaved?: (item: TestCase) => void;
  preset?: { systemId?: string; moduleId?: string };
}) {
  const data = useData();
  const { save, notify } = useStore();
  const action = useAction();
  const [form, setForm] = useState<Omit<TestCase, 'id'>>(() => ({
    ...defaults,
    ...preset,
    ...item,
    automation: item && ['UNIT', 'MANUAL'].includes(item.type) ? 'manual' : item?.automation || defaults.automation,
    request: { ...defaults.request, ...item?.request },
  }));
  const [domainId, setDomainId] = useState(() => data.modules.find((m) => m.id === (item?.moduleId || preset?.moduleId))?.domainId || '');
  const [tags, setTags] = useState(item?.tags.join(', ') || '');
  const [headers, setHeaders] = useState(pretty(item?.request?.headers || {}));
  const [assertions, setAssertions] = useState(pretty(item?.assertions || defaults.assertions));
  const [extract, setExtract] = useState(pretty(item?.extract || []));
  const [browser, setBrowser] = useState(pretty(item?.browserSteps || []));
  const [datasetsText, setDatasetsText] = useState(() => formatDatasetRows(item?.datasets));
  const [datasetError, setDatasetError] = useState('');
  const [setupText, setSetupText] = useState(pretty(item?.setup || []));
  const [teardownText, setTeardownText] = useState(pretty(item?.teardown || []));
  const [setupError, setSetupError] = useState('');
  const [teardownError, setTeardownError] = useState('');
  const [advanced, setAdvanced] = useState('');
  const [advancedBaseline, setAdvancedBaseline] = useState('');
  const pendingAdvanced = advanced !== advancedBaseline;
  const errorRef = useRef<HTMLDivElement>(null);
  const advancedRef = useRef<HTMLDetailsElement>(null);
  const [errorRevision, setErrorRevision] = useState(0);
  const reportError = (message: string) => {
    action.setError(message);
    setErrorRevision((n) => n + 1);
  };
  useEffect(() => {
    if (!action.error || action.busy) return;
    errorRef.current?.focus();
    errorRef.current?.scrollIntoView({ block: 'center' });
  }, [action.error, action.busy, errorRevision]);
  // Keep incomplete literals in memory, separate from the last valid JSON, and block saving them.
  const [invalidAssertionInputs, setInvalidAssertionInputs] = useState<Record<number, string>>({});
  const replaceAssertions = (value: string) => {
    setAssertions(value);
    setInvalidAssertionInputs({});
  };
  // 按最近一次执行的实际响应生成断言建议（带 run:<runId> 来源标记）；
  // 只填入表单，不自动保存：契约确认仍由人工完成。
  const [suggestionNotice, setSuggestionNotice] = useState('');
  const applyAssertionSuggestions = () =>
    void action.act(async () => {
      if (!item?.id) return;
      const payload = await api<AssertionSuggestionPayload>(`/cases/${item.id}/assertion-suggestions`);
      replaceAssertions(pretty(payload.suggestions));
      setSuggestionNotice(assertionSuggestionNotice(payload));
    });
  const parsedTags = tags === form.tags.join(', ') ? form.tags : splitList(tags);
  const timeoutError = form.automation === 'http' ? timeoutSecondsError(form.request.timeout) : '';
  const updateTimeout = (value: number) => {
    requestPatch('timeout', value);
    if (action.error.includes(TIMEOUT_SECONDS_ERROR)) action.setError('');
  };
  const revealTimeoutError = () => {
    const details = advancedRef.current;
    if (details && !details.open) details.open = true;
    const input = details?.querySelector<HTMLInputElement>('input[type="number"]');
    input?.focus({ preventScroll: true });
  };
  const current = editSnapshot({
    form: {
      ...form,
      tags: parsedTags,
      request: { ...form.request, headers: jsonEditorValue(headers) },
      assertions: jsonEditorValue(assertions),
      extract: jsonEditorValue(extract),
      browserSteps: jsonEditorValue(browser),
    },
    domainId,
  });
  const [advancedFormBaseline, setAdvancedFormBaseline] = useState(current);
  const initial = useRef(current);
  const dirty = current !== initial.current || advanced !== advancedBaseline || Object.keys(invalidAssertionInputs).length > 0;
  const releaseGuard = useUnsavedChanges(dirty, { busy: action.busy });
  const [draft, setDraft] = useState(() => {
    if (item) return null;
    try {
      return decodeCaseDraft(localStorage.getItem(CASE_DRAFT_KEY));
    } catch {
      return null;
    }
  });
  const [draftMessage, setDraftMessage] = useState('');
  const [cancelOpen, setCancelOpen] = useState(false);
  const persistDraft = () => {
    try {
      const encoded = encodeCaseDraft(form);
      localStorage.setItem(CASE_DRAFT_KEY, encoded);
      setDraft(decodeCaseDraft(encoded));
      setDraftMessage('基础草稿已保存在此浏览器；执行配置未保存。');
      return true;
    } catch {
      reportError('浏览器无法保存基础草稿。请检查存储权限，或继续编辑。');
      return false;
    }
  };
  const clearDraft = () => {
    try {
      localStorage.removeItem(CASE_DRAFT_KEY);
      setDraft(null);
      setDraftMessage('基础草稿已清除。');
      return true;
    } catch {
      reportError('浏览器无法清除基础草稿，请检查存储权限后重试。');
      return false;
    }
  };
  const restoreDraft = () => {
    if (!draft || (dirty && !window.confirm('恢复基础草稿将替换当前表单，执行配置将重置为默认值。确定恢复吗？'))) return;
    const systemId = data.systems.some((s) => s.id === draft.systemId) ? draft.systemId : '';
    const module = data.modules.find((m) => m.id === draft.moduleId && m.systemId === systemId);
    setForm({
      ...defaults,
      ...draft,
      systemId,
      moduleId: module?.id || '',
      automation: ['UNIT', 'MANUAL'].includes(draft.type) ? 'manual' : defaults.automation,
      request: { ...defaults.request },
    });
    setDomainId(module?.domainId || '');
    setTags('');
    setHeaders('{}');
    replaceAssertions(pretty(defaults.assertions));
    setExtract('[]');
    setBrowser('[]');
    setDatasetsText('');
    setDatasetError('');
    setSetupText('[]');
    setTeardownText('[]');
    setSetupError('');
    setTeardownError('');
    setAdvanced('');
    setAdvancedBaseline('');
    setDraftMessage('已恢复基础信息。执行配置未保存，请重新填写请求、断言及浏览器步骤；失效的归属已清空。');
  };
  const finishCancel = (keep: boolean) => {
    const preserveExisting = keep && !dirty && !!draft;
    if (keep && dirty && draft && !window.confirm('替换此浏览器已有的基础草稿并关闭？执行配置不会保存。')) {
      setCancelOpen(false);
      return;
    }
    if (!preserveExisting && !(keep ? persistDraft() : clearDraft())) {
      setCancelOpen(false);
      return;
    }
    releaseGuard();
    onClose();
  };
  const patch = (key: string, value: unknown) => setForm((f) => ({ ...f, [key]: value }));
  const requestPatch = (key: string, value: unknown) => setForm((f) => ({ ...f, request: { ...f.request, [key]: value } }));
  function buildPayload() {
    if (pendingAdvanced) throw new Error('完整用例 JSON 的修改尚未应用，请先应用到表单或放弃 JSON 修改。');
    const invalidRow = Object.keys(invalidAssertionInputs)[0];
    if (invalidRow !== undefined) throw new Error(`断言 ${Number(invalidRow) + 1} 期望值：JSON 字面量无效或数字超出范围，请修正后再保存。`);
    const datasetResult = parseDatasetRows(datasetsText);
    if (datasetResult.error) throw new Error(`数据集：${datasetResult.error}`);
    const payload = {
      ...form,
      moduleId: form.moduleId || undefined,
      datasets: datasetResult.rows,
      setup: parseArray<SetupStep>(setupText, '前置造数步骤'),
      teardown: parseArray<SetupStep>(teardownText, '后置清理步骤'),
      tags: parsedTags,
      request: { ...form.request, headers: parseStringMap(headers, '请求头') },
      assertions: parseArray<Assertion>(assertions, '断言'),
      extract: parseArray<Extract>(extract, '提取变量', validExtract),
      browserSteps: parseArray<BrowserStep>(browser, '浏览器步骤'),
    };
    delete (payload as Partial<TestCase>).id;
    const errors = validateCase(payload);
    if (errors.length) throw new Error(errors.join(' '));
    const module = data.modules.find((m) => m.id === payload.moduleId);
    if (module && module.systemId !== payload.systemId) throw new Error('所选能力不属于当前系统。');
    if (module && domainId && module.domainId !== domainId) throw new Error('所选能力不属于当前域。');
    return payload;
  }
  function applyAdvanced() {
    action.setError('');
    try {
      const parsed = parseJson(advanced, '完整用例');
      if (!isRecord(parsed)) throw new Error('完整用例必须是对象。');
      const next = {
        ...defaults,
        ...parsed,
        request: { ...defaults.request, ...(isRecord(parsed.request) ? parsed.request : {}) },
      } as Omit<TestCase, 'id'>;
      const errors = validateCase(next);
      if (errors.length) throw new Error(errors.join(' '));
      if (!Array.isArray(next.tags) || next.tags.some((t) => typeof t !== 'string')) throw new Error('tags 必须是字符串数组。');
      if (
        (current !== advancedFormBaseline || Object.keys(invalidAssertionInputs).length > 0) &&
        !window.confirm('表单在读取或应用 JSON 后已有修改。应用此 JSON 将覆盖当前表单，确定覆盖吗？取消会保留两侧内容。')
      )
        return;
      const nextDomainId = data.modules.find((m) => m.id === next.moduleId)?.domainId || '';
      setForm(next);
      setTags(next.tags.join(', '));
      setHeaders(pretty(next.request.headers));
      replaceAssertions(pretty(next.assertions));
      setExtract(pretty(next.extract));
      setBrowser(pretty(next.browserSteps));
      setDatasetsText(formatDatasetRows(next.datasets));
      setDatasetError('');
      setSetupText(pretty(next.setup || []));
      setTeardownText(pretty(next.teardown || []));
      setSetupError('');
      setTeardownError('');
      setDomainId(nextDomainId);
      setAdvancedBaseline(advanced);
      setAdvancedFormBaseline(editSnapshot({ form: next, domainId: nextDomainId }));
    } catch (e) {
      reportError(e instanceof Error ? e.message : 'JSON 格式无效');
    }
  }
  const selfExtracted = new Set((parseRows<Extract>(extract) || []).map((r) => r.name));
  const referenced = referencedVariables({ request: form.request, headers, assertions, browser }).filter(
    (name) => !selfExtracted.has(name),
  );
  const suggestions = variableSuggestions(data, form.systemId, [...selfExtracted]);
  return (
    <Modal
      title={item ? '编辑分支用例' : '新建分支用例'}
      heading={<EditableTitle value={form.title} onChange={(v) => patch('title', v)} label="用例标题" fallback="未命名用例" maxLength={500} disabled={action.busy} />}
      onClose={!item && draft ? () => setCancelOpen(true) : onClose}
      busy={action.busy}
      dirty={dirty}
      onDirtyClose={!item ? () => setCancelOpen(true) : undefined}
    >
      <form
        noValidate
        onSubmit={(e) => {
          e.preventDefault();
          if (timeoutError) {
            action.setError('');
            revealTimeoutError();
            return;
          }
          void action.act(async () => {
            const saved = await save('cases', buildPayload(), item?.id);
            if (!item && !clearDraft()) notify('用例已保存，但浏览器基础草稿未能清除。请重新打开新建用例手动清除。', 'error');
            releaseGuard();
            onSaved?.(saved);
            onClose();
          });
        }}
      >
        {action.error && (
          <div ref={errorRef} tabIndex={-1} aria-label="用例编辑错误">
            <Alert>{action.error}</Alert>
          </div>
        )}
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            {!item && (
              <div className="stack">
                <details className="details">
                  <summary>
                    基础草稿（仅存此浏览器）
                    {draft && <span className="details-count">有可恢复草稿</span>}
                  </summary>
                  <div className="details-content stack">
                    <p className="muted text-sm">
                      基础草稿仅保存标题、归属、类型和优先级到此浏览器，请勿在这些字段填写敏感信息。执行配置未保存：请求、密钥、步骤说明和浏览器输入均不会进入草稿；不会自动恢复。
                    </p>
                    <div className="inline">
                      <Button
                        onClick={() => {
                          if (!draft || window.confirm('替换此浏览器已有的基础草稿？执行配置不会保存。')) persistDraft();
                        }}
                      >
                        保存基础草稿
                      </Button>
                      {draft && (
                        <>
                          <Button onClick={restoreDraft}>恢复基础草稿</Button>
                          <Button
                            onClick={() => {
                              if (window.confirm('清除此浏览器保存的基础草稿？')) clearDraft();
                            }}
                          >
                            清除基础草稿
                          </Button>
                        </>
                      )}
                    </div>
                  </div>
                </details>
                {draftMessage && <Alert type="info">{draftMessage}</Alert>}
              </div>
            )}
            <fieldset className="form-section">
              <legend>基础信息</legend>
              <div className="stack">
                <div className="form-grid">
                  <SelectField
                    label="所属系统 *"
                    value={form.systemId}
                    onChange={(v) => {
                      patch('systemId', v);
                      setDomainId('');
                      patch('moduleId', '');
                    }}
                    options={data.systems.filter((s) => !s.archived)}
                    required
                    hint="要测试哪个系统；环境与能力按它过滤。"
                  />
                  <SelectField
                    label="所属域"
                    value={domainId}
                    onChange={(v) => {
                      setDomainId(v);
                      patch('moduleId', '');
                    }}
                    options={data.domains.filter((d) => d.systemId === form.systemId)}
                    placeholder="全部域"
                    hint="业务分组；不确定就留空，按全部域筛选。"
                  />
                  <SelectField
                    label="所属能力"
                    value={form.moduleId || ''}
                    onChange={(v) => patch('moduleId', v)}
                    options={data.modules.filter((m) => m.systemId === form.systemId && (!domainId || m.domainId === domainId))}
                    placeholder="未指定能力"
                    hint="一个用例验证能力的一种业务情形；不选则按系统范围推荐。"
                  />
                  <SelectField
                    label="用例类型 *"
                    value={form.type}
                    onChange={(v) =>
                      setForm((f) => ({
                        ...f,
                        type: v as TestCase['type'],
                        automation: ['UNIT', 'MANUAL'].includes(v) ? 'manual' : f.automation,
                      }))
                    }
                    options={options(['API', 'UI', 'UNIT', 'E2E', 'MANUAL'])}
                    required
                    hint="API=接口测试；UI=页面测试；UNIT/MANUAL 需人工验证。"
                  />
                  <SelectField
                    label="优先级 *"
                    value={form.priority}
                    onChange={(v) => patch('priority', v)}
                    options={options(['P0', 'P1', 'P2'])}
                    required
                    hint="P0=核心必测；P1=重要；P2=一般。"
                  />
                  <TextField
                    label="责任人"
                    value={form.owner || ''}
                    onChange={(v) => patch('owner', v)}
                    hint="用例负责人（姓名或工号，选填）：用于过期待校准提醒与后续分派追踪。"
                  />
                  <TextField
                    label="需求 / 单据号"
                    value={form.requirementKey || ''}
                    onChange={(v) => patch('requirementKey', v)}
                    hint="关联需求或单据号（如 REQ-1024），覆盖看板按此字段产出需求覆盖矩阵。"
                  />
                </div>
                {form.automation === 'manual' && (
                  <div className="form-grid">
                    <TextArea label="测试步骤说明" value={form.steps} onChange={(v) => patch('steps', v)} />
                    <TextArea label="预期结果说明" value={form.expected} onChange={(v) => patch('expected', v)} />
                  </div>
                )}
                <details className="details">
                  <summary>
                    选填：标签{form.automation !== 'manual' && '与步骤说明'}
                    {(parsedTags.length > 0 || ((form.steps || form.expected) && form.automation !== 'manual')) && (
                      <span className="details-count">已填写</span>
                    )}
                  </summary>
                  <div className="details-content stack">
                    <TextField label="标签" value={tags} onChange={setTags} hint="使用逗号分隔，例如 smoke, payment" />
                    {form.automation !== 'manual' && (
                      <div className="form-grid">
                        <TextArea label="测试步骤说明" value={form.steps} onChange={(v) => patch('steps', v)} />
                        <TextArea label="预期结果说明" value={form.expected} onChange={(v) => patch('expected', v)} />
                      </div>
                    )}
                  </div>
                </details>
                {!['UNIT', 'MANUAL'].includes(form.type) && form.automation !== 'manual' && (
                  <details className="details">
                    <summary>
                      数据驱动 · 多组入参
                      {(form.datasets?.length || 0) > 0 && (
                        <span className="details-count">已配置 {form.datasets?.length} 组</span>
                      )}
                    </summary>
                    <div className="details-content stack">
                      <TextArea
                        label="入参表（每行一组）"
                        value={datasetsText}
                        onChange={(value) => {
                          setDatasetsText(value);
                          const parsed = parseDatasetRows(value);
                          setDatasetError(parsed.error);
                          patch('datasets', parsed.rows);
                        }}
                        hint="每行一组入参，格式：标签 | 变量=值; 变量2=值2（标签与分号可省略，空行与 # 开头的行忽略）。保存后同一用例按每组入参各执行一次，用 {{变量名}} 在 URL、请求头、请求体与断言里引用。"
                        rows={4}
                        mono
                      />
                      {datasetError && <Alert type="warning">数据集：{datasetError}</Alert>}
                    </div>
                  </details>
                )}
              </div>
            </fieldset>
            <div className="divider" />
            <fieldset className="form-section">
              <legend>执行配置</legend>
              <div className="stack">
                <SelectField
                  label="执行方式 *"
                  value={form.automation}
                  onChange={(v) => patch('automation', v)}
                  options={
                    ['UNIT', 'MANUAL'].includes(form.type)
                      ? [{ id: 'manual', name: '手动验证（当前类型不支持自动执行）' }]
                      : [
                          { id: 'http', name: 'HTTP 请求' },
                          { id: 'browser', name: '浏览器自动化' },
                          { id: 'manual', name: '手动验证（不会伪装为自动通过）' },
                          ...(item?.collectionId ? [{ id: 'postman', name: 'Postman 原始请求与脚本' }] : []),
                        ]
                  }
                  required
                  hint="HTTP 直接发请求；浏览器自动化操作页面；手动不会伪装通过。"
                />
                {['UNIT', 'MANUAL'].includes(form.type) && (
                  <Alert type="info">当前未接入 UNIT 执行器；UNIT / MANUAL 仅保留验证说明，运行时标记为阻塞，不计入可自动执行数量。</Alert>
                )}
                {form.automation === 'http' && (
                  <>
                    <SelectField
                      label="HTTP 方法"
                      value={form.request.method}
                      onChange={(v) => requestPatch('method', v)}
                      options={options(['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'])}
                      required
                      hint="GET 查询、POST 新建、PUT/PATCH 修改、DELETE 删除。"
                    />
                    <TextField
                      label="请求 URL *"
                      value={form.request.url}
                      onChange={(v) => requestPatch('url', v)}
                      required
                      placeholder="/api/orders 或 {{baseUrl}}/orders"
                      hint="支持绝对地址、环境基础地址的相对路径，以及变量引用；输入 {{ 弹出补全候选。"
                      suggest={suggestions}
                    />
                    <TextArea
                      label="请求体"
                      value={form.request.body}
                      onChange={(v) => requestPatch('body', v)}
                      mono
                      json
                      jsonAllowText
                      hint={
                        '需要每次执行都不同的值时，用内置动态变量：{{$timestamp}} 当前时间（Unix 秒）、{{$isoTimestamp}} UTC 时间、{{$uuid}} 随机 UUID、{{$randomString(8)}} 随机字母数字（默认 8 位）、{{$sha256(变量名)}} 对变量解析值做 SHA-256（变量可再引用动态变量，适合回调签名）。执行时生成，无需在环境配置；输入 {{ 弹出补全候选。'
                      }
                      suggest={suggestions}
                    />
                    <details className="details" ref={advancedRef}>
                      <summary>
                        高级：请求头与超时
                        {isRecord(jsonEditorValue(headers)) && Object.keys(jsonEditorValue(headers) as Record<string, unknown>).length > 0 && (
                          <span className="details-count">已配置请求头</span>
                        )}
                      </summary>
                      <div className="details-content stack">
                        <StringMapRows
                          label="请求头"
                          value={headers}
                          onChange={setHeaders}
                          namePlaceholder="请求头名，如 Authorization"
                          valuePlaceholder="值，如 Bearer {{token}}"
                          addLabel="添加请求头"
                          disabled={action.busy}
                        />
                        <TextArea
                          label="请求头 · JSON"
                          value={headers}
                          onChange={setHeaders}
                          mono
                          json
                          rows={3}
                          hint={'与上方表格同步。例如 {"Authorization":"Bearer {{token}}"}'}
                          suggest={suggestions}
                        />
                        <Field label="超时（秒）" hint="1–60 秒，默认 30；仅影响本用例的 HTTP 请求。" error={timeoutError}>
                          <input
                            type="number"
                            min={TIMEOUT_MIN_SECONDS}
                            max={TIMEOUT_MAX_SECONDS}
                            step="any"
                            value={form.request.timeout}
                            onChange={(e) => updateTimeout(Number(e.target.value))}
                            aria-invalid={timeoutError ? true : undefined}
                            required
                          />
                        </Field>
                      </div>
                    </details>
                  </>
                )}
                {form.automation === 'postman' && (
                  <Alert type="info">
                    此用例来自 Postman Collection，执行器将保留并执行原始请求、变量与脚本。Collection ID：{form.collectionId} / Item ID：
                    {form.itemId}
                  </Alert>
                )}
                {form.automation === 'browser' && (
                  <div className="stack">
                    <BrowserStepRows value={browser} onChange={setBrowser} />
                    <TextArea
                      label="浏览器步骤 · JSON 数组"
                      value={browser}
                      onChange={setBrowser}
                      mono
                      json
                      rows={8}
                      hint={
                        '与上方表格同步。示例：[{"action":"goto","value":"/"},{"action":"fill","selector":"#email","value":"a@b.com"},{"action":"click","selector":"button"},{"action":"expect_text","selector":"h1","value":"Welcome"}]。也支持 expect_url。click / fill / expect_text 默认作用于第一个匹配元素，需要唯一定位时请写更精确的选择器。'
                      }
                      suggest={suggestions}
                    />
                  </div>
                )}{' '}
                {form.automation === 'manual' && (
                  <Alert type="warning">手动用例不会产生伪造的通过结果。执行时将由服务端标记为阻塞 / 需人工处理。</Alert>
                )}
              </div>
            </fieldset>
            {(form.automation === 'http' || form.automation === 'browser') && (
              <>
                <div className="divider" />
                <fieldset className="form-section">
                  <legend>校验与提取</legend>
                  <div className="stack">
                    <AssertionRows
                      value={assertions}
                      onChange={setAssertions}
                      invalidInputs={invalidAssertionInputs}
                      onInvalidInputsChange={setInvalidAssertionInputs}
                    />
                    {form.automation === 'http' && item?.id && (
                      <div className="stack">
                        <div>
                          <Button variant="small" busy={action.busy} onClick={applyAssertionSuggestions}>
                            按最近执行建议断言
                          </Button>
                        </div>
                        <span className="field-hint">
                          取该用例最近一次执行的实际响应，生成状态码 / 业务码断言（带来源标记）；建议代表当前行为，应用后请人工确认契约再保存。
                        </span>
                        {suggestionNotice && <Alert type="info">{suggestionNotice}</Alert>}
                      </div>
                    )}
                    <details className="details">
                      <summary>高级：断言 JSON</summary>
                      <div className="details-content">
                        <TextArea
                          label="断言 · JSON 数组"
                          value={assertions}
                          onChange={replaceAssertions}
                          mono
                          json
                          rows={5}
                          hint={
                            '与上方结构化编辑同步。支持 {"type":"status","expected":200}、{"type":"json","path":"data.id","expected":1}、{"type":"contains","expected":"ok"}、{"type":"duration","expected":[4500,15000]}（毫秒区间）、{"type":"eventually","poll":{"maxSeconds":30,"intervalSeconds":2},"assertions":[{"type":"json","path":"data.status","op":"eq","expected":"SUCCESS"}]}（子断言不能嵌套轮询）、{"type":"schema","schema":{"type":"object","required":["code"],"properties":{"code":{"type":"integer"}}}}、{"type":"sql","connection":"demo","sql":"SELECT status FROM demo_orders WHERE id = \'1001\'","expected":"PAID"}（只读 SELECT）。'
                          }
                        />
                      </div>
                    </details>
                    <details className="details">
                      <summary>
                        变量提取（可选）
                        {(parseRows<Extract>(extract) || []).length > 0 && (
                          <span className="details-count">{(parseRows<Extract>(extract) || []).length} 条</span>
                        )}
                      </summary>
                      <div className="details-content stack">
                        <ExtractRows value={extract} onChange={setExtract} />
                        <details className="details">
                          <summary>高级：提取 JSON</summary>
                          <div className="details-content">
                            <TextArea
                              label="响应变量提取 · JSON 数组"
                              value={extract}
                              onChange={setExtract}
                              mono
                              json
                              rows={3}
                              hint={'与上方结构化编辑同步。例如 [{"name":"orderId","path":"data.id"}]。提取结果可供场景后续步骤引用。'}
                            />
                          </div>
                        </details>
                      </div>
                    </details>
                    {form.automation === 'http' && (
                    <details className="details">
                      <summary>
                        前置造数 / 后置清理（可选）
                        {(parseRows<SetupStep>(setupText) || []).length + (parseRows<SetupStep>(teardownText) || []).length > 0 && (
                          <span className="details-count">
                            前置 {(parseRows<SetupStep>(setupText) || []).length} 步 · 后置 {(parseRows<SetupStep>(teardownText) || []).length} 步
                          </span>
                        )}
                      </summary>
                      <div className="details-content stack">
                        <p className="muted text-sm">
                          前置步骤先于主请求执行（建单、造数据），提取的变量供主请求与后置步骤用 {'{{变量名}}'} 引用；
                          前置失败时主请求不发起，该结果标记为阻塞。后置步骤做清理（删数据），失败只记日志、不影响用例结论。
                          仅 HTTP 执行方式支持。
                        </p>
                        <TextArea
                          label="前置造数 · JSON 数组"
                          value={setupText}
                          onChange={(value) => {
                            setSetupText(value);
                            setSetupError('');
                            try {
                              patch('setup', parseJson(value, '前置造数'));
                            } catch (e) {
                              setSetupError(e instanceof Error ? e.message : 'JSON 格式无效');
                            }
                          }}
                          mono
                          json
                          rows={5}
                          hint={'例如 [{"request":{"method":"POST","url":"{{baseUrl}}/api/orders","headers":{"Content-Type":"application/json"},"body":"{\\"sku\\":\\"A\\"}"},"extract":[{"name":"orderId","path":"$.data.id"}]}]。request 支持变量与动态变量；assertions 与 extract 与主请求同格式（可选）。'}
                          suggest={suggestions}
                        />
                        {setupError && <Alert type="warning">前置造数：{setupError}</Alert>}
                        <TextArea
                          label="后置清理 · JSON 数组"
                          value={teardownText}
                          onChange={(value) => {
                            setTeardownText(value);
                            setTeardownError('');
                            try {
                              patch('teardown', parseJson(value, '后置清理'));
                            } catch (e) {
                              setTeardownError(e instanceof Error ? e.message : 'JSON 格式无效');
                            }
                          }}
                          mono
                          json
                          rows={4}
                          hint={'例如 [{"request":{"method":"DELETE","url":"{{baseUrl}}/api/orders/{{orderId}}"}}]。建议配清理断言；失败会记录在日志里，不会判定用例失败。'}
                          suggest={suggestions}
                        />
                        {teardownError && <Alert type="warning">后置清理：{teardownError}</Alert>}
                      </div>
                    </details>
                    )}
                  </div>
                </fieldset>
              </>
            )}
            {referenced.length > 0 && (
              <Alert type="info">
                <span>本用例引用变量：</span>
                {referenced.map((name, i) => {
                  const sources = variableSources(name, data.cases, data.scenarios);
                  return (
                    <span key={name}>
                      {i > 0 && '、'}
                      <code>{`{{${name}}}`}</code>（
                      {isDynamicVariable(name)
                        ? '执行时动态生成，无需配置'
                        : sources.length
                          ? `由${sources.join('、')}在响应中提取，需执行包含上游步骤的场景，或配置到环境的变量/密钥`
                          : '请在环境的变量/密钥中配置'}
                      ）
                    </span>
                  );
                })}
              </Alert>
            )}
            <details className="details">
              <summary>高级：完整用例 JSON</summary>
              <div className="details-content stack">
                <p className="muted text-sm">导出当前表单后可编辑完整 JSON；点击「应用到表单」后再保存。ID 始终由后端生成。</p>
                <div>
                  <Button
                    variant="small"
                    onClick={() => {
                      try {
                        const value = pretty(buildPayload());
                        setAdvanced(value);
                        setAdvancedBaseline(value);
                        setAdvancedFormBaseline(current);
                      } catch (e) {
                        reportError(e instanceof Error ? e.message : '请检查表单');
                      }
                    }}
                  >
                    读取当前表单
                  </Button>
                </div>
                <TextArea label="完整用例 JSON" value={advanced} onChange={setAdvanced} mono json rows={10} />
                {pendingAdvanced && <Alert type="warning">JSON 修改尚未应用。请先应用到表单，或放弃修改后保存。</Alert>}
                <div className="inline">
                  <Button onClick={applyAdvanced} disabled={!advanced.trim()}>
                    应用到表单
                  </Button>
                  {pendingAdvanced && (
                    <Button
                      onClick={() => {
                        setAdvanced('');
                        setAdvancedBaseline('');
                        action.setError('');
                      }}
                    >
                      放弃 JSON 修改
                    </Button>
                  )}
                </div>
              </div>
            </details>
          </div>
        </fieldset>
        <FormFooter busy={action.busy} onClose={onClose} />
      </form>
      {cancelOpen && (
        <Modal title="关闭前处理基础草稿" onClose={() => setCancelOpen(false)}>
          <div className="stack">
            <Alert type="warning">
              用例尚未保存。仅可保留标题、归属、类型和优先级；执行配置未保存，关闭后请求、密钥、断言、步骤说明和浏览器输入均会丢失。
            </Alert>
            <div className="actions">
              <Button onClick={() => setCancelOpen(false)}>继续编辑</Button>
              <Button variant="danger" onClick={() => finishCancel(false)}>
                清除基础草稿并关闭
              </Button>
              <Button variant="primary" onClick={() => finishCancel(true)}>
                保留基础草稿并关闭
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </Modal>
  );
}
