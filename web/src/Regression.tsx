import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { ArrowLeft, ArrowRight, Play, Plus, ScanLine } from 'lucide-react';
import { AnalysisPanel, ChangeEditor } from './Changes';
import { api } from './api';
import { EnvironmentEditor } from './Environments';
import {
  filterCases,
  toggleId,
  validateRun,
  validateScope,
  canExecuteCase,
  recommendedSelection,
  automationLabel,
  runSystemIds,
  environmentsForRun,
  parseScopeParams,
  makeBatchNo,
  isValidBatchNo,
} from './domain';
import { patchRunPrefs, readRunPrefs, rememberEnvironment } from './prefs';
import { PreflightNotice, usePreflight } from './preflight';
import { useAction, useData, useStore } from './store';
import { Alert, Badge, Button, Empty, Field, PageHeader, Panel, SelectField, TextField, options } from './ui';
import type { Analysis, Bootstrap, Run, RunInput } from './types';
const DRAFT_KEY = 'radar-regression-draft';
interface WizardDraft {
  caseIds: string[];
  scenarioIds: string[];
  envId: string;
  changeId: string;
  batchNo: string;
  parallel: number;
  retries: number;
  failFast: boolean;
  step: number;
}
const existingIds = (value: unknown, assets: { id: string }[]) =>
  Array.isArray(value)
    ? [...new Set(value.filter((id): id is string => typeof id === 'string' && assets.some((asset) => asset.id === id)))]
    : [];
