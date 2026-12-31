import { useEffect, useMemo, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Download, Upload } from 'lucide-react';
import { isRecord, parseJson, previewPostman, pretty } from './domain';
import { editSnapshot } from './editingSafety';
import { OpenApiImport } from './ImportOpenApi';
import { TrafficImport } from './TrafficImport';
import { useAction, useData, useStore } from './store';
import { Alert, Badge, Button, Code, CopyButton, Empty, Field, PageHeader, Panel, SelectField, TextArea, useUnsavedChanges } from './ui';
const JSON_EXAMPLE = '[{"title":"查询订单","priority":"P1","steps":["打开订单列表"],"expected":"显示订单"}]';
interface ImportSummary {
  collectionId: string;
  count: number;
  scenarioId: string;
}
interface ImportResult extends ImportSummary {
  warnings?: string[];
}
// Persist navigation metadata only; even warnings can echo sensitive imported content.
function importSummary(value: unknown): ImportSummary | null {
  if (
    !isRecord(value) ||
    typeof value.collectionId !== 'string' ||
    typeof value.scenarioId !== 'string' ||
    typeof value.count !== 'number' ||
    !Number.isSafeInteger(value.count) ||
    value.count < 0
  )
    return null;
  return { collectionId: value.collectionId, count: value.count, scenarioId: value.scenarioId };
}
function CaseTextImport({
  format,
  active,
  action,
  onImported,
}: {
  format: 'json' | 'csv';
  active: boolean;
  action: ReturnType<typeof useAction>;
  onImported: () => void;
}) {
  const formatLabel = format.toUpperCase();
  const data = useData();
  const { mutate } = useStore();
  const [text, setText] = useState('');
  const [systemId, setSystemId] = useState('');
  const [count, setCount] = useState<number | null>(null);
  const [baseline, setBaseline] = useState(() => editSnapshot({ text, systemId }));
  const dirty = editSnapshot({ text, systemId }) !== baseline;
  useUnsavedChanges(active && dirty, { busy: action.busy });
  function change(value: string) {
    setText(value);
    setCount(null);
  }
  function downloadTemplate() {
    const csv = '\ufeff标题,能力,类型,优先级,步骤,预期\r\n查询订单,,API,P1,"打开订单列表，查询订单","显示订单详情"\r\n';
    const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = '用例导入模板.csv';
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  return (
    <section hidden={!active} aria-label={`${formatLabel} 用例导入`}>
      <Panel title={`${formatLabel} 用例导入`}>
        <form
          className="stack"
          onSubmit={(e) => {
            e.preventDefault();
            void action.act(async () => {
              const result = await mutate<{ count: number }>('/import/cases', { text, systemId });
              setCount(result.count);
              setBaseline(editSnapshot({ text, systemId }));
              onImported();
            });
          }}
        >
          <p className="muted">
            {format === 'json'
              ? '导入 JSON 用例数组。使用英文键，标题 title 必填。'
              : '导入带表头的 CSV。中英文表头可混用、调整顺序或省略可选列；标题必填。'}
          </p>
          {format === 'csv' && (
            <Button type="button" onClick={downloadTemplate}>
              <Download size={14} />
              下载 CSV 模板
            </Button>
          )}
          {format === 'csv' && (
            <details className="details">
              <summary>CSV 字段与填写要求</summary>
              <div className="details-content stack">
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>CSV 字段（中文 / English）</th>
                        <th>填写要求</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr>
                        <td>标题 / title</td>
                        <td>必填，1–500 字，不可为空。</td>
                      </tr>
                      <tr>
                        <td>能力 / module / moduleId</td>
                        <td>可选，填写目标系统内唯一的能力名称或 ID（兼容旧表头「模块」「capability」）；留空表示未关联能力。</td>
                      </tr>
                      <tr>
                        <td>类型 / type</td>
                        <td>API、UI、UNIT、E2E 或 MANUAL；默认 API。</td>
                      </tr>
                      <tr>
                        <td>优先级 / priority / pri</td>
                        <td>P0、P1 或 P2；默认 P1。</td>
                      </tr>
                      <tr>
                        <td>步骤 / steps；预期 / expected / expect</td>
                        <td>可选文本；含逗号或换行时用双引号包裹，内容中的双引号写为两个双引号。</td>
                      </tr>
                      <tr>
                        <td>耗时 / duration</td>
                        <td>仅兼容旧模板，不保存也不影响真实执行耗时。</td>
                      </tr>
                    </tbody>
                  </table>
                </div>
                <p className="muted text-sm">
                  不接受未知、重复或空表头；每行列数须与表头一致。无表头旧 CSV
                  仅支持完整七列：标题、能力、类型、优先级、耗时、步骤、预期，且类型和优先级必须填写。
                </p>
              </div>
            </details>
          )}
          {format === 'json' && (
            <details className="details">
              <summary>JSON 字段与示例</summary>
              <div className="details-content stack">
                <p className="muted text-sm">
                  支持 title、moduleId、type、priority、steps、expected、request、tags、assertions、extract；steps 可为字符串数组。
                </p>
                <div className="copy-row">
                  <span className="compare-label">最小示例</span>
                  <CopyButton text={JSON_EXAMPLE} label="复制示例" />
                </div>
                <Code value={JSON_EXAMPLE} />
              </div>
            </details>
          )}
          <Alert>{action.error}</Alert>
          {count !== null && <Alert type="success">已导入 {count} 条用例。</Alert>}
          <SelectField
            label="导入目标系统"
            value={systemId}
            onChange={(v) => {
              setSystemId(v);
              setCount(null);
            }}
            options={data.systems.filter((s) => !s.archived)}
            required
          />
          <Field label={`${formatLabel} 文件`}>
            <input
              type="file"
              accept={format === 'json' ? '.json,application/json' : '.csv,text/csv'}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (!file) return;
                void action.act(async () => {
                  if (file.size > 2_000_000) throw new Error('文件不能超过 2 MB。');
                  change(await file.text());
                });
              }}
            />
          </Field>
          <TextArea label={`用例 ${formatLabel} 内容`} value={text} onChange={change} mono json={format === 'json'} rows={6} required />
          <Alert type="warning">
            最多 200 条。仅有文本步骤的用例保留为手工用例；JSON 中配置 request.url 的用例才能使用 HTTP 执行器。整批校验通过后写入。
          </Alert>
          <Button type="submit" variant="primary" busy={action.busy} disabled={!systemId || !text.trim() || count !== null}>
            导入用例
          </Button>
        </form>
      </Panel>
    </section>
  );
}

