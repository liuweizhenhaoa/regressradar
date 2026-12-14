import { useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ScanSearch, Upload } from 'lucide-react';
import {
  groupKeys,
  groupState,
  openApiSourcePayload,
  selectionSummary,
  specTypeLabel,
  toggleGroup,
  toggleKey,
  validateOpenApiSource,
  variantLabel,
  type OpenApiCommitResult,
  type OpenApiPreview,
} from './openapi';
import { editSnapshot } from './editingSafety';
import { useAction, useData, useStore } from './store';
import { Alert, Badge, Button, Empty, Field, Panel, SelectField, TextField, useUnsavedChanges } from './ui';

export function OpenApiImport({ active, onImported }: { active: boolean; onImported: () => void }) {
  const data = useData();
  const { mutate } = useStore();
  const previewAction = useAction();
  const commitAction = useAction();
  const fileAction = useAction();
  const busy = previewAction.busy || commitAction.busy || fileAction.busy;
  const [text, setText] = useState('');
  const [url, setUrl] = useState('');
  const [preview, setPreview] = useState<OpenApiPreview | null>(null);
  const [source, setSource] = useState<{ text: string } | { url: string } | null>(null);
  const [keys, setKeys] = useState<string[]>([]);
  const [systemChoice, setSystemChoice] = useState('');
  const [result, setResult] = useState<OpenApiCommitResult | null>(null);
  const [baseline, setBaseline] = useState(() => editSnapshot({ text, url, keys, systemChoice }));
  const dirty = editSnapshot({ text, url, keys, systemChoice }) !== baseline;
  useUnsavedChanges(active && dirty, { busy });
  const sourceErrors = validateOpenApiSource(text, url);
  const summary = useMemo(() => (preview ? selectionSummary(preview.cases, keys) : { total: 0, normal: 0 }), [preview, keys]);
  const systemOptions = preview
    ? [
        ...(preview.system.existingId ? [] : [{ id: 'new', name: `新建系统：${preview.system.name}` }]),
        ...data.systems
          .filter((s) => !s.archived || s.id === preview.system.existingId)
          .map((s) => ({ id: s.id, name: s.id === preview.system.existingId ? `${s.name}（复用，文档同名）` : s.name })),
      ]
    : [];
  function invalidate() {
    setPreview(null);
    setSource(null);
    setKeys([]);
    setResult(null);
    previewAction.setError('');
    commitAction.setError('');
  }
  return (
    <section hidden={!active} aria-label="OpenAPI / Swagger 导入">
      <div className="grid">
        <Panel title="01 / 选择文档来源">
          <div className="stack">
            <p className="muted">
              支持 OpenAPI 3.x 与 Swagger 2.0，JSON 或 YAML。可上传文件，或填写服务暴露的文档地址（如 /v3/api-docs、/swagger.json）。
            </p>
            <Field label="文档文件（.json / .yaml / .yml）">
              <input
                className="file-picker"
                type="file"
                accept=".json,.yaml,.yml,application/json,text/yaml"
                onChange={(e) =>
                  void fileAction.act(async () => {
                    const file = e.target.files?.[0];
                    if (!file) return;
                    if (file.size > 10_000_000) throw new Error('文件超过 10 MB，请拆分后导入。');
                    setText(await file.text());
                    setUrl('');
                    invalidate();
                  })
                }
              />
            </Field>
            <TextField
              label="或文档 URL"
              value={url}
              onChange={(v) => {
                setUrl(v);
                if (v.trim()) setText('');
                invalidate();
              }}
              placeholder="http://127.0.0.1:8080/v3/api-docs"
            />
            <Alert>{fileAction.error || previewAction.error}</Alert>
            {sourceErrors.length > 0 && (text.trim() || url.trim()) && <Alert type="warning">{sourceErrors[0]}</Alert>}
            <Button
              type="button"
              variant={preview && !result ? undefined : 'primary'}
              busy={previewAction.busy}
              disabled={busy || sourceErrors.length > 0 || (!text.trim() && !url.trim())}
              onClick={() =>
                void previewAction.act(async () => {
                  const payload = openApiSourcePayload(text, url);
                  const plan = await mutate<OpenApiPreview>('/import/openapi/preview', payload);
                  setPreview(plan);
                  setSource(payload);
                  setKeys(plan.cases.map((c) => c.key));
                  setResult(null);
                  setSystemChoice(plan.system.existingId || 'new');
                })
              }
            >
              <ScanSearch size={14} />
              解析预览
            </Button>
            <Alert type="warning">
              仅导入可信文档；URL 由后端请求。生成的断言是骨架（状态码/必含字段），全部标记「断言待校验」，不会伪装成已确认契约。
            </Alert>
          </div>
        </Panel>
        <Panel title="02 / 预览与勾选">
          <div className="stack">
            {!preview ? (
              <Empty title="等待解析" description="选择文件或填写 URL 后点「解析预览」，这里会列出将生成的系统、域、能力与用例。" />
            ) : (
              <>
                <div className="inline">
                  <h3>{preview.name}</h3>
                  <Badge>{specTypeLabel(preview.specType)}</Badge>
                  <Badge>{preview.operationCount} 个接口</Badge>
                  <Badge>{preview.caseCount} 条用例骨架</Badge>
                </div>
                <p className="muted text-sm">
                  来源标记 <code>{preview.sourceTag}</code> · 域：核心域（默认） · 每个能力附带正常请求冒烟场景
                  {preview.environment ? ` · 导入环境 baseUrl：${preview.environment.baseUrl}` : ''}
                </p>
                <SelectField label="目标系统 *" value={systemChoice} onChange={setSystemChoice} options={systemOptions} required />
                {preview.system.willCreate && systemChoice === 'new' && (
                  <p className="muted text-sm">
                    将创建系统「{preview.system.name}」（标识 {preview.system.code}）与默认域「核心域」。
                  </p>
                )}
                <div className="check-list" style={{ maxHeight: 420 }}>
                  {preview.capabilities.map((cap) => {
                    const group = groupKeys(preview.cases, cap.name);
                    const state = groupState(keys, group);
                    return (
                      <div key={cap.name} className="stack">
                        <label className="inline">
                          <input
                            type="checkbox"
                            checked={state === 'all'}
                            ref={(el) => {
                              if (el) el.indeterminate = state === 'some';
                            }}
                            onChange={() => setKeys(toggleGroup(keys, group))}
                          />
                          <strong>能力 · {cap.name}</strong>
                          <span className="muted text-sm">
                            {group.filter((k) => keys.includes(k)).length}/{group.length} 条
                          </span>
                        </label>
                        {preview.cases
                          .filter((c) => c.capability === cap.name)
                          .map((c) => (
                            <label key={c.key} className="inline" style={{ paddingLeft: 22 }}>
                              <input type="checkbox" checked={keys.includes(c.key)} onChange={() => setKeys(toggleKey(keys, c.key))} />
                              <Badge>{c.method}</Badge>
                              <span className="text-sm">{c.title}</span>
                              <span className="muted text-sm">
                                {variantLabel(c.variant)} · 期望 {String(c.assertions[0]?.expected ?? '—')}
                              </span>
                            </label>
                          ))}
                      </div>
                    );
                  })}
                </div>
                {preview.warnings.map((w, i) => (
                  <Alert key={i} type="warning">
                    {w}
                  </Alert>
                ))}
                <Alert>{commitAction.error}</Alert>
                <Button
                  type="button"
                  variant="primary"
                  busy={commitAction.busy}
                  disabled={busy || !systemChoice || summary.total === 0 || !!result}
                  onClick={() =>
                    void commitAction.act(async () => {
                      if (!source) throw new Error('请先解析预览。');
                      const committed = await mutate<OpenApiCommitResult>('/import/openapi', {
                        ...source,
                        keys,
                        ...(systemChoice !== 'new' ? { systemId: systemChoice } : {}),
                      });
                      setResult(committed);
                      setBaseline(editSnapshot({ text, url, keys, systemChoice }));
                      onImported();
                    })
                  }
                >
                  <Upload size={14} />
                  {result ? '本文档已导入' : `确认勾选并导入（${summary.total} 条用例 · ${summary.normal} 条正常请求）`}
                </Button>
              </>
            )}
          </div>
        </Panel>
      </div>
      {result && (
        <Panel title="导入完成">
          <div className="stack">
            <Alert type="success">
              已导入 {result.count} 条用例（来源 {result.sourceTag}），挂接 {result.capabilityCount} 个能力，生成{' '}
              {result.scenarioIds.length} 个冒烟场景{result.environmentId ? '，并创建导入环境' : ''}。所有断言标记「断言待校验」。
            </Alert>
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
              {result.scenarioIds[0] && (
                <Link className="btn primary" to={`/scenarios/${result.scenarioIds[0]}`}>
                  查看冒烟场景
                </Link>
              )}
            </div>
            <p className="muted text-sm">重复导入同一文档到同一系统会被拦截跳过，不会产生重复资产。</p>
          </div>
        </Panel>
      )}
    </section>
  );
}
