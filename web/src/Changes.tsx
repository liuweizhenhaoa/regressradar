import { useEffect, useRef, useState } from 'react';
import { api } from './api';
import { errorMessage, formatDate } from './domain';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, FileDiff, GitBranch, Pencil, Play, Plus, ScanLine } from 'lucide-react';
import { useAction, useData, useStore } from './store';
import {
  Alert,
  Badge,
  Button,
  Code,
  DeleteButton,
  DetailSide,
  EditableTitle,
  Empty,
  FormFooter,
  Modal,
  MultiSelect,
  PageHeader,
  Panel,
  RailFacts,
  SelectField,
  TextArea,
  TextField,
  useBackToList,
  useSelection,
} from './ui';
import type { Analysis, Change } from './types';
export function ChangeEditor({ item, onClose, onSaved }: { item?: Change; onClose: () => void; onSaved?: (change: Change) => void }) {
  const data = useData();
  const { save } = useStore();
  const action = useAction();
  const [title, setTitle] = useState(item?.title || '');
  const [description, setDescription] = useState(item?.description || '');
  const [diff, setDiff] = useState(item?.diff || '');
  const [modules, setModules] = useState(item?.modules || []);
  const [prUrl, setPrUrl] = useState(item?.prUrl || '');
  const [repoPath, setRepoPath] = useState(item?.repoPath || '');
  const [baseRef, setBaseRef] = useState(item?.baseRef || '');
  const [headRef, setHeadRef] = useState(item?.headRef || '');
  const [diffBusy, setDiffBusy] = useState(false);
  const [diffNote, setDiffNote] = useState('');
  const loadDiff = async () => {
    if (!repoPath.trim() || !baseRef.trim()) {
      setDiffNote('请填写仓库路径和起始分支/提交。');
      return;
    }
    setDiffBusy(true);
    setDiffNote('');
    try {
      const result = await api<{ diff: string; fileCount: number; range: string }>('/git/diff', {
        method: 'POST',
        body: { repoPath, baseRef, headRef },
      });
      setDiff(result.diff);
      setDiffNote(
        result.diff ? `已读取 ${result.range} · ${result.fileCount} 个文件` : `范围 ${result.range} 内没有变更`,
      );
    } catch (error) {
      setDiffNote(`读取失败：${errorMessage(error)}`);
    } finally {
      setDiffBusy(false);
    }
  };
  return (
    <Modal
      title={item ? '编辑变更' : '登记代码变更'}
      heading={
        <EditableTitle value={title} onChange={setTitle} label="变更标题" fallback="未命名变更" maxLength={200} disabled={action.busy} />
      }
      onClose={onClose}
      busy={action.busy}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void action.act(async () => {
            if (!title.trim()) throw new Error('请点击顶部标题，填写变更标题。');
            if (!diff.trim() && !description.trim() && !modules.length) throw new Error('请提供 diff、变更说明或关联能力，作为分析依据。');
            if (prUrl && !/^https?:\/\//i.test(prUrl)) throw new Error('PR 链接必须为 http(s) URL。');
            const result = await save('changes', { title, description, diff, modules, repoPath, baseRef, headRef, prUrl: prUrl || undefined }, item?.id);
            onSaved?.(result);
            onClose();
          });
        }}
      >
        <Alert>{action.error}</Alert>
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            <TextArea label="变更说明" value={description} onChange={setDescription} rows={3} />
            <TextArea
              label="粘贴代码 Diff"
              value={diff}
              onChange={setDiff}
              mono
              rows={10}
              hint="粘贴 git diff 或 PR diff。分析器根据文件路径、能力依赖与用例关联生成建议。"
            />
            <MultiSelect
              label="关联能力"
              options={data.modules.map((m) => ({
                id: m.id,
                name: `${data.systems.find((s) => s.id === m.systemId)?.name || '未知系统'} / ${m.name}`,
              }))}
              value={modules}
              onChange={setModules}
            />
            <details className="details" open={!!(repoPath || baseRef)}>
              <summary>
                从 Git 分支读取 Diff
                {diffNote && <span className="details-count">{diff.trim() ? '已填充' : '待读取'}</span>}
              </summary>
              <div className="details-content stack">
                <TextField
                  label="代码仓库路径"
                  value={repoPath}
                  onChange={setRepoPath}
                  placeholder="/Users/me/code/service"
                  hint="服务端本机路径；也可填仓库内子目录，会自动解析到仓库根目录。"
                />
                <div className="inline">
                  <TextField
                    label="起始分支 / 提交"
                    value={baseRef}
                    onChange={setBaseRef}
                    placeholder="main"
                  />
                  <TextField
                    label="结束分支 / 提交"
                    value={headRef}
                    onChange={setHeadRef}
                    placeholder="feature/order-filter（留空则对比工作区）"
                  />
                </div>
                <div className="inline">
                  <Button onClick={() => void loadDiff()} busy={diffBusy}>
                    <GitBranch size={14} />
                    读取 Diff
                  </Button>
                  {diffNote && <span className="text-sm muted wrap">{diffNote}</span>}
                </div>
              </div>
            </details>
            <details className="details" open={!!item?.prUrl}>
              <summary>
                选填：PR / MR 链接
                {prUrl && <span className="details-count">已填写</span>}
              </summary>
              <div className="details-content stack">
                <TextField
                  label="PR / MR 链接"
                  value={prUrl}
                  onChange={setPrUrl}
                  placeholder="https://…"
                  hint="链接仅用于追溯，不会自动读取私有代码仓库。"
                />
              </div>
            </details>
          </div>
        </fieldset>
        <FormFooter busy={action.busy} onClose={onClose} />
      </form>
    </Modal>
  );
}
export function AnalysisPanel({ analysis }: { analysis: Analysis }) {
  const data = useData();
  return (
    <Panel title="影响分析结果" extra={<Badge value={analysis.provider} />}>
      <div className="stack">
        {analysis.analyzedAt && (
          <p className="muted text-sm">
            分析时间：<time dateTime={analysis.analyzedAt}>{formatDate(analysis.analyzedAt)}</time>
          </p>
        )}
        {analysis.stale && (
          <Alert type="warning">此分析已过期：变更、关联资产或分析配置已更新。结果仅供参考，不会自动选入回归范围；请重新分析。</Alert>
        )}
        <p className="text-sm wrap">{analysis.summary}</p>
        <div className="inline">
          <span className="text-sm muted">影响能力</span>
          {analysis.impactedModuleIds.map((id) => (
            <Link key={id} className="tag" to={`/impact?module=${id}`}>
              {data.modules.find((m) => m.id === id)?.name || id}
            </Link>
          ))}
          {!analysis.impactedModuleIds.length && <span className="muted text-sm">未匹配到能力</span>}
        </div>
        {!!analysis.fileMatches?.length && (
          <div className="stack">
            <span className="text-sm muted">变更文件匹配 · {analysis.fileMatches.length}</span>
            {analysis.fileMatches.map((f) => (
              <div className="assertion" key={f.path}>
                <span className="mono wrap">{f.path}</span>
                {f.moduleIds.length ? (
                  f.moduleIds.map((id) => (
                    <Link key={id} className="tag" to={`/impact?module=${id}`}>
                      {data.modules.find((m) => m.id === id)?.name || id}
                    </Link>
                  ))
                ) : (
                  <Badge>未匹配能力</Badge>
                )}
              </div>
            ))}
          </div>
        )}
        {analysis.risks.map((risk, i) => (
          <Alert key={i} type="warning">
            {risk}
          </Alert>
        ))}
        {analysis.recommendations.length ? (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>推荐用例</th>
                  <th>评分</th>
                  <th>推荐依据</th>
                </tr>
              </thead>
              <tbody>
                {analysis.recommendations.map((rec) => (
                  <tr key={rec.caseId}>
                    <td>
                      <Link to={`/cases/${rec.caseId}`}>{data.cases.find((c) => c.id === rec.caseId)?.title || rec.caseId}</Link>
                    </td>
                    <td className="mono">{rec.score}</td>
                    <td>{rec.reason}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="text-sm muted">没有匹配到推荐用例。请补充能力路径与分支用例关联，或手动选择回归范围。</p>
        )}
        {!!analysis.scenarioIds.length && (
          <div className="inline">
            <span className="muted text-sm">关联场景</span>
            {analysis.scenarioIds.map((id) => (
              <Link key={id} className="tag" to={`/scenarios/${id}`}>
                {data.scenarios.find((s) => s.id === id)?.name || id}
              </Link>
            ))}
          </div>
        )}
      </div>
    </Panel>
  );
}
const validationLabels = {
  unanalysed: '未分析',
  stale: '依据已过期',
  unrun: '待执行验证',
  running: '验证进行中',
  failed: '验证未通过',
  passed: '验证通过',
};
function ValidationBadge({ change }: { change: Change }) {
  const status = change.validation?.status;
  return <Badge value={status === 'stale' ? 'blocked' : status}>{status ? validationLabels[status] : '状态待同步'}</Badge>;
}
export function ChangesPage() {
  const { changes, modules } = useData();
  const [editing, setEditing] = useState<Change | 'new' | null>(null);
  const [params, setParams] = useSearchParams();
  const [selectedId, select] = useSelection();
  const focus = selectedId ? changes.find((c) => c.id === selectedId) : undefined;
  const query = params.get('q') || '';
  const status = params.get('status') || '';
  const update = (key: string, value: string) =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        value ? next.set(key, value) : next.delete(key);
        return next;
      },
      { replace: true },
    );
  const list = changes.filter(
    (c) => `${c.title} ${c.description}`.toLowerCase().includes(query.trim().toLowerCase()) && (!status || c.validation?.status === status),
  );
  return (
    <>
      <PageHeader
        eyebrow="变更分析"
        title="变更管理"
        description="从影响分析到回归结果，追踪每条变更是否获得当前配置下的有效验证依据。"
        actions={
          <Button variant="primary" onClick={() => setEditing('new')}>
            <Plus size={14} />
            登记变更
          </Button>
        }
      />
      <div className="toolbar">
        <TextField label="搜索变更" value={query} onChange={(v) => update('q', v)} placeholder="标题或变更说明" />
        <SelectField
          label="验证状态"
          value={status}
          onChange={(v) => update('status', v)}
          options={Object.entries(validationLabels).map(([id, name]) => ({ id, name }))}
          placeholder="全部状态"
        />
        {(query || status) && <Button onClick={() => setParams({})}>清除筛选</Button>}
      </div>
      <div className="md-columns">
        <div className="md-main">
          <Panel title={`变更记录 · ${list.length} / ${changes.length}`} padded={false}>
            {list.length ? (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>变更</th>
                      <th>验证状态</th>
                      <th>关联能力</th>
                      <th>下一步</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.map((c) => (
                      <tr
                        key={c.id}
                        className={c.id === selectedId ? 'row-selected' : ''}
                        onClick={(e) => {
                          if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                          select(c.id === selectedId ? null : c.id);
                        }}
                      >
                        <td>
                          <button
                            type="button"
                            className="cell-title"
                            aria-pressed={c.id === selectedId}
                            onClick={() => select(c.id === selectedId ? null : c.id)}
                          >
                            {c.title}
                          </button>
                          <div className="cell-sub">{c.description.slice(0, 70) || '未提供变更说明'}</div>
                        </td>
                        <td>
                          <ValidationBadge change={c} />
                          {c.validation?.lastRunId && (
                            <div>
                              <Link className="text-sm" to={`/runs?sel=${c.validation.lastRunId}`}>
                                最近执行
                              </Link>
                            </div>
                          )}
                        </td>
                        <td>
                          <div className="inline">
                            {c.modules.map((id) => (
                              <Link className="tag" key={id} to={`/capabilities/${id}`}>
                                {modules.find((m) => m.id === id)?.name || '已删除能力'}
                              </Link>
                            ))}
                            {!c.modules.length && <span className="muted">待分析匹配</span>}
                          </div>
                        </td>
                        <td>
                          <div className="table-actions">
                            {['unanalysed', 'stale'].includes(c.validation?.status || '') ? (
                              <Button variant="small" onClick={() => select(c.id)}>
                                分析影响
                              </Button>
                            ) : (
                              <Link className="btn small" to={`/regression?change=${c.id}`}>
                                发起回归
                              </Link>
                            )}
                            <details className="row-more">
                              <summary className="btn ghost small">更多</summary>
                              <div>
                                <Button variant="ghost small" onClick={() => setEditing(c)}>
                                  编辑
                                </Button>
                                <DeleteButton entity="changes" id={c.id} name={c.title} />
                              </div>
                            </details>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty
                title={query || status ? '没有匹配的变更' : '还没有变更记录'}
                description={query || status ? '调整筛选条件即可恢复已有变更。' : '粘贴真实 Diff，或说明本次修改的能力与业务行为。'}
                action={
                  query || status ? (
                    <Button onClick={() => setParams({})}>清除筛选</Button>
                  ) : (
                    <Button onClick={() => setEditing('new')}>
                      <FileDiff size={14} />
                      登记第一条变更
                    </Button>
                  )
                }
              />
            )}
          </Panel>
        </div>
        <DetailSide
          open={!!focus}
          onClose={() => select(null)}
          title={focus?.title || ''}
          idle={
            <>
              <Panel title="变更概览">
                <RailFacts
                  items={[
                    ['变更总数', changes.length],
                    ['未分析 / 过期', changes.filter((c) => ['unanalysed', 'stale'].includes(c.validation?.status || 'unanalysed')).length],
                    ['验证未通过', changes.filter((c) => c.validation?.status === 'failed').length],
                    ['验证通过', changes.filter((c) => c.validation?.status === 'passed').length],
                  ]}
                />
              </Panel>
              <Panel title="选中一条看详情" className="grow">
                <div className="stack">
                  <p className="muted text-sm">点击变更行：右侧给出验证状态、影响分析摘要与分析 / 回归 / 编辑动作，不再跳整页。</p>
                  <p className="muted text-sm">窄屏（≤1100）时详情改为侧滑抽屉。</p>
                  <Button variant="small" onClick={() => setEditing('new')}>
                    <FileDiff size={13} />
                    登记变更
                  </Button>
                </div>
              </Panel>
            </>
          }
        >
          {focus && <ChangeSide item={focus} onEdit={() => setEditing(focus)} />}
        </DetailSide>
      </div>
      {editing && <ChangeEditor item={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} />}
    </>
  );
}
function ChangeSide({ item, onEdit }: { item: Change; onEdit: () => void }) {
  const data = useData();
  const { refresh } = useStore();
  const action = useAction();
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState('');
  const [tick, setTick] = useState(0);
  const inputsKey = JSON.stringify([item, data.modules, data.cases, data.scenarios, data.settings]);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setLoadError('');
    setAnalysis(null);
    api<Analysis | null>(`/changes/${encodeURIComponent(item.id)}/analysis`, { signal: controller.signal })
      .then((result) => {
        if (!controller.signal.aborted) setAnalysis(result);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setLoadError(errorMessage(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [item.id, inputsKey, tick]);
  async function runAnalysis() {
    await action.act(async () => {
      try {
        const result = await api<Analysis>('/analyze', { method: 'POST', body: { changeId: item.id } });
        setAnalysis(result);
        await refresh();
      } catch (e) {
        // 409：已有更新的结果落库，读回持久化状态，不自动重试提供方。
        setTick((n) => n + 1);
        throw e;
      }
    });
  }
  const needsAnalysis = ['unanalysed', 'stale'].includes(item.validation?.status || 'unanalysed');
  return (
    <>
      <Panel title="常用动作">
        <div className="stack">
          {needsAnalysis ? (
            <Button variant="primary" busy={action.busy} onClick={() => void runAnalysis()}>
              <ScanLine size={14} />
              立即分析
            </Button>
          ) : (
            <Link className="btn primary" to={`/regression?change=${item.id}`} title="跳转到回归执行向导页面">
              <Play size={14} />
              发起回归验证
            </Link>
          )}
          <Button onClick={onEdit}>
            <Pencil size={14} />
            编辑变更
          </Button>
          <div className="inline">
            <Link className="btn ghost small" to={`/changes/${item.id}`}>
              完整详情 <span aria-hidden="true">→</span>
            </Link>
            <DeleteButton entity="changes" id={item.id} name={item.title} />
          </div>
          <Alert>{action.error}</Alert>
        </div>
      </Panel>
      <Panel title="验证状态">
        <RailFacts
          items={[
            ['当前验证', <ValidationBadge change={item} />],
            [
              '最近执行',
              item.validation?.lastRunId ? (
                <Link to={`/runs?sel=${item.validation.lastRunId}`}>查看报告</Link>
              ) : (
                <span className="muted">尚无</span>
              ),
            ],
            ['关联能力', `${item.modules.length} 个`],
            ['影响能力', analysis ? `${analysis.impactedModuleIds.length} 个` : '…'],
          ]}
        />
      </Panel>
      <Panel
        title="影响分析摘要"
        className="grow"
        extra={
          loadError ? (
            <Button variant="small" onClick={() => setTick((n) => n + 1)}>
              重试
            </Button>
          ) : undefined
        }
      >
        {loading ? (
          <p className="muted text-sm">正在读取影响分析…</p>
        ) : loadError ? (
          <Alert>分析加载失败：{loadError}</Alert>
        ) : !analysis ? (
          <p className="muted text-sm">尚未分析。点击「立即分析」根据 diff、关联能力与用例关联生成建议。</p>
        ) : (
          <div className="stack">
            {analysis.stale && <Alert type="warning">分析已过期，请重新分析后再选入回归范围。</Alert>}
            <p className="text-sm wrap">{analysis.summary}</p>
            <div className="inline">
              {analysis.impactedModuleIds.slice(0, 6).map((id) => (
                <Link key={id} className="tag" to={`/systems?sel=${id}`}>
                  {data.modules.find((m) => m.id === id)?.name || id}
                </Link>
              ))}
              {!analysis.impactedModuleIds.length && <span className="muted text-sm">未匹配到能力</span>}
            </div>
            {analysis.recommendations.length > 0 && (
              <div className="stack">
                <span className="text-sm muted">推荐用例 · {analysis.recommendations.length}</span>
                {analysis.recommendations.slice(0, 3).map((rec) => (
                  <Link key={rec.caseId} className="text-sm" to={`/cases?sel=${rec.caseId}`}>
                    {data.cases.find((c) => c.id === rec.caseId)?.title || rec.caseId} →
                  </Link>
                ))}
              </div>
            )}
            <Link className="btn small" to={`/changes/${item.id}`}>
              查看完整分析与文件匹配 →
            </Link>
          </div>
        )}
      </Panel>
    </>
  );
}
export function ChangeDetail() {
  const { id } = useParams();
  // A different detail route must never inherit the previous request's state.
  return <ChangeDetailView key={id} id={id} />;
}
function ChangeDetailView({ id }: { id?: string }) {
  const data = useData();
  const navigate = useNavigate();
  const action = useAction();
  const { refresh } = useStore();
  const [edit, setEdit] = useState(false);
  const [analysis, setAnalysis] = useState<Analysis | null>(null);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const back = useBackToList('/changes');
  const [reload, setReload] = useState(0);
  const requestId = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const item = data.changes.find((c) => c.id === id);
  const inputsKey = JSON.stringify([item, data.modules, data.cases, data.scenarios, data.systems, data.settings]);
  useEffect(() => {
    const ticket = ++requestId.current;
    controller.current?.abort();
    const pending = new AbortController();
    controller.current = pending;
    setAnalysis(null);
    setLoadError('');
    setLoading(true);
    if (id)
      void api<Analysis | null>(`/changes/${encodeURIComponent(id)}/analysis`, { signal: pending.signal })
        .then((result) => {
          if (ticket === requestId.current) setAnalysis(result);
        })
        .catch((error) => {
          if (!pending.signal.aborted && ticket === requestId.current) setLoadError(errorMessage(error));
        })
        .finally(() => {
          if (ticket === requestId.current) setLoading(false);
        });
    else setLoading(false);
    return () => {
      pending.abort();
      controller.current?.abort();
      ++requestId.current;
    };
  }, [id, inputsKey, reload]);
  async function runAnalysis() {
    const ticket = ++requestId.current;
    controller.current?.abort();
    const pending = new AbortController();
    controller.current = pending;
    setLoading(false);
    setLoadError('');
    await action.act(async () => {
      try {
        const result = await api<Analysis>('/analyze', { method: 'POST', body: { changeId: id }, signal: pending.signal });
        if (!pending.signal.aborted && ticket === requestId.current) {
          setAnalysis(result);
          await refresh();
        }
      } catch (error) {
        if (!pending.signal.aborted && ticket === requestId.current) {
          // A 409 may mean a newer result was saved or our result became stale.
          // Read that persisted state; never retry the provider automatically.
          setReload((value) => value + 1);
          throw error;
        }
      }
    });
  }
  if (!item)
    return (
      <Empty
        title="变更不存在或已删除"
        action={
          <Link className="btn" to="/changes">
            返回变更管理
          </Link>
        }
      />
    );
  return (
    <>
      <div className="toolbar">
        <Button variant="ghost small" onClick={back}>
          <ArrowLeft size={14} />
          返回上一页
        </Button>
        <Link className="btn ghost small" to="/changes">
          变更列表
        </Link>
      </div>
      <PageHeader
        eyebrow="变更"
        title={item.title}
        description={item.description || '未填写变更说明'}
        actions={
          <>
            <Button onClick={() => setEdit(true)}>编辑</Button>
            <DeleteButton entity="changes" id={item.id} name={item.title} onDeleted={() => navigate('/changes')} />
            <Link
              className={analysis?.stale ? 'btn' : 'btn primary'}
              title={analysis?.stale ? '分析已过期：进入向导后需重新分析才能选择回归范围' : undefined}
              to={`/regression?change=${item.id}`}
            >
              <Play size={14} />
              发起回归
            </Link>
          </>
        }
      />
      <div className="stack">
        <Alert>{action.error}</Alert>
        <Alert>{loadError}</Alert>
        {loadError && <Button onClick={() => setReload((value) => value + 1)}>重新读取分析</Button>}
        <div className="detail-columns">
          <div className="stack">
            <Panel
              title="变更上下文"
              extra={
                <Button variant="ai" busy={action.busy} onClick={() => void runAnalysis()}>
                  <ScanLine size={14} />
                  {analysis?.stale ? '重新分析' : data.settings.ai.enabled ? '分析影响范围' : '运行规则分析'}
                </Button>
              }
            >
              <div className="stack">
                {item.prUrl && /^https?:\/\//.test(item.prUrl) && (
                  <a href={item.prUrl} target="_blank" rel="noreferrer">
                    {item.prUrl} ↗
                  </a>
                )}
                <div className="inline">
                  <span className="text-sm muted">关联能力</span>
                  {item.modules.map((mid) => (
                    <Badge key={mid}>{data.modules.find((m) => m.id === mid)?.name || mid}</Badge>
                  ))}
                  {!item.modules.length && <span className="muted text-sm">未指定，分析时根据 Diff 匹配</span>}
                </div>
                <Code value={item.diff || '尚未提供 Diff'} />
              </div>
            </Panel>
            {loading && (
              <p className="muted text-sm" role="status">
                正在读取已保存的分析…
              </p>
            )}
            {analysis && <AnalysisPanel analysis={analysis} />}
            {!analysis && !loading && !loadError && (
              <Panel title="影响分析">
                <div className="idle-pane">
                  <ScanLine size={30} />
                  <h3>还没有分析结果</h3>
                  <p>
                    点击上方「{data.settings.ai.enabled ? '分析影响范围' : '运行规则分析'}」，根据 Diff 与能力路径生成推荐用例与风险提示。
                  </p>
                </div>
              </Panel>
            )}
          </div>
          <div className="rail">
            <Panel title="验证状态">
              <div className="stack">
                <span className="inline">
                  <ValidationBadge change={item} />
                </span>
                <p className="muted text-sm">通过状态仅代表当前分析对应的执行结果，不保证全部业务分支覆盖。</p>
                {item.validation?.lastRunId && <Link to={`/runs/${item.validation.lastRunId}`}>查看最近执行依据 →</Link>}
              </div>
            </Panel>
            <Panel title="下一步">
              <div className="stack text-sm">
                {['unanalysed', 'stale'].includes(item.validation?.status || 'unanalysed') ? (
                  <>
                    <p className="muted">先运行影响分析，拿到推荐用例后再进入回归向导。</p>
                    <Button variant="small" busy={action.busy} onClick={() => void runAnalysis()}>
                      <ScanLine size={13} />
                      {analysis?.stale ? '重新分析' : '立即分析'}
                    </Button>
                  </>
                ) : (
                  <>
                    <p className="muted">
                      {item.validation?.status === 'failed'
                        ? '验证未通过：查看报告定位失败，修正后重跑。'
                        : item.validation?.status === 'running'
                          ? '验证执行中，结束后可在报告里确认结论。'
                          : '分析已就绪，发起回归即可获得当前配置下的验证依据。'}
                    </p>
                    <Link className="btn small" to={`/regression?change=${item.id}`} title="跳转到回归执行向导页面">
                      <Play size={13} />
                      发起回归验证
                    </Link>
                  </>
                )}
                <Button variant="ghost small" onClick={() => setEdit(true)}>
                  编辑变更内容
                </Button>
              </div>
            </Panel>
            <Panel title={`关联能力 · ${item.modules.length}`}>
              {item.modules.length ? (
                <div className="stack text-sm">
                  {item.modules.map((mid) => (
                    <Link key={mid} to={`/capabilities/${mid}`}>
                      {data.modules.find((m) => m.id === mid)?.name || '已删除能力'} →
                    </Link>
                  ))}
                </div>
              ) : (
                <p className="muted text-sm">未手动指定能力；分析时会根据 Diff 文件路径自动匹配，也可以在编辑里补充。</p>
              )}
            </Panel>
          </div>
        </div>
      </div>
      {edit && <ChangeEditor item={item} onClose={() => setEdit(false)} />}
    </>
  );
}