export function ImportPostmanPage() {
  const data = useData();
  const { mutate } = useStore();
  const action = useAction();
  const fileAction = useAction();
  const jsonAction = useAction();
  const csvAction = useAction();
  const busy = action.busy || fileAction.busy || jsonAction.busy || csvAction.busy;
  const [importType, setImportType] = useState('');
  const [text, setText] = useState('');
  const [envText, setEnvText] = useState('');
  const [systemId, setSystemId] = useState('');
  const [moduleId, setModuleId] = useState('');
  const [baseline, setBaseline] = useState(() => editSnapshot({ importType, text, envText, systemId, moduleId }));
  const draft = editSnapshot({ importType, text, envText, systemId, moduleId });
  const dirty = draft !== baseline;
  const markImported = () => setBaseline(editSnapshot({ importType, text, envText, systemId, moduleId }));
  useUnsavedChanges(dirty, { busy });
  const moduleOptions = data.modules
    .filter((m) => m.systemId === systemId)
    .map((m) => ({ id: m.id, name: `${m.name} · ${data.domains.find((d) => d.id === m.domainId)?.name || '未归域'}` }));
  const [result, setResult] = useState<ImportResult | null>(() => {
    try {
      const raw = sessionStorage.getItem('radar-last-import');
      return raw ? importSummary(JSON.parse(raw)) : null;
    } catch {
      return null;
    }
  });
  const resultRef = useRef<HTMLDivElement>(null);
  const errorRef = useRef<HTMLDivElement>(null);
  const importError = fileAction.error || action.error;
  useEffect(() => {
    if (!importError || busy || importType !== 'postman') return;
    errorRef.current?.focus();
    errorRef.current?.scrollIntoView({ block: 'center' });
  }, [importError, busy, importType]);
  useEffect(() => {
    try {
      const summary = importSummary(result);
      if (summary) sessionStorage.setItem('radar-last-import', JSON.stringify(summary));
      else sessionStorage.removeItem('radar-last-import');
    } catch {}
  }, [result]);
  useEffect(() => {
    const receive = (event: Event) => {
      const summary = importSummary((event as CustomEvent<unknown>).detail);
      if (summary) setResult(summary);
    };
    window.addEventListener('radar-import-complete', receive);
    return () => window.removeEventListener('radar-import-complete', receive);
  }, []);
  useEffect(() => {
    if (result) resultRef.current?.scrollIntoView({ block: 'nearest' });
  }, [result]);
  const preview = useMemo(() => {
    if (!text.trim()) return { rows: [], error: '', name: '' };
    try {
      const value = parseJson(text, 'Collection');
      const rows = previewPostman(value);
      const name = isRecord(value) && isRecord(value.info) ? String(value.info.name || '未命名 Collection') : '未命名 Collection';
      return { rows, error: '', name };
    } catch (e) {
      return { rows: [], error: e instanceof Error ? e.message : '无法解析 Collection', name: '' };
    }
  }, [text]);
  async function readFile(file: File | undefined, setter: (value: string) => void) {
    if (!file) return;
    if (file.size > 20 * 1024 * 1024) throw new Error('文件超过 20MB，请拆分 Collection 后导入。');
    setter(await file.text());
    setResult(null);
  }
  return (
    <>
      <PageHeader
        eyebrow="资产导入"
        title="导入测试资产"
        description="先选择资产类型，再选择目标系统。Postman 保留原始请求与脚本并生成场景；OpenAPI/Swagger 文档与 mock 录制流量生成待校验用例骨架；JSON、CSV 导入已有用例。"
        actions={
          importType === 'postman' && (
            <Button
              busy={fileAction.busy}
              disabled={busy}
              onClick={() =>
                void fileAction.act(async () => {
                  const response = await fetch('/examples/shop.postman_collection.json');
                  if (!response.ok) throw new Error(`示例加载失败（HTTP ${response.status}）`);
                  setText(pretty(await response.json()));
                  setResult(null);
                })
              }
            >
              <Download size={14} />
              载入商城示例
            </Button>
          )
        }
      />
      <fieldset className="stack" disabled={busy} aria-busy={busy} style={{ border: 0, padding: 0, margin: 0, minWidth: 0 }}>
        <div className="toolbar">
          <SelectField
            label="资产类型"
            value={importType}
            onChange={setImportType}
            options={[
              { id: 'postman', name: 'Postman Collection' },
              { id: 'openapi', name: 'OpenAPI / Swagger 文档' },
              { id: 'json', name: 'JSON 用例数组' },
              { id: 'csv', name: 'CSV 用例表格' },
              { id: 'traffic', name: 'mock 录制流量' },
            ]}
            placeholder="选择要导入的资产类型"
          />
        </div>
        {!importType && (
          <Panel title="选择要导入的资产类型">
            <div className="stack">
              <p className="muted text-sm">选一种类型后，下方原位展开对应表单；也可以直接用上面的下拉框切换。</p>
              <div className="import-picks">
                {[
                  { id: 'postman', name: 'Postman Collection', text: '保留原始请求与脚本，导入后生成回归场景。' },
                  { id: 'openapi', name: 'OpenAPI / Swagger 文档', text: '按接口生成「断言待校验」用例骨架。' },
                  { id: 'json', name: 'JSON 用例数组', text: '导入已写好的用例，标题必填。' },
                  { id: 'csv', name: 'CSV 用例表格', text: '表格批量导入，可先下载模板。' },
                  { id: 'traffic', name: 'mock 录制流量', text: 'HAR 或录制数组生成「断言待校验」用例草稿。' },
                ].map((option) => (
                  <button key={option.id} type="button" className="import-pick" onClick={() => setImportType(option.id)}>
                    <span className="check-card-title">{option.name}</span>
                    <span className="text-sm muted">{option.text}</span>
                  </button>
                ))}
              </div>
            </div>
          </Panel>
        )}
        {importType === 'postman' && importError && (
          <div ref={errorRef} tabIndex={-1} aria-label="导入错误">
            <Alert>{importError}</Alert>
          </div>
        )}
        <div ref={resultRef}>
          {result && (
            <Panel
              title="导入完成"
              extra={
                <Button variant="ghost small" onClick={() => setResult(null)}>
                  收起
                </Button>
              }
            >
              <div className="stack">
                <Alert type="success">已从真实 Collection 导入 {result.count} 个用例。</Alert>
                {result.warnings?.map((w, i) => (
                  <Alert key={i} type="warning">
                    {w}
                  </Alert>
                ))}
                <div className="actions">
                  <Link className="btn" to="/cases">
                    查看用例库
                  </Link>
                  <Link className="btn" to="/environments">
                    配置执行环境
                  </Link>
                  {result.scenarioId && (
                    <Link className="btn primary" to={`/scenarios/${result.scenarioId}`}>
                      查看生成的场景
                    </Link>
                  )}
                </div>
                <p className="muted text-sm">去配置环境或查看用例后，回到本页仍会保留这条导入结果与入口。</p>
              </div>
            </Panel>
          )}
        </div>
        <form
          hidden={importType !== 'postman'}
          onSubmit={(e) => {
            e.preventDefault();
            if (busy) return;
            fileAction.setError('');
            void action.act(async () => {
              if (!systemId) throw new Error('请选择目标系统。');
              const collection = parseJson(text, 'Collection');
              if (!previewPostman(collection).length) throw new Error('Collection 中没有可导入的请求。');
              const environment = envText.trim() ? parseJson(envText, 'Postman Environment') : undefined;
              if (environment !== undefined && !isRecord(environment)) throw new Error('Postman Environment 必须为 JSON 对象。');
              const { collectionId, count, scenarioId, warnings } = await mutate<ImportResult>('/import/postman', {
                collection,
                ...(environment ? { environment } : {}),
                systemId,
                ...(moduleId ? { moduleId } : {}),
              });
              try {
                sessionStorage.setItem('radar-last-import', JSON.stringify({ collectionId, count, scenarioId }));
              } catch {}
              window.dispatchEvent(new CustomEvent('radar-import-complete', { detail: { collectionId, count, scenarioId } }));
              setResult({ collectionId, count, scenarioId, warnings });
              markImported();
            });
          }}
        >
          <div className="grid">
            <Panel title="01 / 选择来源">
              <div className="stack">
                <Field label="Collection JSON 文件">
                  <input
                    className="file-picker"
                    type="file"
                    accept=".json,application/json"
                    onChange={(e) => void fileAction.act(() => readFile(e.target.files?.[0], setText))}
                  />
                </Field>
                <TextArea
                  label="或粘贴 Collection JSON *"
                  value={text}
                  onChange={(v) => {
                    setText(v);
                    setResult(null);
                    fileAction.setError('');
                    action.setError('');
                  }}
                  mono
                  json
                  rows={12}
                  required
                />
                <details className="details">
                  <summary>可选：导入 Postman Environment 变量</summary>
                  <div className="details-content stack">
                    <Field label="Environment JSON 文件">
                      <input
                        type="file"
                        accept=".json,application/json"
                        onChange={(e) => void fileAction.act(() => readFile(e.target.files?.[0], setEnvText))}
                      />
                    </Field>
                    <TextArea
                      label="Environment JSON"
                      value={envText}
                      onChange={(v) => {
                        setEnvText(v);
                        fileAction.setError('');
                        action.setError('');
                      }}
                      mono
                      json
                      rows={5}
                    />
                    <p className="muted text-sm">环境原文可能包含密钥，请仅导入可信内容。变量与脚本由后端解析和执行。</p>
                  </div>
                </details>
              </div>
            </Panel>
            <Panel title="02 / 预览与映射">
              <div className="stack">
                <SelectField
                  label="目标系统 *"
                  value={systemId}
                  onChange={(v) => {
                    setSystemId(v);
                    setModuleId('');
                  }}
                  options={data.systems.filter((s) => !s.archived)}
                  required
                />
                <SelectField
                  label="目标能力（可选）"
                  value={moduleId}
                  onChange={setModuleId}
                  options={moduleOptions.map((m) => ({
                    ...m,
                    name: moduleOptions.some((other) => other.id !== m.id && other.name === m.name) ? `${m.name} · ${m.id}` : m.name,
                  }))}
                  placeholder="不指定能力"
                />
                {!data.systems.some((s) => !s.archived) && (
                  <Alert type="warning">
                    导入前需要<Link to="/systems">创建系统</Link>。
                  </Alert>
                )}
                <Alert>{preview.error}</Alert>
                {preview.rows.length ? (
                  <>
                    <div className="inline">
                      <h3>{preview.name}</h3>
                      <Badge>{preview.rows.length} 个请求</Badge>
                    </div>
                    <div className="check-list" style={{ maxHeight: 380 }}>
                      {preview.rows.map((r, i) => (
                        <div key={i}>
                          <div className="inline">
                            <Badge>{r.method}</Badge>
                            <strong className="text-sm">{r.name}</strong>
                          </div>
                          <p className="mono muted text-sm wrap">{r.url}</p>
                          <p className="cell-sub">请求级脚本：{r.scripts} · 原始脚本完整保留</p>
                        </div>
                      ))}
                    </div>
                    <Alert type="warning">
                      仅导入可信的 Collection；执行器不是恶意脚本沙箱。原始测试 /
                      前置脚本会真实执行；请求顺序由场景编排控制，不支持脚本动态跳转 setNextRequest。
                    </Alert>
                  </>
                ) : (
                  <Empty title="等待 Collection" description="选择文件、粘贴 JSON，或载入仓库中的商城示例。" />
                )}
                <Button
                  type="submit"
                  variant="primary"
                  busy={action.busy}
                  disabled={!systemId || !preview.rows.length || !!preview.error || !!result}
                >
                  <Upload size={14} />
                  {result ? '此 Collection 已导入' : '确认映射并导入'}
                </Button>
              </div>
            </Panel>
          </div>
        </form>
        <CaseTextImport format="json" active={importType === 'json'} action={jsonAction} onImported={markImported} />
        <CaseTextImport format="csv" active={importType === 'csv'} action={csvAction} onImported={markImported} />
        <OpenApiImport active={importType === 'openapi'} onImported={markImported} />
        {importType === 'traffic' && <TrafficImport active onImported={markImported} />}
      </fieldset>
    </>
  );
}
