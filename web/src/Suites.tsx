import { useEffect, useMemo, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Clock, ListChecks, Pencil, Play, Plus } from 'lucide-react';
import { api } from './api';
import { errorMessage } from './domain';
import { patrolSummary, resolveSelection, selectionActive, selectionRuleText, suitePurposeHint, suitePurposeLabel, suiteRunSummary } from './domain';
import { useAction, useData, useStore } from './store';
import { Alert, Button, DeleteButton, Empty, Field, Modal, MultiSelect, PageHeader, Panel, SelectField, TextArea, TextField, options, statusLabel } from './ui';
import type { Priority, ReportSubscription, ReportSubscriptionsResponse, RunSummary, SuiteSelection, TestSuite } from './types';

const PURPOSE_OPTIONS = [
  { id: 'smoke', name: '冒烟集 · 合并前必跑' },
  { id: 'regression', name: '回归集 · 发版前完整回归' },
  { id: 'patrol', name: '定时巡检 · 按间隔自动触发' },
];

function timeText(value?: string) {
  if (!value) return '';
  const when = new Date(value);
  if (Number.isNaN(when.getTime())) return value;
  return when.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
}

export function SuitesPage() {
  const data = useData();
  const { mutate, notify } = useStore();
  const navigate = useNavigate();
  const runAction = useAction();
  const [editing, setEditing] = useState<TestSuite | 'new' | null>(null);
  const [query, setQuery] = useState('');
  const [purpose, setPurpose] = useState('');
  const [runningId, setRunningId] = useState('');
  const [subs, setSubs] = useState<ReportSubscription[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    api<ReportSubscriptionsResponse>('/report-subscriptions', { signal: controller.signal })
      .then((r) => { if (!controller.signal.aborted) setSubs(r.items); })
      .catch(() => { if (!controller.signal.aborted) setSubs([]); });
    return () => controller.abort();
  }, [data.runCounts.total]);
  const suites = data.suites || [];
  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    return suites.filter((suite) => {
      if (purpose && suite.purpose !== purpose) return false;
      if (!keyword) return true;
      return `${suite.name} ${suite.description || ''}`.toLowerCase().includes(keyword);
    });
  }, [suites, query, purpose]);
  const envName = (id?: string | null) => data.environments.find((env) => env.id === id)?.name || '';
  async function runSuite(suite: TestSuite) {
    if (runningId) return;
    setRunningId(suite.id);
    const run = await runAction.act(() => mutate<RunSummary>(`/suites/${suite.id}/run`, {}));
    setRunningId('');
    if (run) {
      notify(`已发起执行：${run.name}`);
      navigate(`/runs/${run.id}`);
    }
  }
  return (
    <>
      <PageHeader
        eyebrow="测试资产"
        title="测试套件"
        description="把冒烟集、回归集和定时巡检固定下来：锁定用例、环境与执行策略，一键发起或按间隔自动巡检。"
        actions={
          <Button variant="primary" onClick={() => setEditing('new')}>
            <Plus size={15} /> 新建套件
          </Button>
        }
      />
      {runAction.error && <Alert>{runAction.error}</Alert>}
      <Panel
        title={
          <span className="inline">
            <ListChecks size={15} /> 全部套件
          </span>
        }
        extra={
          <div className="inline">
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="搜索套件名称、说明"
              aria-label="搜索套件"
            />
            <select value={purpose} onChange={(e) => setPurpose(e.target.value)} aria-label="按用途筛选">
              <option value="">全部用途</option>
              <option value="smoke">冒烟集</option>
              <option value="regression">回归集</option>
              <option value="patrol">定时巡检</option>
            </select>
          </div>
        }
        padded={false}
      >
        {suites.length === 0 ? (
          <div className="panel-body">
            <Empty
              title="还没有测试套件"
              description="把常用的一组用例固化成套件，之后一键发起，或开启定时巡检按间隔自动跑。"
              action={
                <Button variant="primary" onClick={() => setEditing('new')}>
                  <Plus size={15} /> 新建套件
                </Button>
              }
            />
          </div>
        ) : filtered.length === 0 ? (
          <div className="panel-body">
            <Empty title="没有匹配的套件" description="换个关键词，或清除用途筛选。" />
          </div>
        ) : (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>套件</th>
                  <th>用途</th>
                  <th>内容</th>
                  <th>执行环境</th>
                  <th>执行策略</th>
                  <th>定时巡检</th>
                  <th>报告推送</th>
                  <th>最近执行</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((suite) => {
                  const latest = suiteRunSummary(data.runs, suite.id);
                  const env = envName(suite.environmentId);
                  const caseCount = suite.caseIds.length;
                  const scenarioCount = suite.scenarioIds.length;
                  return (
                    <tr key={suite.id}>
                      <td>
                        <strong>{suite.name}</strong>
                        {suite.description && <div className="cell-sub">{suite.description}</div>}
                        {suite.systemId && (
                          <div className="cell-sub">{data.systems.find((s) => s.id === suite.systemId)?.name || suite.systemId}</div>
                        )}
                      </td>
                      <td>
                        <span className="tag">{suitePurposeLabel(suite.purpose)}</span>
                      </td>
                      <td>
                        用例 {caseCount}
                        {scenarioCount > 0 && ` · 场景 ${scenarioCount}`}
                        {selectionActive(suite.selection) && (() => {
                          const hits = resolveSelection(data.cases, suite.selection, suite.systemId).length;
                          return (
                            <div className="cell-sub">
                              <span className="tag">动态筛选</span> 当前命中 {hits} 条
                              <div>{selectionRuleText(suite.selection)}</div>
                            </div>
                          );
                        })()}
                      </td>
                      <td>
                        {suite.environmentId ? (
                          env || <span className="muted">{suite.environmentId}（已删除）</span>
                        ) : (
                          <span className="muted">未绑定</span>
                        )}
                      </td>
                      <td>
                        并行 {suite.parallel} · 重试 {suite.retries}
                        <div className="cell-sub">{suite.failFast ? '失败即停' : '失败继续执行'}</div>
                      </td>
                      <td>
                        {patrolSummary(suite)}
                        {suite.schedule?.enabled && (
                          <div className="cell-sub">
                            <Clock size={12} /> 每 {suite.schedule.intervalMinutes} 分钟
                          </div>
                        )}
                      </td>
                      <td>
                        {(() => {
                          const bound = subs.filter((sub) => sub.enabled && (sub.suiteId === suite.id || !sub.suiteId));
                          return bound.length ? (
                            <Link to="/settings">{bound.length} 个订阅</Link>
                          ) : (
                            <Link to="/settings" className="muted text-sm">配置推送</Link>
                          );
                        })()}
                      </td>
                      <td>
                        {latest ? (
                          <>
                            <Link to={`/runs/${latest.id}`}>{statusLabel(latest.status)}</Link>
                            <div className="cell-sub">{timeText(latest.createdAt)}</div>
                          </>
                        ) : (
                          <span className="muted">未执行</span>
                        )}
                      </td>
                      <td>
                        <div className="inline">
                          <Button
                            variant="primary small"
                            busy={runningId === suite.id}
                            disabled={!!runningId}
                            onClick={() => void runSuite(suite)}
                          >
                            <Play size={13} /> 立即执行
                          </Button>
                          <Button variant="ghost small" onClick={() => setEditing(suite)}>
                            <Pencil size={13} /> 编辑
                          </Button>
                          <DeleteButton entity="suites" id={suite.id} name={suite.name} />
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </Panel>
      {editing && (
        <SuiteEditor
          suite={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={() => {
            void api<ReportSubscriptionsResponse>('/report-subscriptions').then((r) => setSubs(r.items)).catch(() => {});
          }}
        />
      )}
    </>
  );
}

function SuiteEditor({ suite, onClose, onSaved }: { suite: TestSuite | null; onClose: () => void; onSaved?: () => void }) {
  const data = useData();
  const { save } = useStore();
  const [subs, setSubs] = useState<ReportSubscription[]>([]);
  const [boundSubs, setBoundSubs] = useState<string[]>([]);
  useEffect(() => {
    const controller = new AbortController();
    api<ReportSubscriptionsResponse>('/report-subscriptions', { signal: controller.signal })
      .then((r) => {
        if (controller.signal.aborted) return;
        setSubs(r.items);
        if (suite) setBoundSubs(r.items.filter((item) => item.suiteId === suite.id).map((item) => item.id));
      })
      .catch(() => {});
    return () => controller.abort();
  }, [suite?.id]);
  const [name, setName] = useState(suite?.name || '');
  const [purpose, setPurpose] = useState(suite?.purpose || 'smoke');
  const [systemId, setSystemId] = useState(suite?.systemId || '');
  const [environmentId, setEnvironmentId] = useState(suite?.environmentId || '');
  const [description, setDescription] = useState(suite?.description || '');
  const [caseIds, setCaseIds] = useState<string[]>(suite?.caseIds || []);
  const [scenarioIds, setScenarioIds] = useState<string[]>(suite?.scenarioIds || []);
  const [parallel, setParallel] = useState(String(suite?.parallel ?? 2));
  const [retries, setRetries] = useState(String(suite?.retries ?? 0));
  const [failFast, setFailFast] = useState(!!suite?.failFast);
  const [scheduleEnabled, setScheduleEnabled] = useState(!!suite?.schedule?.enabled);
  const [intervalMinutes, setIntervalMinutes] = useState(String(suite?.schedule?.intervalMinutes ?? 60));
  const [selectionEnabled, setSelectionEnabled] = useState(!!suite?.selection?.enabled);
  const [selectionTags, setSelectionTags] = useState<string[]>(suite?.selection?.tags || []);
  const [selectionOwner, setSelectionOwner] = useState(suite?.selection?.owner || '');
  const [selectionPriorities, setSelectionPriorities] = useState<string[]>(suite?.selection?.priorities || []);
  const [selectionModuleIds, setSelectionModuleIds] = useState<string[]>(suite?.selection?.moduleIds || []);
  const [caseQuery, setCaseQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const systems = data.systems.filter((s) => !s.archived || s.id === systemId);
  const environments = data.environments.filter((env) => !systemId || !env.systemId || env.systemId === systemId);
  const scopedCases = useMemo(() => {
    const keyword = caseQuery.trim().toLowerCase();
    const bySystem = systemId ? data.cases.filter((c) => c.systemId === systemId) : data.cases;
    const matched = keyword
      ? bySystem.filter((c) => `${c.title} ${c.tags.join(' ')}`.toLowerCase().includes(keyword))
      : bySystem;
    return matched.slice(0, 80);
  }, [data.cases, systemId, caseQuery]);
  const scopedScenarios = systemId ? data.scenarios.filter((s) => !s.systemId || s.systemId === systemId) : data.scenarios;
  const systemCaseTotal = systemId ? data.cases.filter((c) => c.systemId === systemId).length : data.cases.length;
  const selectedCases = new Set(caseIds);
  const selectedScenarios = new Set(scenarioIds);
  const selectionDraft: SuiteSelection = {
    enabled: selectionEnabled,
    tags: selectionTags,
    owner: selectionOwner.trim(),
    priorities: selectionPriorities as Priority[],
    moduleIds: selectionModuleIds,
  };
  const selectionHasCriteria = selectionActive(selectionDraft);
  const selectionHits = useMemo(
    () => resolveSelection(data.cases, selectionDraft, systemId || null),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [data.cases, systemId, selectionEnabled, selectionTags, selectionOwner, selectionPriorities, selectionModuleIds],
  );
  const tagOptions = useMemo(() => {
    const pool = systemId ? data.cases.filter((c) => c.systemId === systemId) : data.cases;
    return options(Array.from(new Set(pool.flatMap((c) => c.tags))).sort());
  }, [data.cases, systemId]);
  const ownerOptions = useMemo(() => {
    const pool = systemId ? data.cases.filter((c) => c.systemId === systemId) : data.cases;
    return options(Array.from(new Set(pool.map((c) => (c.owner || '').trim()).filter(Boolean))).sort());
  }, [data.cases, systemId]);
  const moduleOptions = useMemo(
    () => data.modules.filter((m) => !systemId || m.systemId === systemId).map((m) => ({ id: m.id, name: m.name })),
    [data.modules, systemId],
  );

  function toggle(list: string[], id: string, setter: (next: string[]) => void) {
    setter(list.includes(id) ? list.filter((item) => item !== id) : [...list, id]);
  }
  function clampInt(value: string, min: number, max: number, fallback: number) {
    const parsed = Number.parseInt(value, 10);
    if (Number.isNaN(parsed)) return fallback;
    return Math.max(min, Math.min(max, parsed));
  }
  async function submit() {
    if (busy) return;
    if (!name.trim()) {
      setError('请填写套件名称。');
      return;
    }
    if (selectionEnabled && !selectionHasCriteria) {
      setError('动态筛选已开启但未设置任何条件：请至少选择标签、责任人、优先级或能力模块之一。');
      return;
    }
    if (caseIds.length === 0 && scenarioIds.length === 0 && !selectionHasCriteria) {
      setError('套件至少需要选择一条用例、一个回归场景，或开启带条件的动态筛选。');
      return;
    }
    if (caseIds.length === 0 && scenarioIds.length === 0 && selectionHits.length === 0) {
      setError('动态筛选当前没有命中任何用例：请调整标签、责任人、优先级或能力模块条件。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const saved = await save('suites', {
        name: name.trim(),
        purpose,
        systemId,
        environmentId,
        description: description.trim(),
        caseIds,
        scenarioIds,
        parallel: clampInt(parallel, 1, 8, 2),
        retries: clampInt(retries, 0, 2, 0),
        failFast,
        schedule: { enabled: scheduleEnabled, intervalMinutes: clampInt(intervalMinutes, 5, 1440, 60) },
        selection: selectionDraft,
      }, suite?.id);
      const suiteId = (saved as { id?: string } | undefined)?.id || suite?.id;
      if (suiteId) {
        for (const sub of subs) {
          const shouldBind = boundSubs.includes(sub.id);
          if (shouldBind === (sub.suiteId === suiteId)) continue;
          await api(`/report-subscriptions/${sub.id}`, {
            method: 'PUT',
            body: { name: sub.name, kind: sub.kind, target: sub.target,
                    suiteId: shouldBind ? suiteId : undefined, onResult: sub.onResult, enabled: sub.enabled },
          });
        }
      }
      onSaved?.();
      onClose();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={suite ? `编辑套件 · ${suite.name}` : '新建套件'} onClose={onClose} busy={busy}>
      <div className="stack">
        {error && <Alert>{error}</Alert>}
        <TextField label="套件名称" value={name} onChange={setName} required placeholder="例如：下单链路冒烟" />
        <SelectField
          label="用途"
          value={purpose}
          onChange={(value) => setPurpose(value as TestSuite['purpose'])}
          options={PURPOSE_OPTIONS}
          hint={suitePurposeHint(purpose)}
        />
        <div className="grid">
          <SelectField
            label="归属系统"
            value={systemId}
            onChange={(value) => {
              setSystemId(value);
              setCaseIds([]);
              setScenarioIds([]);
              setSelectionModuleIds([]);
            }}
            options={systems.map((s) => ({ id: s.id, name: s.name }))}
            placeholder="不限系统"
          />
          <SelectField
            label="执行环境"
            value={environmentId}
            onChange={setEnvironmentId}
            options={environments.map((env) => ({ id: env.id, name: env.systemId ? env.name : `${env.name}（共享）` }))}
            placeholder="不绑定（执行时再指定）"
            hint="绑定后一键执行会直接使用该环境"
          />
        </div>
        <TextArea label="说明" value={description} onChange={setDescription} rows={2} />
        <Field label="动态筛选集" hint="按条件圈定用例：每次执行（含定时巡检）实时解析，新增符合条件的用例自动纳入；与固定勾选的用例取并集。各条件之间取交集，标签任一命中即可。">
          <label className="check">
            <input type="checkbox" checked={selectionEnabled} onChange={(e) => setSelectionEnabled(e.target.checked)} />
            开启动态筛选
          </label>
          {selectionEnabled && (
            <div className="stack">
              <MultiSelect label="标签（任一命中）" options={tagOptions} value={selectionTags} onChange={setSelectionTags} empty="当前范围内没有带标签的用例" />
              <div className="grid">
                <SelectField label="责任人" value={selectionOwner} onChange={setSelectionOwner} options={ownerOptions} placeholder="不限责任人" hint="精确匹配用例责任人" />
                <MultiSelect label="优先级" options={options(['P0', 'P1', 'P2'])} value={selectionPriorities} onChange={setSelectionPriorities} />
              </div>
              <MultiSelect label="能力模块" options={moduleOptions} value={selectionModuleIds} onChange={setSelectionModuleIds} empty="当前范围内没有能力模块" />
              <p className="text-sm muted" role="status">
                {selectionHasCriteria
                  ? `当前命中 ${selectionHits.length} 条用例${selectionHits.length ? `：${selectionHits.slice(0, 5).map((c) => data.cases.find((item) => item.id === c.id)?.title || c.id).join('、')}${selectionHits.length > 5 ? ' 等' : ''}` : '，请调整条件'}`
                  : '尚未设置条件：至少选择标签、责任人、优先级或能力模块之一。'}
              </p>
            </div>
          )}
        </Field>
        <Field label={`用例（已选 ${caseIds.length} 条）`} hint={`共 ${systemCaseTotal} 条${systemCaseTotal > 80 ? '，输入关键词缩小范围（最多显示 80 条）' : ''}`}>
          <input
            type="search"
            value={caseQuery}
            onChange={(e) => setCaseQuery(e.target.value)}
            placeholder="按用例标题或标签筛选"
            aria-label="筛选候选用例"
          />
          <div className="check-list" role="group" aria-label="候选用例">
            {scopedCases.length === 0 && <p className="text-sm muted">没有匹配的用例。</p>}
            {scopedCases.map((c) => (
              <label className="check" key={c.id}>
                <input type="checkbox" checked={selectedCases.has(c.id)} onChange={() => toggle(caseIds, c.id, setCaseIds)} />
                <span>{c.title}</span>
                <span className="tag">{c.priority}</span>
                <span className="muted text-sm">{c.owner ? `责任人 ${c.owner}` : '未指定责任人'}</span>
              </label>
            ))}
          </div>
          {caseIds.length > 0 && (
            <div className="inline">
              <Button variant="ghost small" onClick={() => setCaseIds([])}>清空已选用例</Button>
            </div>
          )}
        </Field>
        {scopedScenarios.length > 0 && (
          <Field label={`回归场景（已选 ${scenarioIds.length} 个）`} hint="场景按步骤顺序执行，适合多接口串联">
            <div className="check-list" role="group" aria-label="候选场景">
              {scopedScenarios.map((s) => (
                <label className="check" key={s.id}>
                  <input type="checkbox" checked={selectedScenarios.has(s.id)} onChange={() => toggle(scenarioIds, s.id, setScenarioIds)} />
                  <span>{s.name}</span>
                  <span className="muted text-sm">{s.steps.length} 步</span>
                </label>
              ))}
            </div>
          </Field>
        )}
        <div className="grid three">
          <TextField label="并行度" type="number" value={parallel} onChange={setParallel} hint="1–8" />
          <TextField label="失败重试" type="number" value={retries} onChange={setRetries} hint="0–2 次" />
          <Field label="失败策略">
            <label className="check">
              <input type="checkbox" checked={failFast} onChange={(e) => setFailFast(e.target.checked)} />
              失败即停
            </label>
          </Field>
        </div>
        <Field label="定时巡检" hint="开启后服务端按间隔自动发起执行；首次保存后立即触发一次">
          <label className="check">
            <input type="checkbox" checked={scheduleEnabled} onChange={(e) => setScheduleEnabled(e.target.checked)} />
            开启定时巡检
          </label>
          {scheduleEnabled && (
            <TextField
              label="巡检间隔（分钟）"
              type="number"
              value={intervalMinutes}
              onChange={setIntervalMinutes}
              hint="5–1440 分钟"
            />
          )}
        </Field>
        {subs.length > 0 && (
          <Field label="报告推送订阅" hint="勾选绑定到本套件；保存套件时同步绑定关系，也可到「工作区设置」新建订阅">
            <div className="check-list" role="group" aria-label="套件报告推送订阅">
              {subs.map((sub) => (
                <label className="check" key={sub.id}>
                  <input
                    type="checkbox"
                    checked={boundSubs.includes(sub.id)}
                    onChange={() => setBoundSubs((prev) => prev.includes(sub.id) ? prev.filter((id) => id !== sub.id) : [...prev, sub.id])}
                  />
                  <span>{sub.name}</span>
                  <span className="tag">{sub.kind === 'email' ? '邮件' : 'Webhook'}</span>
                  <span className="muted text-sm">{sub.target}</span>
                </label>
              ))}
            </div>
          </Field>
        )}
        {suite && (
          <p className="text-sm muted">
            当前巡检状态：{patrolSummary(suite)}
            {suite.patrol?.lastRunId ? '（保存套件不会清空已记录的巡检痕迹）' : ''}
          </p>
        )}
      </div>
      <div className="modal-footer">
        <Button disabled={busy} onClick={onClose}>取消</Button>
        <Button variant="primary" busy={busy} onClick={() => void submit()}>
          {suite ? '保存套件' : '创建套件'}
        </Button>
      </div>
    </Modal>
  );
}