function wizardStart(params: URLSearchParams, data: Bootstrap) {
  const prefs = readRunPrefs();
  const entry = parseScopeParams(params, data.cases, data.scenarios);
  const hasEntry = ['case', 'cases', 'scenario', 'change'].some((key) => params.has(key));
  let raw: Partial<WizardDraft> | null = null;
  let notice = '';
  if (!hasEntry) {
    try {
      const parsed: unknown = JSON.parse(sessionStorage.getItem(DRAFT_KEY) || 'null');
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) raw = parsed;
    } catch {
      notice = '无法恢复向导草稿，请重新选择范围。当前页面仍可正常使用。';
    }
  }
  const caseIds = hasEntry ? entry.caseIds : existingIds(raw?.caseIds, data.cases);
  const scenarioIds = hasEntry ? entry.scenarioIds : existingIds(raw?.scenarioIds, data.scenarios);
  const requestedChange = hasEntry ? params.get('change') || '' : raw?.changeId || '';
  const changeId = data.changes.some((c) => c.id === requestedChange) ? requestedChange : '';
  const envId = raw ? raw.envId || '' : prefs.environmentId;
  const scopeSystems = runSystemIds(data.cases, data.scenarios, caseIds, scenarioIds);
  const environmentId = environmentsForRun(data.environments, scopeSystems).some((e) => e.id === envId) ? envId : '';
  const bounded = (value: unknown, min: number, max: number, fallback: number) =>
    typeof value === 'number' && Number.isFinite(value) ? Math.max(min, Math.min(max, Math.round(value))) : fallback;
  const hasScope = !!(caseIds.length || scenarioIds.length);
  const removed =
    raw &&
    ((Array.isArray(raw.caseIds) && raw.caseIds.length !== caseIds.length) ||
      (Array.isArray(raw.scenarioIds) && raw.scenarioIds.length !== scenarioIds.length) ||
      (raw.envId && raw.envId !== environmentId) ||
      (raw.changeId && raw.changeId !== changeId));
  if (raw)
    notice = removed
      ? '已恢复草稿；已删除或不再匹配的资产、环境与变更引用已移除，请核对范围。'
      : '已恢复非敏感向导草稿，请核对范围与环境。关联变更的分析将重新核验。';
  // Linked changes must revalidate analysis; an empty scope cannot resume at execution.
  const restoredStep = raw ? bounded(raw.step, 0, 2, 0) : 0;
  const step = hasEntry ? (hasScope ? 1 : 0) : requestedChange ? 0 : hasScope ? restoredStep : Math.min(1, restoredStep);
  return {
    caseIds,
    scenarioIds,
    environmentId,
    changeId,
    batchNo: typeof raw?.batchNo === 'string' && raw.batchNo ? raw.batchNo : makeBatchNo(),
    step,
    notice,
    preserveScope: !!raw || (hasEntry && hasScope),
    parallel: bounded(raw?.parallel, 1, 8, prefs.parallel),
    retries: bounded(raw?.retries, 0, 2, prefs.retries),
    failFast: typeof raw?.failFast === 'boolean' ? raw.failFast : prefs.failFast,
  };
}
export function RegressionPage() {
  const data = useData();
  const { mutate, notify, error: refreshError } = useStore();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const action = useAction();
  const [initial] = useState(() => wizardStart(params, data));
  const [savedPrefs] = useState(() => readRunPrefs());
  const [draftNotice, setDraftNotice] = useState(initial.notice);
  const [createEnv, setCreateEnv] = useState(false);
  const [selectedOnly, setSelectedOnly] = useState(false);
  const preserveScope = useRef(initial.preserveScope);
  const draftCompleted = useRef(false);
  // Consume entry preselection once so a reload restores edits rather than replaying the entry.
  useEffect(() => {
    const next = new URLSearchParams(params);
    ['case', 'cases', 'scenario', 'change'].forEach((key) => next.delete(key));
    if (next.toString() !== params.toString()) setParams(next, { replace: true });
  }, []);
  const [step, setStep] = useState(initial.step);
  const [changeId, setChangeId] = useState(initial.changeId);
  const [batchNo, setBatchNo] = useState(initial.batchNo);
  const [analyzed, setAnalyzed] = useState<{ sourceId: string; generation: number; inputsKey: string; result: Analysis } | null>(null);
  const [createChange, setCreateChange] = useState(false);
  const [staleCache, setStaleCache] = useState(false);
  const analysisGeneration = useRef(0);
  const sourceId = useRef(changeId);
  const mounted = useRef(false);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      ++analysisGeneration.current;
    };
  }, []);
  const [caseIds, setCaseIds] = useState<string[]>(initial.caseIds);
  const [scenarioIds, setScenarioIds] = useState<string[]>(initial.scenarioIds);
  const [query, setQuery] = useState('');
  const [systemId, setSystemId] = useState(() =>
    data.systems.some((system) => system.id === savedPrefs.systemId && !system.archived) ? savedPrefs.systemId : '',
  );
  const [priority, setPriority] = useState('');
  const [environmentId, setEnvironmentId] = useState(initial.environmentId);
  const [name, setName] = useState(initial.step === 2 ? '回归验证' : '');
  const [parallel, setParallel] = useState(initial.parallel);
  const [retries, setRetries] = useState(initial.retries);
  const [failFast, setFailFast] = useState(initial.failFast);
  const change = data.changes.find((c) => c.id === changeId);
  const environment = data.environments.find((e) => e.id === environmentId);
  const preflight = usePreflight(environment, step === 2);
  const scopeSystems = runSystemIds(data.cases, data.scenarios, caseIds, scenarioIds);
  const envOptions = environmentsForRun(data.environments, scopeSystems);
  useEffect(() => {
    if (environmentId && !envOptions.some((e) => e.id === environmentId)) setEnvironmentId('');
  }, [environmentId, envOptions]);
  // 三平台来回切换时，按系统恢复各自最近使用的环境，避免反复重记 ID。
  // 首次进入若已显式指定环境（来自快速回归/向导），保留显式选择，不被历史记忆覆盖。
  const restoredOnce = useRef(false);
  useEffect(() => {
    patchRunPrefs({ systemId });
    if (!systemId) return;
    if (!restoredOnce.current) {
      restoredOnce.current = true;
      if (initial.environmentId) return;
    }
    const remembered = readRunPrefs().environmentBySystem[systemId];
    if (remembered && remembered !== environmentId && data.environments.some((env) => env.id === remembered)) {
      setEnvironmentId(remembered);
    }
  }, [systemId]);
  useEffect(() => {
    const env = data.environments.find((item) => item.id === environmentId);
    if (env?.systemId) rememberEnvironment(env.systemId, environmentId);
  }, [environmentId, data.environments]);
  useEffect(() => {
    const nextCases = existingIds(caseIds, data.cases);
    const nextScenarios = existingIds(scenarioIds, data.scenarios);
    if (nextCases.length !== caseIds.length || nextScenarios.length !== scenarioIds.length) {
      setCaseIds(nextCases);
      setScenarioIds(nextScenarios);
      setStep(1);
      setDraftNotice('已删除的资产引用已移除，请核对回归范围。');
    }
    if (changeId && !change) {
      ++analysisGeneration.current;
      sourceId.current = '';
      setChangeId('');
      setAnalyzed(null);
      setStep(0);
      setDraftNotice('关联变更已删除，请重新确认是否关联变更。');
    }
  }, [data.cases, data.scenarios, changeId, change, caseIds, scenarioIds]);
  useEffect(() => {
    if (draftCompleted.current) return;
    // Explicit whitelist: never persist titles, model output, requests, environment variables or secrets.
    const draft: WizardDraft = {
      caseIds: existingIds(caseIds, data.cases),
      scenarioIds: existingIds(scenarioIds, data.scenarios),
      envId: envOptions.some((e) => e.id === environmentId) ? environmentId : '',
      changeId: change ? changeId : '',
      batchNo,
      parallel,
      retries,
      failFast,
      step,
    };
    try {
      sessionStorage.setItem(DRAFT_KEY, JSON.stringify(draft));
    } catch {
      setDraftNotice('浏览器无法保存向导草稿；离开或刷新前请完成当前操作。');
    }
  }, [
    caseIds,
    scenarioIds,
    environmentId,
    changeId,
    batchNo,
    parallel,
    retries,
    failFast,
    step,
    data.cases,
    data.scenarios,
    data.environments,
    change,
  ]);
  // Bootstrap validation is derived output, not a change input that invalidates analysis.
  const changeInputs = change
    ? {
        id: change.id,
        title: change.title,
        description: change.description,
        diff: change.diff,
        modules: change.modules,
        prUrl: change.prUrl,
      }
    : null;
  const inputsKey = JSON.stringify([changeInputs, data.modules, data.cases, data.scenarios, data.systems, data.settings]);
  const previousInputs = useRef({ key: inputsKey, changeId });
  useEffect(() => {
    if (previousInputs.current.key === inputsKey) return;
    const sameChange = previousInputs.current.changeId === changeId;
    previousInputs.current = { key: inputsKey, changeId };
    if (changeId) {
      ++analysisGeneration.current;
      setAnalyzed(null);
      setStaleCache(false);
      setCaseIds([]);
      setScenarioIds([]);
      action.setError(sameChange ? '变更或关联资产已更新，请重新分析后选择回归范围。' : '');
    }
  }, [inputsKey, changeId]);
  useEffect(() => {
    if (!changeId) return;
    const ticket = analysisGeneration.current;
    const source = changeId;
    const key = inputsKey;
    let alive = true;
    void (async () => {
      try {
        const cached = await api<Analysis | null>(`/changes/${encodeURIComponent(source)}/analysis`);
        if (!alive || ticket !== analysisGeneration.current || source !== sourceId.current) return;
        if (!cached) {
          setStaleCache(false);
          return;
        }
        if (cached.stale) {
          setStaleCache(true);
          return;
        }
        setStaleCache(false);
        const selection = recommendedSelection(
          cached.recommendations.map((r) => r.caseId).filter((id) => data.cases.some((c) => c.id === id)),
          cached.scenarioIds.filter((id) => data.scenarios.some((s) => s.id === id)),
          data.scenarios,
        );
        setAnalyzed({ sourceId: source, generation: ticket, inputsKey: key, result: cached });
        if (!preserveScope.current) {
          setCaseIds(selection.caseIds);
          setScenarioIds(selection.scenarioIds);
        }
      } catch {
        return;
      }
    })();
    return () => {
      alive = false;
    };
  }, [changeId]);
  const analysis =
    !refreshError &&
    change &&
    analyzed?.sourceId === changeId &&
    analyzed.generation === analysisGeneration.current &&
    analyzed.inputsKey === inputsKey
      ? analyzed.result
      : null;
  const cases = filterCases(data.cases, { query, systemId, priority, type: '' }).filter((c) => !selectedOnly || caseIds.includes(c.id));
  const scenarios = data.scenarios.filter(
    (s) =>
      (!selectedOnly || scenarioIds.includes(s.id)) &&
      (!systemId || s.systemId === systemId) &&
      (!priority || s.priority === priority) &&
      (!query || s.name.toLowerCase().includes(query.toLowerCase())),
  );
  const selectedCases = data.cases.filter((c) => caseIds.includes(c.id));
  const selectedScenarios = data.scenarios.filter((s) => scenarioIds.includes(s.id));
  const allSelectedIds = new Set([...caseIds, ...selectedScenarios.flatMap((s) => s.steps.map((x) => x.caseId))]);
  const distinctCount = allSelectedIds.size;
  const unsupportedCount = data.cases.filter((c) => allSelectedIds.has(c.id) && !canExecuteCase(c)).length;
  function changeSelection(id: string) {
    ++analysisGeneration.current;
    sourceId.current = id;
    preserveScope.current = false;
    setChangeId(id);
    setAnalyzed(null);
    setStaleCache(false);
    setCaseIds([]);
    setScenarioIds([]);
    action.setError('');
  }
  async function analyze() {
    if (!change) throw new Error('请选择有效变更。');
    const requestSource = changeId;
    const ticket = ++analysisGeneration.current;
    const isCurrent = () => mounted.current && ticket === analysisGeneration.current && requestSource === sourceId.current;
    setAnalyzed(null);
    setStaleCache(false);
    try {
      // mutate also awaits bootstrap: provenance must still match after both requests finish.
      const result = await mutate<Analysis>('/analyze', { changeId: requestSource });
      if (!isCurrent()) return;
      const selection = recommendedSelection(
        result.recommendations.map((r) => r.caseId).filter((id) => data.cases.some((c) => c.id === id)),
        result.scenarioIds.filter((id) => data.scenarios.some((s) => s.id === id)),
        data.scenarios,
      );
      setAnalyzed({ sourceId: requestSource, generation: ticket, inputsKey, result });
      setCaseIds(selection.caseIds);
      setScenarioIds(selection.scenarioIds);
    } catch (error) {
      if (isCurrent()) throw error;
    }
  }
  function next() {
    action.setError('');
    if (changeId && !analysis) {
      action.setError('请先分析所选变更，或选择不关联变更。');
      return;
    }
    if (step === 1) {
      const errors = validateScope(caseIds, scenarioIds);
      if (errors.length) {
        action.setError(errors.join(' '));
        return;
      }
    }
    if (step === 1 && !name) setName(change ? `${change.title} · 回归验证` : '回归验证');
    setStep((s) => Math.min(2, s + 1));
    window.scrollTo({ top: 0 });
  }
  const submit = () =>
    action.act(async () => {
      if (changeId && !analysis) throw new Error('请先分析所选变更，或选择不关联变更。');
      const batch = batchNo.trim();
      if (!isValidBatchNo(batch)) throw new Error('批次号不能为空，长度不超过 100，且不能包含控制字符。');
      const input: RunInput = { name, ...(changeId ? { changeId } : {}), batchNo: batch,
                                environmentId, caseIds, scenarioIds, parallel, retries, failFast };
      const errors = validateRun(input);
      if (errors.length) throw new Error(errors.join(' '));
      if (!envOptions.some((e) => e.id === environmentId)) throw new Error('所选环境已不存在或不匹配范围，请重新选择。');
      if (preflight.blocked)
        throw new Error('环境连通性预检未通过：请先修复环境或点「重新预检」，确不可达时勾选「仍要创建执行」知晓风险。');
      if (
        existingIds(caseIds, data.cases).length !== caseIds.length ||
        existingIds(scenarioIds, data.scenarios).length !== scenarioIds.length
      )
        throw new Error('部分资产已删除，请返回核对回归范围。');
      const run = await mutate<Run>('/runs', input);
      // A completed save must not clear a new wizard's draft or pull the user back here.
      if (!mounted.current) return;
      draftCompleted.current = true;
      try {
        sessionStorage.removeItem(DRAFT_KEY);
      } catch {}
      patchRunPrefs({ environmentId, parallel, retries, failFast });
      notify('回归任务已创建，开始执行');
      navigate(`/runs/${run.id}`);
    });
  return (
    <>
      <PageHeader
        eyebrow="新建回归"
        title="发起回归测试"
        description="三步创建一次真实回归：分析变更 → 选择要跑的用例和场景 → 选择环境开始执行。"
      />
      <div className="stepper" aria-label="回归创建步骤">
        {['变更分析', '选择回归范围', '环境与执行配置'].map((label, i) =>
          i < step ? (
            <button
              type="button"
              className="stepper-item clickable"
              key={label}
              onClick={() => {
                setStep(i);
                action.setError('');
              }}
            >
              <span className="step-number">{i + 1}</span>
              {label}
            </button>
          ) : (
            <div className={`stepper-item ${step === i ? 'active' : ''}`} key={label} aria-current={step === i ? 'step' : undefined}>
              <span className="step-number">{i + 1}</span>
              {label}
            </div>
          ),
        )}
      </div>
      <div className="stack">
        <Alert>{action.error}</Alert>
        {draftNotice && <Alert type="info">{draftNotice}</Alert>}
        <p className="text-sm muted">本标签页自动保留范围、环境选择与执行偏好；不保存任务名称、分析内容或密钥。恢复时会核对已删除引用。</p>
        {step === 0 && (
          <div className="wizard-columns">
            <div className="stack">
              <Panel
                title="01 / 本次变更"
                extra={
                  <Button variant="small" onClick={() => setCreateChange(true)}>
                    <Plus size={13} />
                    登记新变更
                  </Button>
                }
              >
                <div className="stack">
                  <SelectField
                    label="关联变更"
                    value={changeId}
                    onChange={changeSelection}
                    options={data.changes.map((c) => ({ id: c.id, name: c.title }))}
                    placeholder="不关联变更 · 手动选择范围"
                  />
                  {change ? (
                    <>
                      <p className="muted text-sm">{change.description || '未填写变更说明'}</p>
                      <div className="inline">
                        {change.modules.map((id) => (
                          <Badge key={id}>{data.modules.find((m) => m.id === id)?.name || id}</Badge>
                        ))}
                        <Link to={`/changes/${change.id}`} className="text-sm">
                          查看 Diff →
                        </Link>
                      </div>
                      <div>
                        <Button variant="ai" busy={action.busy} onClick={() => void action.act(analyze)}>
                          <ScanLine size={14} />
                          {analysis ? '重新分析' : data.settings.ai.enabled ? '分析变更影响' : '运行规则分析'}
                        </Button>
                      </div>
                      <p className="muted text-sm">
                        {data.settings.ai.enabled
                          ? '请求已配置的模型服务；实际分析来源会在返回结果中标明。'
                          : '未启用模型。使用代码路径、依赖与用例映射进行规则分析，不调用或模拟 AI。'}
                      </p>
                      {staleCache && !analysis && (
                        <Alert type="info">
                          该变更已有历史分析，但变更或关联资产已更新导致过期，不会自动选入范围。点击上方分析按钮获取最新推荐。
                        </Alert>
                      )}
                    </>
                  ) : (
                    <Alert type="info">
                      未关联变更。
                      {caseIds.length || scenarioIds.length
                        ? `已从入口锁定 ${caseIds.length} 个用例、${scenarioIds.length} 个场景；下一步可调整，或直接进入执行配置。`
                        : '下一步可直接从用例库与场景库选择执行范围。'}
                    </Alert>
                  )}
                </div>
              </Panel>
              {analysis && <AnalysisPanel analysis={analysis} />}
            </div>
            <div className="rail">
              <Panel title="当前准备情况" className="grow">
                <div className="stack">
                  <dl className="rail-facts">
                    <dt>关联变更</dt>
                    <dd>{change ? change.title : '不关联 · 手动选择范围'}</dd>
                    <dt>分析状态</dt>
                    <dd>
                      {change ? (
                        analysis ? (
                          <Badge value={analysis.provider} />
                        ) : staleCache ? (
                          <Badge value="blocked">已过期 · 需重新分析</Badge>
                        ) : (
                          <Badge>未分析</Badge>
                        )
                      ) : (
                        '无需分析'
                      )}
                    </dd>
                    <dt>已选范围</dt>
                    <dd>
                      {caseIds.length} 个用例 · {scenarioIds.length} 个场景
                    </dd>
                    <dt>匹配环境</dt>
                    <dd>{envOptions.length} 个可用</dd>
                  </dl>
                  <p className="muted text-sm">
                    {!change
                      ? '下一步直接从用例库与场景库勾选范围；也可以先登记变更，获得推荐范围。'
                      : !analysis
                        ? '先点击左侧「分析」按钮获取推荐范围，再进入下一步。'
                        : '推荐范围已自动选入，下一步可调整勾选，然后选择环境执行。'}
                    {!envOptions.length && ' 当前还没有匹配环境，第三步可以就地创建，不会清空已选范围。'}
                  </p>
                </div>
              </Panel>
              <Panel title="流程说明">
                <details className="details wizard-help">
                  <summary>三步如何工作</summary>
                  <div className="details-content stack">
                    <ol className="text-sm">
                      <li>
                        <strong>变更分析</strong> — 规则或模型分析 Diff 与依赖，推荐回归范围。
                      </li>
                      <li>
                        <strong>选择范围</strong> — 用例与场景去重组合，超大批量自动拦截。
                      </li>
                      <li>
                        <strong>环境执行</strong> — 真实执行器访问目标环境，支持并发与失败重试。
                      </li>
                    </ol>
                    <p className="muted text-sm">手动 / UNIT 用例不会伪装为通过；执行结束后可下载 HTML / JSON / MD 报告。</p>
                  </div>
                </details>
              </Panel>
            </div>
          </div>
        )}
        {step === 1 && (
          <>
            <div className="toolbar">
              <TextField label="搜索回归资产" value={query} onChange={setQuery} placeholder="用例标题、标签或场景名称" />
              <SelectField label="所属系统" value={systemId} onChange={setSystemId} options={data.systems.filter((s) => !s.archived)} placeholder="全部系统" />
              <SelectField
                label="优先级"
                value={priority}
                onChange={setPriority}
                options={options(['P0', 'P1', 'P2'])}
                placeholder="全部优先级"
              />
              <button
                type="button"
                className={`chip ${selectedOnly ? 'active' : ''}`}
                aria-pressed={selectedOnly}
                onClick={() => setSelectedOnly((value) => !value)}
              >
                仅看已选
              </button>
            </div>
            <div className="inline">
              <Badge>{caseIds.length} 个独立用例</Badge>
              <Badge>{scenarioIds.length} 个场景</Badge>
              <span className="text-sm muted">
                涉及 {distinctCount} 个不同用例；场景将保留自身步骤顺序。每批最多 1000 个独立用例、200 个场景。
              </span>
            </div>
            <div className="grid">
              <Panel
                title={`测试用例 · ${cases.length}`}
                extra={
                  <Button
                    variant="ghost small"
                    onClick={() => {
                      preserveScope.current = true;
                      const all = cases.every((c) => caseIds.includes(c.id));
                      setCaseIds((ids) =>
                        all ? ids.filter((id) => !cases.some((c) => c.id === id)) : [...new Set([...ids, ...cases.map((c) => c.id)])],
                      );
                    }}
                    disabled={!cases.length}
                  >
                    全选 / 清除此筛选
                  </Button>
                }
              >
                <div className="stack">
                  {cases.map((c) => {
                    const rec = analysis?.recommendations.find((r) => r.caseId === c.id);
                    return (
                      <label key={c.id} className="check-card">
                        <input
                          type="checkbox"
                          checked={caseIds.includes(c.id)}
                          onChange={() => {
                            preserveScope.current = true;
                            setCaseIds((ids) => toggleId(ids, c.id));
                          }}
                        />
                        <div className="check-card-main">
                          <div className="inline">
                            <span className="check-card-title">{c.title}</span>
                            <Badge value={c.priority} />
                            <Badge>{automationLabel(c.automation)}</Badge>
                          </div>
                          {rec && (
                            <p>
                              推荐依据：{rec.reason} · 评分 {rec.score}
                            </p>
                          )}
                        </div>
                      </label>
                    );
                  })}
                  {!cases.length && (
                    <Empty title="没有可选用例" description="请调整筛选条件，或创建测试用例。" action={<Link to="/cases">管理用例</Link>} />
                  )}
                </div>
              </Panel>
              <Panel title={`回归场景 · ${scenarios.length}`}>
                <div className="stack">
                  {scenarios.map((s) => (
                    <label className="check-card" key={s.id}>
                      <input
                        type="checkbox"
                        checked={scenarioIds.includes(s.id)}
                        onChange={() => {
                          preserveScope.current = true;
                          setScenarioIds((ids) => toggleId(ids, s.id));
                        }}
                      />
                      <div className="check-card-main">
                        <div className="inline">
                          <span className="check-card-title">{s.name}</span>
                          <Badge value={s.priority} />
                        </div>
                        <p>
                          {s.steps.length} 个有序步骤 · {s.description || '无描述'}
                        </p>
                        {analysis?.scenarioIds.includes(s.id) && <p className="text-cyan">变更分析推荐场景</p>}
                      </div>
                    </label>
                  ))}
                  {!scenarios.length && <Empty title="没有可选场景" description="也可以仅执行独立用例。" />}
                </div>
              </Panel>
            </div>
            {unsupportedCount > 0 && (
              <Alert type="warning">
                所选独立用例与场景中有 {unsupportedCount} 个用例不支持自动执行。它们不会自动通过，结果将标记为阻塞、需人工处理。
              </Alert>
            )}
          </>
        )}
        {step === 2 && (
          <div className="detail-columns">
            <Panel title="03 / 执行配置">
              <div className="stack">
                <TextField label="任务名称 *" value={name} onChange={setName} required />
                <TextField
                  label="批次号 *"
                  value={batchNo}
                  onChange={setBatchNo}
                  required
                  placeholder="例如 WB-20261214-103000"
                />
                <p className="field-hint">
                  执行时统一注入请求头 <span className="mono">X-Trade-Batch</span>，用例可用{' '}
                  <span className="mono">{'{{run.batchNo}}'}</span> 引用；用于跨系统串联同一批业务数据。
                </p>
                <SelectField label="执行环境 *" value={environmentId} onChange={setEnvironmentId} options={envOptions} required />
                {!envOptions.length && (
                  <Alert type="warning">
                    {data.environments.length ? '当前范围没有匹配环境，请创建对应系统的环境或共享环境。' : '还没有环境，请先创建执行环境。'}
                    <Button variant="small" onClick={() => setCreateEnv(true)}>
                      创建执行环境
                    </Button>
                    <p className="text-sm">在此创建不会清空已选范围。</p>
                  </Alert>
                )}
                {scopeSystems.length > 0 && (
                  <p className="field-hint">
                    已按回归范围过滤：{scopeSystems.map((id) => data.systems.find((s) => s.id === id)?.name || id).join('、')} 的环境 +
                    共享环境。
                  </p>
                )}
                {environment && <div className="text-sm muted mono wrap">目标：{environment.baseUrl || '使用用例内的绝对 URL'}</div>}
                {environment && <PreflightNotice preflight={preflight} />}
                <details className="details">
                  <summary>
                    高级：并发、重试与失败即停
                    <span className="details-count">
                      并发 {parallel} · 重试 {retries}
                      {failFast ? ' · 失败即停' : ''}
                    </span>
                  </summary>
                  <div className="details-content stack">
                    <div className="form-grid">
                      <Field label="并发数（1–8）">
                        <input
                          type="number"
                          min={1}
                          max={8}
                          step={1}
                          value={parallel}
                          onChange={(e) => setParallel(Number(e.target.value))}
                        />
                      </Field>
                      <Field label="失败重试次数（0–2）">
                        <input
                          type="number"
                          min={0}
                          max={2}
                          step={1}
                          value={retries}
                          onChange={(e) => setRetries(Number(e.target.value))}
                        />
                      </Field>
                    </div>
                    <label className="check">
                      <input type="checkbox" checked={failFast} onChange={(e) => setFailFast(e.target.checked)} />
                      遇到失败时停止后续任务（Fail fast）
                    </label>
                    <p className="muted text-sm">默认沿用上一次执行的偏好；首次使用为并发 1、不重试、不即停。</p>
                  </div>
                </details>
                <Alert type="warning">执行将访问所选环境，可能产生真实业务数据。请确认目标地址、测试数据与清理策略。</Alert>
              </div>
            </Panel>
            <div className="rail">
              <Panel title="执行范围确认" className="grow">
                <div className="stack">
                  <dl className="details-list">
                    <dt>关联变更</dt>
                    <dd>{change?.title || '未关联（手动范围）'}</dd>
                    <dt>批次号</dt>
                    <dd className="mono">{batchNo.trim() || '未填写'}</dd>
                    <dt>独立用例</dt>
                    <dd>{selectedCases.length} 个</dd>
                    <dt>业务场景</dt>
                    <dd>{selectedScenarios.length} 个</dd>
                    <dt>实际分析来源</dt>
                    <dd>{analysis ? <Badge value={analysis.provider} /> : '手动选择'}</dd>
                  </dl>
                  <div className="divider" />
                  {selectedCases.map((c) => (
                    <div className="inline text-sm" key={c.id}>
                      <Badge value={c.priority} />
                      {c.title}
                      <Badge>{c.automation}</Badge>
                    </div>
                  ))}
                  {selectedScenarios.map((s) => (
                    <div className="inline text-sm" key={s.id}>
                      <Badge>场景</Badge>
                      {s.name}
                      <span className="muted">{s.steps.length} 步</span>
                    </div>
                  ))}
                </div>
              </Panel>
            </div>
          </div>
        )}
      </div>
      <div className="wizard-footer">
        <Button
          disabled={step === 0 || action.busy}
          onClick={() => {
            setStep((s) => s - 1);
            action.setError('');
          }}
        >
          <ArrowLeft size={14} />
          上一步
        </Button>
        {step < 2 ? (
          <Button variant="primary" disabled={action.busy} onClick={next}>
            下一步
            <ArrowRight size={14} />
          </Button>
        ) : (
          <Button variant="primary" busy={action.busy} onClick={() => void submit()} disabled={!environmentId || preflight.blocked}>
            <Play size={14} />
            创建并开始执行
          </Button>
        )}
      </div>
      {createChange && <ChangeEditor onClose={() => setCreateChange(false)} onSaved={(c) => changeSelection(c.id)} />}
      {createEnv && (
        <EnvironmentEditor
          onClose={() => setCreateEnv(false)}
          onSaved={(env) => {
            if (!scopeSystems.length || !env.systemId || scopeSystems.includes(env.systemId)) setEnvironmentId(env.id);
            else action.setError('新环境不匹配当前范围，请选择对应系统或共享环境。');
            setCreateEnv(false);
          }}
        />
      )}
    </>
  );
}
