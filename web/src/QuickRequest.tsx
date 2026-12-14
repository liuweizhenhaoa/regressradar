import { useRef, useState } from 'react';
import { Clock, Globe2, Save, Send } from 'lucide-react';
import { api } from './api';
import { parseStringMap, parseTimeoutSeconds } from './domain';
import { editSnapshot } from './editingSafety';
import { StringMapRows } from './rowEditors';
import { useAction, useData, useStore } from './store';
import { Alert, Badge, Button, Code, CopyButton, Loading, Modal, PageHeader, Panel, SelectField, TextArea, TextField, useUnsavedChanges } from './ui';
import type { QuickRequestResult } from './types';

const METHODS = ['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'HEAD', 'OPTIONS'].map((id) => ({ id, name: id }));

export function QuickRequestPage() {
  const data = useData();
  const { save, notify } = useStore();
  const action = useAction();
  const saveAction = useAction();
  const firstEnvironment = data.environments[0]?.id || '';
  const [environmentId, setEnvironmentId] = useState(firstEnvironment);
  const [method, setMethod] = useState('GET');
  const [url, setUrl] = useState('/health');
  const [headers, setHeaders] = useState('{}');
  const [body, setBody] = useState('');
  const [timeout, setTimeout] = useState('30');
  const [result, setResult] = useState<QuickRequestResult | null>(null);
  const [saving, setSaving] = useState(false);
  const [title, setTitle] = useState('');
  const [systemId, setSystemId] = useState('');
  const advancedRef = useRef<HTMLDetailsElement>(null);
  const [baseline, setBaseline] = useState(() => editSnapshot({ environmentId, method, url, headers, body, timeout }));
  const draft = editSnapshot({ environmentId, method, url, headers, body, timeout });
  const dirty = draft !== baseline;
  useUnsavedChanges(dirty, { busy: action.busy || saveAction.busy });

  const environment = data.environments.find((item) => item.id === environmentId);
  const timeoutCheck = parseTimeoutSeconds(timeout);
  const timeoutError = timeoutCheck.error;
  const revealTimeoutError = () => {
    const details = advancedRef.current;
    if (details && !details.open) details.open = true;
    const input = details?.querySelector<HTMLInputElement>('input[type="number"]');
    input?.scrollIntoView({ block: 'center' });
    input?.focus({ preventScroll: true });
  };
  const send = () => {
    const parsed = parseTimeoutSeconds(timeout);
    if (parsed.seconds === null) {
      revealTimeoutError();
      return;
    }
    return action.act(async () => {
      if (!environment) throw new Error('请选择执行环境。');
      if (!url.trim()) throw new Error('请填写请求路径或完整 URL。');
      setResult(
        await api<QuickRequestResult>('/quick-requests', {
          method: 'POST',
          body: { environmentId, method, url, headers: parseStringMap(headers, '请求头'), body, timeout: parsed.seconds },
        }),
      );
    });
  };
  const openSave = () => {
    saveAction.setError('');
    setTitle(`${method} ${url}`.slice(0, 120));
    setSystemId(environment?.systemId || data.systems.filter((s) => !s.archived)[0]?.id || '');
    setSaving(true);
  };
  const saveCase = () => {
    const parsed = parseTimeoutSeconds(timeout);
    if (parsed.seconds === null) return;
    return saveAction.act(async () => {
      if (!systemId) throw new Error('请选择用例所属系统。');
      if (!title.trim()) throw new Error('请填写用例标题。');
      await save(
        'cases',
        {
          title: title.trim(),
          systemId,
          type: 'API',
          priority: 'P1',
          tags: [],
          steps: '',
          expected: '',
          automation: 'http',
          request: { method, url, headers: parseStringMap(headers, '请求头'), body, timeout: parsed.seconds },
          assertions: [],
          extract: [],
          browserSteps: [],
        },
        undefined,
        { silent: true },
      );
      setBaseline(editSnapshot({ environmentId, method, url, headers, body, timeout }));
      notify('已另存为测试用例');
      setSaving(false);
    });
  };

  const resolvedUrl = url.startsWith('/') && environment?.baseUrl ? `${environment.baseUrl.replace(/\/$/, '')}${url}` : url;
  let headerEntries: [string, string][] = [];
  try {
    headerEntries = Object.entries(parseStringMap(headers, '请求头'));
  } catch {
    headerEntries = [];
  }
  const curlText = [
    `curl -X ${method}`,
    ...headerEntries.map(([key, value]) => `-H '${key}: ${value}'`),
    ...(body ? [`--data '${body.replace(/'/g, `'\\''`)}'`] : []),
    `'${resolvedUrl}'`,
  ].join(' \\\n  ');

  return (
    <>
      <PageHeader
        eyebrow="执行配置"
        title="接口快速测"
        description="选环境、填方法 / 路径，直接发一次真实 HTTP 请求；右侧常驻响应区显示状态、耗时与响应体。不需要先建系统 → 域 → 能力 → 用例四层模型。响应中的环境密钥会被脱敏。"
      />
      <div className="detail-columns">
        <Panel title="请求">
          <form
            onSubmit={(event) => {
              event.preventDefault();
              void send();
            }}
          >
            <fieldset className="form-section" disabled={action.busy}>
              <div className="stack">
                <Alert>{action.error}</Alert>
                <div className="form-grid">
                  <SelectField label="执行环境 *" value={environmentId} onChange={setEnvironmentId} options={data.environments} required />
                  <SelectField label="方法" value={method} onChange={setMethod} options={METHODS} />
                </div>
                {environment ? (
                  <p className="text-sm mono wrap">
                    目标：{environment.baseUrl || '未配置基础地址（请填写完整 URL）'} · 密钥：
                    {environment.secretKeys.length ? environment.secretKeys.join('、') : '无'}
                  </p>
                ) : (
                  <Alert type="warning">{data.environments.length ? '请选择执行环境。' : '还没有环境，请先到环境管理创建。'}</Alert>
                )}
                <TextField
                  label="路径或完整 URL *"
                  value={url}
                  onChange={setUrl}
                  placeholder="/health 或 https://api.example.com/health"
                  hint="以 / 开头时拼接到环境基础地址；支持 {{变量}} 引用。"
                  wide
                />
                <TextArea
                  label="请求体"
                  value={body}
                  onChange={setBody}
                  mono
                  json
                  jsonAllowText
                  rows={4}
                  hint="直接按文本发送；JSON 请自行保证格式。支持 {{变量}} 与动态变量。"
                />
                <details className="details" ref={advancedRef}>
                  <summary>
                    高级：请求头与超时
                    {headerEntries.length > 0 && <span className="details-count">{headerEntries.length} 个请求头</span>}
                  </summary>
                  <div className="details-content stack">
                    <StringMapRows
                      label="请求头"
                      value={headers}
                      onChange={setHeaders}
                      namePlaceholder="请求头名，如 Authorization"
                      valuePlaceholder="值，如 Bearer {{token}}"
                      addLabel="添加请求头"
                    />
                    <TextArea
                      label="请求头 · JSON"
                      value={headers}
                      onChange={setHeaders}
                      mono
                      json
                      rows={3}
                      hint={'与上方表格同步。例如 {"Authorization":"Bearer {{token}}","Content-Type":"application/json"}'}
                    />
                    <TextField
                      label="超时（秒）"
                      value={timeout}
                      onChange={setTimeout}
                      type="number"
                      hint="1–60 秒，默认 30。"
                      error={timeoutError}
                    />
                  </div>
                </details>
                <Alert type="warning">这会向所选环境发送一次真实请求，可能产生业务数据；请确认目标地址与可写范围。</Alert>
                <div className="actions">
                  <Button type="submit" variant="primary" busy={action.busy}>
                    <Send size={14} />
                    发送请求
                  </Button>
                </div>
              </div>
            </fieldset>
          </form>
        </Panel>
        <Panel
          title="响应"
          extra={
            result ? (
              <span className="inline">
                <Badge value={result.executionStatus} />
                {result.httpStatus !== null && <Badge>HTTP {result.httpStatus}</Badge>}
                <Badge>
                  <Clock size={12} />
                  {result.durationMs} ms
                </Badge>
              </span>
            ) : undefined
          }
        >
          {action.busy ? (
            <Loading text="正在向所选环境发送真实请求…" />
          ) : !result ? (
            <div className="idle-pane">
              <Globe2 size={30} />
              <h3>等待发送请求</h3>
              <p>选择环境并点击「发送请求」后，这里会显示真实的状态码、耗时、响应头与响应体，并可一键另存为用例。</p>
            </div>
          ) : (
            <div className="stack">
              {result.error && <Alert>{result.error}</Alert>}
              <p className="text-sm mono wrap">
                {result.request.method} {result.request.url}
              </p>
              {result.response && (
                <>
                  <details className="details">
                    <summary className="text-sm">响应头 · {Object.keys(result.response.headers).length} 项</summary>
                    <div className="details-content">
                      <Code value={result.response.headers} />
                    </div>
                  </details>
                  <div className="copy-row">
                    <span className="compare-label">响应体</span>
                    <CopyButton text={typeof result.response.body === 'string' ? result.response.body : JSON.stringify(result.response.body, null, 2)} label="复制响应" />
                  </div>
                  <Code value={result.response.body} />
                </>
              )}
              {result.assertions.length > 0 && (
                <Alert type={result.assertions.every((item) => item.passed) ? 'success' : 'warning'}>
                  {result.assertions
                    .map((item) => `${item.passed ? '通过' : '失败'}：${item.name}${item.error ? `（${item.error}）` : ''}`)
                    .join('；')}
                </Alert>
              )}
              {result.logs.length > 0 && (
                <details className="details">
                  <summary className="text-sm">执行日志 · {result.logs.length} 行</summary>
                  <div className="details-content">
                    <ul className="text-sm">
                      {result.logs.map((line, index) => (
                        <li key={index}>{line}</li>
                      ))}
                    </ul>
                  </div>
                </details>
              )}
              <details className="details">
                <summary className="text-sm">可复制的 curl 命令</summary>
                <div className="details-content stack">
                  <Code value={curlText} />
                  <div className="copy-row">
                    <span className="muted text-sm">变量占位符需替换为真实值。</span>
                    <CopyButton text={curlText} label="复制 curl" />
                  </div>
                </div>
              </details>
              <div className="actions">
                <Button onClick={openSave}>
                  <Save size={14} />
                  另存为用例
                </Button>
              </div>
            </div>
          )}
        </Panel>
      </div>
      {saving && (
        <Modal title="另存为测试用例" onClose={() => setSaving(false)} busy={saveAction.busy}>
          <div className="stack">
            <Alert>{saveAction.error}</Alert>
            <Alert type="info">
              保存的是当前请求定义（含变量引用），不会保存本次响应；若请求头或请求体含明文密钥，将随用例保存，建议改用 {'{{环境变量}}'}{' '}
              引用。
            </Alert>
            <TextField label="用例标题 *" value={title} onChange={setTitle} required />
            <SelectField label="所属系统 *" value={systemId} onChange={setSystemId} options={data.systems.filter((s) => !s.archived)} required />
            <div className="field">
              <span className="field-label">请求超时（秒）</span>
              <span className="text-sm">{timeout.trim() ? `${timeout.trim()} 秒` : '未填写'}</span>
              {timeoutError ? (
                <span className="field-hint field-error" role="alert">
                  {timeoutError}
                </span>
              ) : (
                <span className="field-hint">允许 1–60 秒；无效时请先在「高级：请求头与超时」中修正。</span>
              )}
            </div>
            <div className="modal-footer">
              <Button onClick={() => setSaving(false)} disabled={saveAction.busy}>
                取消
              </Button>
              <Button variant="primary" busy={saveAction.busy} onClick={() => void saveCase()}>
                保存用例
              </Button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
