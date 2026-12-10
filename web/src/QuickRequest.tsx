import { useState } from 'react';
import { Clock, Globe2, Save, Send } from 'lucide-react';
import { api } from './api';
import { parseStringMap } from './domain';
import { useAction, useData, useStore } from './store';
import { Alert, Badge, Button, Code, Modal, PageHeader, Panel, SelectField, TextArea, TextField } from './ui';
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

  const environment = data.environments.find((item) => item.id === environmentId);
  const send = () =>
    action.act(async () => {
      if (!environment) throw new Error('请选择执行环境。');
      if (!url.trim()) throw new Error('请填写请求路径或完整 URL。');
      const seconds = Number(timeout);
      if (!Number.isFinite(seconds) || seconds <= 0 || seconds > 60) throw new Error('超时时间需在 1–60 秒之间。');
      setResult(
        await api<QuickRequestResult>('/quick-requests', {
          method: 'POST',
          body: { environmentId, method, url, headers: parseStringMap(headers, '请求头'), body, timeout: seconds },
        }),
      );
    });
  const openSave = () => {
    setTitle(`${method} ${url}`.slice(0, 120));
    setSystemId(environment?.systemId || data.systems[0]?.id || '');
    setSaving(true);
  };
  const saveCase = () =>
    saveAction.act(async () => {
      if (!systemId) throw new Error('请选择用例所属系统。');
      if (!title.trim()) throw new Error('请填写用例标题。');
      const seconds = Number(timeout);
      await save('cases', {
        title: title.trim(),
        systemId,
        type: 'API',
        priority: 'P1',
        tags: [],
        steps: '',
        expected: '',
        automation: 'http',
        request: { method, url, headers: parseStringMap(headers, '请求头'), body, timeout: seconds },
        assertions: [],
        extract: [],
        browserSteps: [],
      });
      notify('已另存为测试用例');
      setSaving(false);
    });

  return (
    <>
      <PageHeader
        eyebrow="执行配置"
        title="接口快速测"
        description="选环境、填方法 / 路径 / 请求头 / 请求体，直接发一次真实 HTTP 请求并查看状态、耗时与响应；不需要先建系统 → 域 → 能力 → 用例四层模型。响应中的环境密钥会被脱敏。"
        actions={
          <Button variant="primary" busy={action.busy} onClick={() => void send()}>
            <Send size={14} />
            发送请求
          </Button>
        }
      />
      <div className="stack">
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
                <div className="form-grid">
                  <TextField
                    label="路径或完整 URL *"
                    value={url}
                    onChange={setUrl}
                    placeholder="/health 或 https://api.example.com/health"
                    hint="以 / 开头时拼接到环境基础地址；支持 {{变量}} 引用。"
                    wide
                  />
                  <TextField label="超时（秒）" value={timeout} onChange={setTimeout} type="number" hint="1–60 秒。" />
                </div>
                <TextArea
                  label="请求头 · JSON"
                  value={headers}
                  onChange={setHeaders}
                  mono
                  rows={3}
                  hint={'例如 {"Authorization":"Bearer {{token}}","Content-Type":"application/json"}'}
                />
                <TextArea
                  label="请求体"
                  value={body}
                  onChange={setBody}
                  mono
                  rows={5}
                  hint="直接按文本发送；JSON 请自行保证格式。支持 {{变量}} 与动态变量。"
                />
                <Alert type="warning">这会向所选环境发送一次真实请求，可能产生业务数据；请确认目标地址与可写范围。</Alert>
              </div>
            </fieldset>
          </form>
        </Panel>
        {result && (
          <Panel
            title="响应"
            extra={
              <span className="inline">
                <Badge value={result.executionStatus} />
                {result.httpStatus !== null && <Badge>HTTP {result.httpStatus}</Badge>}
                <Badge>
                  <Clock size={12} />
                  {result.durationMs} ms
                </Badge>
              </span>
            }
          >
            <div className="stack">
              {result.error && <Alert>{result.error}</Alert>}
              <p className="text-sm mono wrap">
                {result.request.method} {result.request.url}
              </p>
              {result.response && (
                <>
                  <div className="inline">
                    <Globe2 size={14} className="muted" />
                    <span className="text-sm muted">响应头 {Object.keys(result.response.headers).length} 项</span>
                  </div>
                  <details className="details">
                    <summary className="text-sm">查看响应头</summary>
                    <div className="details-content">
                      <Code value={result.response.headers} />
                    </div>
                  </details>
                  <h3>响应体</h3>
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
                  <summary className="text-sm">执行日志</summary>
                  <div className="details-content">
                    <ul className="text-sm">
                      {result.logs.map((line, index) => (
                        <li key={index}>{line}</li>
                      ))}
                    </ul>
                  </div>
                </details>
              )}
              <div className="actions">
                <Button onClick={openSave}>
                  <Save size={14} />
                  另存为用例
                </Button>
              </div>
            </div>
          </Panel>
        )}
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
            <SelectField label="所属系统 *" value={systemId} onChange={setSystemId} options={data.systems} required />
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
