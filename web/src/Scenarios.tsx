import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowDown, ArrowLeft, ArrowUp, Copy, GitBranch, Pencil, Play, Plus, Trash2, Zap } from 'lucide-react';
import { api } from './api';
import {
  automationLabel,
  capabilityOf,
  errorMessage,
  formatDate,
  moveItem,
  parseArray,
  parseStringMap,
  pretty,
  relativeTime,
  validExtract,
} from './domain';
import { QuickRun } from './QuickRun';
import { ExtractRows, StringMapRows } from './rowEditors';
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
  Field,
  FormFooter,
  Modal,
  PageHeader,
  Panel,
  RailFacts,
  SelectField,
  TextArea,
  TextField,
  options,
  useBackToList,
  useSelection,
} from './ui';
import type { Extract, Module, Scenario, TestCase } from './types';
interface StepDraft {
  key: string;
  caseId: string;
  variables: string;
  extract: string;
}
function StepCaseField({
  index,
  caseId,
  cases,
  modules,
  onChange,
}: {
  index: number;
  caseId: string;
  cases: TestCase[];
  modules: Module[];
  onChange: (v: string) => void;
}) {
  const [query, setQuery] = useState('');
  const [moduleId, setModuleId] = useState(() => cases.find((c) => c.id === caseId)?.moduleId || '');
  const q = query.trim().toLowerCase();
  const matched = cases.filter(
    (c) => (!moduleId || c.moduleId === moduleId) && (!q || c.title.toLowerCase().includes(q) || c.id === caseId),
  );
  const pickCapability = (v: string) => {
    setModuleId(v);
    if (v && caseId && cases.find((c) => c.id === caseId)?.moduleId !== v) onChange('');
  };
  return (
    <div className="stack">
      <div className="form-grid">
        <SelectField label={`步骤 ${index} 能力`} value={moduleId} onChange={pickCapability} options={modules} placeholder="全部能力" />
        <Field label="关键词筛选">
          <input
            className="step-filter"
            aria-label={`筛选步骤 ${index} 分支用例`}
            placeholder="按关键词筛选分支用例，例如：余额不足"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </Field>
      </div>
      <SelectField
        label={`步骤 ${index} 分支用例 *`}
        value={caseId}
        onChange={onChange}
        options={matched.map((c) => ({
          id: c.id,
          name: `${moduleId ? '' : `${capabilityOf(modules, c)?.name || '未关联能力'} / `}${c.title} · ${automationLabel(c.automation)}`,
        }))}
        required
      />
      {(q || moduleId) && (
        <span className="field-hint">
          匹配 {matched.length} 个分支用例{matched.length ? '' : '，请调整能力或关键词'}
        </span>
      )}
    </div>
  );
}
function ScenarioEditor({ item, onClose }: { item?: Scenario; onClose: () => void }) {
  const data = useData();
  const { save } = useStore();
  const action = useAction();
  const errorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!action.error || action.busy) return;
    errorRef.current?.focus();
    errorRef.current?.scrollIntoView({ block: 'center' });
  }, [action.error, action.busy]);
  const [name, setName] = useState(item?.name || '');
  const [description, setDescription] = useState(item?.description || '');
  const [systemId, setSystemId] = useState(item?.systemId || '');
  const [priority, setPriority] = useState(item?.priority || 'P1');
  const [steps, setSteps] = useState<StepDraft[]>(() =>
    (item?.steps || []).map((s) => ({
      key: crypto.randomUUID(),
      caseId: s.caseId,
      variables: pretty(s.variables),
      extract: pretty(s.extract),
    })),
  );
  const patchStep = (index: number, field: 'caseId' | 'variables' | 'extract', value: string) =>
    setSteps((list) => list.map((s, i) => (i === index ? { ...s, [field]: value } : s)));
  return (
    <Modal
      title={item ? '编辑回归场景' : '新建回归场景'}
      heading={<EditableTitle value={name} onChange={setName} label="场景名称" fallback="未命名场景" disabled={action.busy} />}
      onClose={onClose}
      busy={action.busy}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void action.act(async () => {
            if (!name.trim()) throw new Error('请输入场景名称。');
            if (!steps.length) throw new Error('场景需要至少一个步骤。');
            const parsedSteps = steps.map((s, i) => {
              if (!data.cases.some((c) => c.id === s.caseId)) throw new Error(`步骤 ${i + 1} 请选择有效的分支用例。`);
              return {
                caseId: s.caseId,
                variables: parseStringMap(s.variables, `步骤 ${i + 1} 变量`),
                extract: parseArray<Extract>(s.extract, `步骤 ${i + 1} 提取`, validExtract),
              };
            });
            await save('scenarios', { name, description, systemId: systemId || undefined, priority, steps: parsedSteps }, item?.id);
            onClose();
          });
        }}
      >
        {action.error && (
          <div ref={errorRef} tabIndex={-1} aria-label="场景编辑错误">
            <Alert>{action.error}</Alert>
          </div>
        )}
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            <SelectField label="所属系统（可选）" value={systemId} onChange={setSystemId} options={data.systems.filter((s) => !s.archived)} placeholder="跨系统场景" />
            <details className="details">
              <summary>
                选填：描述与优先级
                {(description || priority !== 'P1') && <span className="details-count">已调整</span>}
              </summary>
              <div className="details-content stack">
                <TextArea label="场景描述" value={description} onChange={setDescription} rows={2} />
                <SelectField
                  label="场景优先级 *"
                  value={priority}
                  onChange={(v) => setPriority(v as Scenario['priority'])}
                  options={options(['P0', 'P1', 'P2'])}
                  required
                  hint="默认 P1；P0 用于核心必测链路。"
                />
              </div>
            </details>
            <Alert type="info">
              场景 = 能力的有序组合：每一步先选能力，再选它的一个分支用例。前一步的响应可提取变量传给后续步骤，用上移 / 下移调整顺序。
            </Alert>
            {steps.map((s, i) => (
              <div className="scenario-step" key={s.key}>
                <div className="scenario-step-header">
                  <span className="step-index">{String(i + 1).padStart(2, '0')}</span>
                  <h3>场景步骤</h3>
                  <div className="actions">
                    <Button
                      variant="ghost icon"
                      aria-label={`上移步骤 ${i + 1}`}
                      disabled={i === 0}
                      onClick={() => setSteps((list) => moveItem(list, i, i - 1))}
                    >
                      <ArrowUp size={15} />
                    </Button>
                    <Button
                      variant="ghost icon"
                      aria-label={`下移步骤 ${i + 1}`}
                      disabled={i === steps.length - 1}
                      onClick={() => setSteps((list) => moveItem(list, i, i + 1))}
                    >
                      <ArrowDown size={15} />
                    </Button>
                    <Button
                      variant="ghost icon"
                      aria-label={`删除步骤 ${i + 1}`}
                      onClick={() => setSteps((list) => list.filter((_, n) => n !== i))}
                    >
                      <Trash2 size={15} />
                    </Button>
                  </div>
                </div>
                <div className="stack">
                  <StepCaseField
                    index={i + 1}
                    caseId={s.caseId}
                    cases={data.cases}
                    modules={data.modules}
                    onChange={(v) => patchStep(i, 'caseId', v)}
                  />
                  <details className="details">
                    <summary>
                      高级：变量传递（可选）
                      {(s.variables.trim() !== '{}' || s.extract.trim() !== '[]') && <span className="details-count">已配置</span>}
                    </summary>
                    <div className="details-content stack">
                      <StringMapRows
                        label={`步骤 ${i + 1} 输入变量`}
                        value={s.variables}
                        onChange={(v) => patchStep(i, 'variables', v)}
                        namePlaceholder="变量名，如 userId"
                        valuePlaceholder="值，如 {{createdUserId}}"
                        addLabel="添加输入变量"
                      />
                      <ExtractRows
                        label={`步骤 ${i + 1} 响应提取`}
                        value={s.extract}
                        onChange={(v) => patchStep(i, 'extract', v)}
                      />
                      <div className="form-grid">
                        <TextArea
                          label={`步骤 ${i + 1} 输入变量 · JSON`}
                          value={s.variables}
                          onChange={(v) => patchStep(i, 'variables', v)}
                          mono
                          json
                          rows={3}
                          hint={'与上方表格同步。字符串对象，如 {"userId":"{{createdUserId}}"}'}
                        />
                        <TextArea
                          label={`步骤 ${i + 1} 响应提取 · JSON`}
                          value={s.extract}
                          onChange={(v) => patchStep(i, 'extract', v)}
                          mono
                          json
                          rows={3}
                          hint={'与上方表格同步。如 [{"name":"orderId","path":"data.id"}]'}
                        />
                      </div>
                    </div>
                  </details>
                </div>
              </div>
            ))}
            <Button
              onClick={() => setSteps((list) => [...list, { key: crypto.randomUUID(), caseId: '', variables: '{}', extract: '[]' }])}
              disabled={!data.cases.length}
            >
              <Plus size={14} />
              添加步骤
            </Button>
            {!data.cases.length && <Alert type="warning">请先在用例库创建或导入分支用例。</Alert>}
          </div>
        </fieldset>
        <FormFooter busy={action.busy} onClose={onClose} />
      </form>
    </Modal>
  );
}
export function ScenariosPage() {
  const data = useData();
  const { mutate, notify } = useStore();
  const [editing, setEditing] = useState<Scenario | 'new' | null>(null);
  const [params, setParams] = useSearchParams();
  const [quick, setQuick] = useState<Scenario | null>(null);
  const [cloning, setCloning] = useState('');
  const [cloneError, setCloneError] = useState<{ item: Scenario; message: string } | null>(null);
  const cloneErrorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!cloneError) return;
    cloneErrorRef.current?.focus();
    cloneErrorRef.current?.scrollIntoView({ block: 'center' });
  }, [cloneError]);
  function cloneScenario(item: Scenario) {
    if (cloning) return;
    setCloning(item.id);
    setCloneError(null);
    void (async () => {
      try {
        const copy = await mutate<Scenario>(`/scenarios/${encodeURIComponent(item.id)}/clone`);
        notify(`已复制场景「${copy.name}」`);
      } catch (e) {
        setCloneError({ item, message: errorMessage(e) });
      } finally {
        setCloning('');
      }
    })();
  }
  const query = params.get('q') || '';
  const systemId = params.get('system') || '';
  const priority = params.get('priority') || '';
  const [selectedId, select] = useSelection();
  const focus = selectedId ? data.scenarios.find((s) => s.id === selectedId) : undefined;
  const [lastRuns, setLastRuns] = useState<Record<string, LastRunItem> | null>(null);
  const [lastRunError, setLastRunError] = useState('');
  const [lastRunTick, setLastRunTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLastRunError('');
    api<{ items: Record<string, LastRunItem> }>('/cases/last-run', { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted) setLastRuns(next.items);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setLastRunError(errorMessage(e));
      });
    return () => controller.abort();
  }, [lastRunTick, data.runCounts.total, data.runCounts.active]);
  function update(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true, flushSync: true });
  }
  const list = data.scenarios.filter(
    (s) =>
      (!systemId || (systemId === 'cross-system' ? !s.systemId : s.systemId === systemId)) &&
      (!priority || s.priority === priority) &&
      `${s.name} ${s.description}`.toLowerCase().includes(query.trim().toLowerCase()),
  );
  // 列表「最近验证」列与右栏概要用同一口径：取步骤用例里最新的一次执行。
  const latestRunOf = (s: Scenario) =>
    s.steps
      .map((step) => lastRuns?.[step.caseId])
      .filter((r): r is LastRunItem => !!r)
      .sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime())[0];
  return (
    <>
      <PageHeader
        eyebrow="业务链路"
        title="回归场景"
        description="把能力按业务顺序组合成一条链路：每一步选一个能力的分支用例，例如「登录 → 下单 → 支付」；前一步的响应可以传给下一步使用。"
        actions={
          <Button variant="primary" onClick={() => setEditing('new')} disabled={!data.cases.length}>
            <Plus size={14} />
            新建场景
          </Button>
        }
      />
      <div className="toolbar">
        <TextField label="搜索场景" value={query} onChange={(v) => update('q', v)} placeholder="场景名称或描述" />
        <SelectField
          label="所属系统"
          value={systemId}
          onChange={(v) => update('system', v)}
          options={[...data.systems, { id: 'cross-system', name: '跨系统场景' }]}
          placeholder="全部系统"
        />
        <SelectField
          label="优先级"
          value={priority}
          onChange={(v) => update('priority', v)}
          options={options(['P0', 'P1', 'P2'])}
          placeholder="全部优先级"
        />
      </div>
      {cloneError && (
        <div className="banner" ref={cloneErrorRef} tabIndex={-1} aria-label="复制场景失败">
          <Alert
            action={
              <Button variant="small" busy={cloning === cloneError.item.id} onClick={() => cloneScenario(cloneError.item)}>
                重试复制
              </Button>
            }
          >
            复制场景「{cloneError.item.name}」未确认成功：{cloneError.message} 重试前请先确认库里是否已生成副本，避免重复场景。
          </Alert>
        </div>
      )}
      <div className="md-columns">
        <div className="md-main">
          {list.length ? (
            <Panel
              title={`场景库 · ${list.length}`}
              extra={<span className="muted text-sm">全库 {data.scenarios.length} 个场景 · 点击行在右侧看组合链</span>}
              padded={false}
            >
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>场景</th>
                      <th>优先级</th>
                      <th>所属系统</th>
                      <th>有序步骤</th>
                      <th>最近验证</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.map((s) => {
                      const latest = latestRunOf(s);
                      return (
                        <tr
                          key={s.id}
                          className={s.id === selectedId ? 'row-selected' : ''}
                          onClick={(e) => {
                            if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                            select(s.id === selectedId ? null : s.id);
                          }}
                        >
                          <td>
                            <button
                              type="button"
                              className="cell-title"
                              aria-pressed={s.id === selectedId}
                              onClick={() => select(s.id === selectedId ? null : s.id)}
                            >
                              {s.name}
                            </button>
                          </td>
                          <td>
                            <Badge value={s.priority} />
                          </td>
                          <td>{data.systems.find((sys) => sys.id === s.systemId)?.name || '跨系统'}</td>
                          <td className="text-sm">{s.steps.length} 步</td>
                          <td>
                            {lastRuns === null ? (
                              <span className="muted text-sm">加载中…</span>
                            ) : lastRunError ? (
                              <span className="muted text-sm">暂不可用</span>
                            ) : latest ? (
                              <Link className="inline text-sm" to={`/runs?sel=${latest.runId}`} title={latest.runName}>
                                <Badge value={latest.status} />
                                <span className="muted text-sm" title={formatDate(latest.at)}>
                                  {relativeTime(latest.at)}
                                </span>
                              </Link>
                            ) : (
                              <span className="muted text-sm">未执行</span>
                            )}
                          </td>
                          <td>
                            <div className="table-actions">
                              <Button
                                variant="primary small"
                                onClick={() => setQuick(s)}
                                aria-label={`快速执行 ${s.name}`}
                                title="快速执行（一步发起）"
                              >
                                <Zap size={13} />
                                执行
                              </Button>
                              <details className="details">
                                <summary>更多操作</summary>
                                <div className="details-content stack">
                                  <Link className="btn ghost small" to={`/regression?scenario=${s.id}`}>
                                    <Play size={13} />
                                    执行向导 →
                                  </Link>
                                  <Button variant="ghost small" onClick={() => setEditing(s)} aria-label={`编辑场景 ${s.name}`}>
                                    <Pencil size={13} />
                                    编辑场景
                                  </Button>
                                  <Button
                                    variant="ghost small"
                                    busy={cloning === s.id}
                                    onClick={() => cloneScenario(s)}
                                    aria-label={`复制场景 ${s.name}`}
                                    title="复制为新场景（名称加「副本」）"
                                  >
                                    <Copy size={13} />
                                    复制
                                  </Button>
                                  <DeleteButton entity="scenarios" id={s.id} name={s.name} />
                                </div>
                              </details>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </Panel>
          ) : (
            <Panel padded={false}>
              <Empty
                title={data.scenarios.length ? '没有匹配的场景' : '还没有回归场景'}
                description={
                  data.scenarios.length
                    ? '当前筛选没有匹配结果，清除筛选可恢复查看已有场景。'
                    : '先创建用例，再将它们组织成有序业务链路；Postman 导入也会生成场景。'
                }
                action={
                  data.scenarios.length ? (
                    <Button onClick={() => setParams({}, { replace: true })}>清除筛选</Button>
                  ) : (
                    <Link className="btn" to="/cases">
                      前往用例库
                    </Link>
                  )
                }
              />
            </Panel>
          )}
        </div>
        <DetailSide
          open={!!focus}
          onClose={() => select(null)}
          title={focus?.name || ''}
          idle={
            <>
              <Panel title="场景库概览">
                <RailFacts
                  items={[
                    ['场景总数', data.scenarios.length],
                    ['跨系统场景', data.scenarios.filter((s) => !s.systemId).length],
                    ['P0 链路', data.scenarios.filter((s) => s.priority === 'P0').length],
                    ['筛选命中', list.length],
                  ]}
                />
              </Panel>
              <Panel title="选中一条看详情" className="grow">
                <div className="stack">
                  <p className="muted text-sm">点击场景行：右侧给出场景描述、能力组合链、步骤最近执行与执行 / 编辑动作，不再跳整页。</p>
                  <p className="muted text-sm">窄屏（≤1100）时详情改为侧滑抽屉。</p>
                  <Button variant="small" onClick={() => setEditing('new')} disabled={!data.cases.length}>
                    <Plus size={13} />
                    新建场景
                  </Button>
                </div>
              </Panel>
            </>
          }
        >
          {focus && (
            <ScenarioSide
              item={focus}
              lastRuns={lastRuns}
              lastRunError={lastRunError}
              onRetryLastRun={() => setLastRunTick((n) => n + 1)}
              onEdit={() => setEditing(focus)}
              onQuick={() => setQuick(focus)}
              onClone={() => cloneScenario(focus)}
              cloning={cloning === focus.id}
            />
          )}
        </DetailSide>
      </div>
      {editing && <ScenarioEditor item={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} />}
      {quick && (
        <QuickRun initial={{ name: `${quick.name} · 快速执行`, caseIds: [], scenarioIds: [quick.id] }} onClose={() => setQuick(null)} />
      )}
    </>
  );
}
interface LastRunItem {
  runId: string;
  runName: string;
  status: string;
  at: string;
}
function ScenarioSide({
  item,
  lastRuns,
  lastRunError,
  onRetryLastRun,
  onEdit,
  onQuick,
  onClone,
  cloning,
}: {
  item: Scenario;
  lastRuns: Record<string, LastRunItem> | null;
  lastRunError: string;
  onRetryLastRun: () => void;
  onEdit: () => void;
  onQuick: () => void;
  onClone: () => void;
  cloning: boolean;
}) {
  const data = useData();
  const stepCases = item.steps.map((step) => data.cases.find((c) => c.id === step.caseId));
  const stepRuns = item.steps.map((step) => lastRuns?.[step.caseId]);
  const latestRun = stepRuns.filter((r): r is LastRunItem => !!r).sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime())[0];
  const extractCount = item.steps.reduce((n, s) => n + (s.extract?.length || 0), 0);
  return (
    <>
      <Panel title="常用动作">
        <div className="stack">
          <Button variant="primary" onClick={onQuick} title="跳过向导，一步发起">
            <Zap size={14} />
            立即执行
          </Button>
          <Button onClick={onEdit}>
            <Pencil size={14} />
            编辑与排序
          </Button>
          <div className="inline">
            <Link className="btn ghost small" to={`/regression?scenario=${item.id}`}>
              <Play size={13} />
              执行向导 →
            </Link>
            <Link className="btn ghost small" to={`/scenarios/${item.id}`}>
              完整详情 <span aria-hidden="true">→</span>
            </Link>
          </div>
          <div className="inline">
            <Button variant="ghost small" busy={cloning} onClick={onClone} title="复制为新场景（名称加「副本」）">
              <Copy size={13} />
              复制
            </Button>
            <DeleteButton entity="scenarios" id={item.id} name={item.name} />
          </div>
        </div>
      </Panel>
      <Panel title="场景概要">
        <div className="stack">
          <p className="muted text-sm wrap">{item.description || '未填写场景描述'}</p>
          <RailFacts
            items={[
              ['所属系统', data.systems.find((s) => s.id === item.systemId)?.name || '跨系统'],
              ['优先级', <Badge value={item.priority} />],
              ['有序步骤', `${item.steps.length} 步`],
              ['提取变量', `${extractCount} 个`],
              [
                '最近验证',
                latestRun ? (
                  <Link to={`/runs?sel=${latestRun.runId}`}>
                    <Badge value={latestRun.status} /> {relativeTime(latestRun.at)}
                  </Link>
                ) : (
                  <span className="muted">尚无执行记录</span>
                ),
              ],
            ]}
          />
        </div>
      </Panel>
      <Panel
        title={
          <span className="inline">
            <GitBranch size={15} />
            能力组合链
          </span>
        }
        className="grow"
      >
        <div className="compose-rail">
          {item.steps.map((_step, i) => {
            const c = stepCases[i];
            const cap = c ? capabilityOf(data.modules, c) : undefined;
            return (
              <div className="compose-node" key={i}>
                <span className="step-index">{i + 1}</span>
                {cap ? (
                  <Link className="compose-cap" to={`/systems?sel=${cap.id}`}>
                    {cap.name}
                  </Link>
                ) : (
                  <span className="compose-cap">{c ? '未关联能力' : '用例已删除'}</span>
                )}
                {c ? (
                  <Link className="compose-branch" to={`/cases?sel=${c.id}`}>
                    {c.title}
                  </Link>
                ) : (
                  <span className="compose-branch">—</span>
                )}
              </div>
            );
          })}
        </div>
      </Panel>
      <Panel
        title="步骤最近执行"
        extra={
          lastRunError ? (
            <Button variant="small" onClick={onRetryLastRun}>
              重试
            </Button>
          ) : undefined
        }
      >
        {lastRunError ? (
          <Alert>最近执行加载失败：{lastRunError}</Alert>
        ) : !lastRuns ? (
          <p className="muted text-sm">正在读取各步骤最近一次真实执行结果…</p>
        ) : (
          <div className="coverage-list">
            {item.steps.map((_step, i) => {
              const run = stepRuns[i];
              return (
                <div className="coverage-item" key={i}>
                  <span className="cell-clip" title={stepCases[i]?.title || '用例已删除'}>
                    {i + 1}. {stepCases[i]?.title || '用例已删除'}
                  </span>
                  {run ? (
                    <Link className="inline" to={`/runs?sel=${run.runId}`} title={run.runName}>
                      <Badge value={run.status} />
                    </Link>
                  ) : (
                    <span className="muted text-sm">未执行</span>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Panel>
    </>
  );
}
export function ScenarioDetail() {
  const { id } = useParams();
  const data = useData();
  const navigate = useNavigate();
  const back = useBackToList('/scenarios');
  const item = data.scenarios.find((s) => s.id === id);
  const [edit, setEdit] = useState(false);
  const [quick, setQuick] = useState(false);
  const [lastRuns, setLastRuns] = useState<Record<string, LastRunItem> | null>(null);
  const [lastRunError, setLastRunError] = useState('');
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLastRuns(null);
    setLastRunError('');
    api<{ items: Record<string, LastRunItem> }>('/cases/last-run', { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted) setLastRuns(next.items);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setLastRunError(errorMessage(e));
      });
    return () => controller.abort();
  }, [tick]);
  if (!item)
    return (
      <Empty
        title="场景不存在或已删除"
        action={
          <Link className="btn" to="/scenarios">
            返回场景库
          </Link>
        }
      />
    );
  const stepCases = item.steps.map((step) => data.cases.find((c) => c.id === step.caseId));
  const stepRuns = item.steps.map((step) => lastRuns?.[step.caseId]);
  const latestRun = stepRuns.filter((r): r is LastRunItem => !!r).sort((a, b) => new Date(b.at).getTime() - new Date(a.at).getTime())[0];
  const extractCount = item.steps.reduce((n, s) => n + (s.extract?.length || 0), 0);
  const variableLinks = item.steps.flatMap((step, i) =>
    (step.extract || []).map((x) => ({
      name: x.name,
      from: i + 1,
      usedBy: item.steps
        .map((later, j) => (j > i && Object.values(later.variables || {}).some((v) => v.includes(`{{${x.name}}}`)) ? j + 1 : 0))
        .filter(Boolean),
    })),
  );
  return (
    <>
      <div className="toolbar">
        <Button variant="ghost small" onClick={back}>
          <ArrowLeft size={14} />
          返回上一页
        </Button>
        <Link className="btn ghost small" to="/scenarios">
          前往场景库
        </Link>
      </div>
      <PageHeader
        eyebrow={`场景 / ${data.systems.find((s) => s.id === item.systemId)?.name || '未指定系统'}`}
        title={item.name}
        description={item.description || '有序业务回归链路'}
        actions={
          <>
            <DeleteButton entity="scenarios" id={item.id} name={item.name} onDeleted={() => navigate('/scenarios')} />
            <Button onClick={() => setEdit(true)}>编辑与排序</Button>
            <Button onClick={() => setQuick(true)} title="跳过向导，一步发起">
              <Zap size={14} />
              快速执行
            </Button>
            <Link className="btn primary" to={`/regression?scenario=${item.id}`} title="跳转到回归执行向导页面">
              <Play size={14} />
              执行场景
            </Link>
          </>
        }
      />
      <div className="detail-columns">
        <div className="stack">
          <Panel
            title={
              <span className="inline">
                <GitBranch size={15} />
                能力组合链
              </span>
            }
            extra={<span className="text-sm muted">每一步 = 一个能力的一个分支情形</span>}
          >
            <div className="compose-rail">
              {item.steps.map((_step, i) => {
                const c = stepCases[i];
                const cap = c ? capabilityOf(data.modules, c) : undefined;
                return (
                  <div className="compose-node" key={i}>
                    <span className="step-index">{i + 1}</span>
                    {cap ? (
                      <Link className="compose-cap" to={`/capabilities/${cap.id}`}>
                        {cap.name}
                      </Link>
                    ) : (
                      <span className="compose-cap">{c ? '未关联能力' : '用例已删除'}</span>
                    )}
                    <span className="compose-branch">{c?.title || '—'}</span>
                  </div>
                );
              })}
            </div>
          </Panel>
          <Panel
            title="步骤明细"
            extra={
              <span className="text-sm muted">
                {item.steps.length} 步 · {extractCount} 个提取变量
              </span>
            }
            padded={false}
          >
            <div className="step-list">
              {item.steps.map((step, i) => {
                const c = stepCases[i];
                const cap = c ? capabilityOf(data.modules, c) : undefined;
                const hasVariables = Object.keys(step.variables || {}).length > 0;
                const hasExtract = !!step.extract?.length;
                return (
                  <div className="step-list-row" key={i}>
                    <span className="step-index">{String(i + 1).padStart(2, '0')}</span>
                    <div className="step-list-main">
                      <div className="inline">
                        {c ? (
                          <Link className="cell-title" to={`/cases/${c.id}`}>
                            {c.title}
                          </Link>
                        ) : (
                          <span className="muted">引用用例已删除</span>
                        )}
                        {cap && (
                          <Link className="tag" to={`/capabilities/${cap.id}`}>
                            {cap.name}
                          </Link>
                        )}
                        {c && <Badge>{automationLabel(c.automation)}</Badge>}
                        {stepRuns[i] && <Badge value={stepRuns[i]!.status} />}
                      </div>
                      {(hasVariables || hasExtract) && (
                        <details className="details">
                          <summary>
                            变量传递
                            <span className="details-count">
                              {Object.keys(step.variables || {}).length} 输入 / {step.extract?.length || 0} 提取
                            </span>
                          </summary>
                          <div className="details-content stack">
                            {hasVariables && (
                              <div className="stack">
                                <span className="text-sm muted">输入变量定义</span>
                                <Code value={step.variables} />
                              </div>
                            )}
                            {hasExtract && (
                              <div className="stack">
                                <span className="text-sm muted">响应变量提取</span>
                                <Code value={step.extract} />
                              </div>
                            )}
                          </div>
                        </details>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </Panel>
        </div>
        <div className="rail">
          <Panel title="场景概要">
            <dl className="rail-facts">
              <div>
                <dt>所属系统</dt>
                <dd>{data.systems.find((s) => s.id === item.systemId)?.name || '跨系统'}</dd>
              </div>
              <div>
                <dt>优先级</dt>
                <dd>
                  <Badge value={item.priority} />
                </dd>
              </div>
              <div>
                <dt>有序步骤</dt>
                <dd>{item.steps.length} 步</dd>
              </div>
              <div>
                <dt>最近验证</dt>
                <dd>
                  {latestRun ? (
                    <Link to={`/runs/${latestRun.runId}`}>
                      <Badge value={latestRun.status} /> {relativeTime(latestRun.at)}
                    </Link>
                  ) : (
                    <span className="muted">尚无执行记录</span>
                  )}
                </dd>
              </div>
            </dl>
          </Panel>
          <Panel
            title="步骤最近执行"
            className="grow"
            extra={
              lastRunError ? (
                <Button variant="small" onClick={() => setTick((t) => t + 1)}>
                  重试
                </Button>
              ) : undefined
            }
          >
            {lastRunError ? (
              <Alert>最近执行加载失败：{lastRunError}</Alert>
            ) : !lastRuns ? (
              <p className="muted text-sm">正在读取各步骤最近一次真实执行结果…</p>
            ) : (
              <div className="coverage-list">
                {item.steps.map((_step, i) => {
                  const run = stepRuns[i];
                  return (
                    <div className="coverage-item" key={i}>
                      <span className="cell-clip" title={stepCases[i]?.title || '用例已删除'}>
                        {i + 1}. {stepCases[i]?.title || '用例已删除'}
                      </span>
                      {run ? (
                        <Link className="inline" to={`/runs/${run.runId}`} title={run.runName}>
                          <Badge value={run.status} />
                          <span className="text-sm muted">{relativeTime(run.at)}</span>
                        </Link>
                      ) : (
                        <span className="muted text-sm">未执行</span>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </Panel>
          <Panel title="变量传递链">
            {variableLinks.length ? (
              <div className="coverage-list">
                {variableLinks.map((link, i) => (
                  <div className="coverage-item" key={i}>
                    <code>{`{{${link.name}}}`}</code>
                    <span className="text-sm muted">
                      步骤 {link.from} 提取{link.usedBy.length ? ` → 步骤 ${link.usedBy.join('、')} 使用` : ' · 暂无后续步骤使用'}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="muted text-sm">还没有配置响应提取；在「编辑与排序」里为步骤添加提取变量，即可把上游响应传给下游步骤。</p>
            )}
          </Panel>
        </div>
      </div>
      {edit && <ScenarioEditor item={item} onClose={() => setEdit(false)} />}
      {quick && (
        <QuickRun initial={{ name: `${item.name} · 快速执行`, caseIds: [], scenarioIds: [item.id] }} onClose={() => setQuick(false)} />
      )}
    </>
  );
}
