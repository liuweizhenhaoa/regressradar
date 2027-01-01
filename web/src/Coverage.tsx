import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Boxes, Component, Layers, Play, Unplug } from 'lucide-react';
import { api } from './api';
import {
  calibrationProgressText,
  canExecuteCase,
  capabilityGapLabel,
  capabilityGapSummary,
  coverageGapBadgeValue,
  coverageGapLabel,
  coverageGapSummary,
  coverageRollup,
  errorMessage,
  flakyLeaderboard,
  formatDate,
  probeSampleSummary,
  probeVerdictBadge,
  probeVerdictLabel,
  scenarioCoverageRows,
  scenarioStepSummary,
  trendWindowStats,
} from './domain';
import type { CoverageStat } from './domain';
import type { CaseStability, CoverageGaps, FlakyProbe, FlakyProbeReport, FlakyProbeStartResult, MetricsTrends, RequirementCoverage, ScenarioCoverageResponse } from './types';
import { useData, useStore } from './store';
import { CapabilitySide } from './Systems';
import { Alert, Badge, Button, DetailSide, Empty, Field, Loading, Modal, PageHeader, Panel, RailFacts, SelectField, TextField, useSelection } from './ui';

interface CoverageResponse {
  days: number;
  since: string;
  environmentId?: string | null;
  runCount: number;
  capabilities: Record<string, CoverageStat>;
}

export function CoveragePage() {
  const data = useData();
  const { mutate, notify, save, remove } = useStore();
  const [quarantineBusy, setQuarantineBusy] = useState('');
  const [params, setParams] = useSearchParams();
  const [capSel, selectCap] = useSelection();
  const capFocus = capSel ? data.modules.find((m) => m.id === capSel) : undefined;
  const days = ['7', '14', '30'].includes(params.get('days') || '') ? params.get('days')! : '7';
  const systemId = params.get('system') || '';
  const domainId = params.get('domain') || '';
  const environmentId = params.get('environment') || '';
  async function toggleQuarantine(caseId: string, quarantined: boolean, title: string) {
    if (quarantineBusy) return;
    setQuarantineBusy(caseId);
    try {
      await mutate(`/cases/${caseId}/quarantine`, { quarantined: !quarantined });
      notify(quarantined ? `已解除隔离：${title}` : `已隔离：${title}（不再进入 PR 门禁）`);
    } catch (err) {
      notify(errorMessage(err));
    } finally {
      setQuarantineBusy('');
    }
  }
  const gapsOnly = params.get('view') !== 'all';
  const update = (values: Record<string, string>) =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        Object.entries(values).forEach(([key, value]) => (value ? next.set(key, value) : next.delete(key)));
        return next;
      },
      { replace: true },
    );
  const [coverage, setCoverage] = useState<CoverageResponse | null>(null);
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  // 质量趋势（按天通过率 + 校准进度）与不稳定用例榜：与覆盖统计同窗口 days。
  const [trends, setTrends] = useState<MetricsTrends | null>(null);
  const [trendError, setTrendError] = useState('');
  const [flakeItems, setFlakeItems] = useState<Record<string, CaseStability>>({});
  const [flakeRuns, setFlakeRuns] = useState(0);
  const [flakeError, setFlakeError] = useState('');
  // 接口覆盖缺口：OpenAPI 声明接口 + 现有用例路径对照，只受系统筛选影响（接口不挂域）。
  const [gaps, setGaps] = useState<CoverageGaps | null>(null);
  const [gapsError, setGapsError] = useState('');
  const [gapsOpen, setGapsOpen] = useState(false);
  const [requirements, setRequirements] = useState<RequirementCoverage | null>(null);
  const [reqError, setReqError] = useState('');
  const reqFilter = params.get('req') || '';
  // 场景 / 流程覆盖（G5-1，含 G5-5 步骤级汇总）：与能力覆盖同窗口、同环境口径。
  const [scenarioCov, setScenarioCov] = useState<ScenarioCoverageResponse | null>(null);
  const [scenarioCovError, setScenarioCovError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    setScenarioCov(null);
    setScenarioCovError('');
    const query = new URLSearchParams({ days });
    if (systemId) query.set('systemId', systemId);
    if (environmentId) query.set('environmentId', environmentId);
    api<ScenarioCoverageResponse>(`/coverage/scenarios?${query.toString()}`, { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted) setScenarioCov(next);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setScenarioCovError(errorMessage(err));
      });
    return () => controller.abort();
  }, [days, systemId, environmentId, data, tick]);
  // 主动复跑探测（G4-1）：对指定用例重复 N 轮统计失败率，不依赖历史翻转。
  const probes = data.flakyProbes || [];
  const [probeReports, setProbeReports] = useState<Record<string, FlakyProbeReport>>({});
  const [probeError, setProbeError] = useState('');
  const [probeBusy, setProbeBusy] = useState('');
  const [probeCreateOpen, setProbeCreateOpen] = useState(false);
  const probePending = Object.values(probeReports).some((report) => report.pendingRounds > 0);
  useEffect(() => {
    if (!probes.length) {
      setProbeReports({});
      return;
    }
    const controller = new AbortController();
    Promise.all(
      probes.map((probe) =>
        api<FlakyProbeReport>(`/flakyProbes/${probe.id}/report`, { signal: controller.signal }).catch((err) => {
          if (!controller.signal.aborted) setProbeError(errorMessage(err));
          return null;
        }),
      ),
    ).then((reports) => {
      if (controller.signal.aborted) return;
      const next: Record<string, FlakyProbeReport> = {};
      reports.forEach((report) => {
        if (report) next[report.probeId] = report;
      });
      setProbeReports(next);
    });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, tick]);
  useEffect(() => {
    if (!probePending) return;
    const timer = setInterval(() => setTick((t) => t + 1), 3000);
    return () => clearInterval(timer);
  }, [probePending]);
  async function startProbe(probe: FlakyProbe) {
    if (probeBusy) return;
    setProbeBusy(probe.id);
    try {
      const started = await mutate<FlakyProbeStartResult>(`/flakyProbes/${probe.id}/run`, {}, 'POST');
      notify(`已发起 ${started.rounds} 轮复跑：${probe.name}`);
      setTick((t) => t + 1);
    } catch (err) {
      notify(errorMessage(err));
    } finally {
      setProbeBusy('');
    }
  }
  async function quarantineFromProbe(report: FlakyProbeReport, note?: string) {
    if (quarantineBusy) return;
    const item = data.cases.find((c) => c.id === report.caseId);
    setQuarantineBusy(report.caseId);
    try {
      await mutate(`/cases/${report.caseId}/quarantine`, { quarantined: true, note });
      notify(`已隔离：${item?.title || report.caseId}（不再进入 PR 门禁）`);
    } catch (err) {
      notify(errorMessage(err));
    } finally {
      setQuarantineBusy('');
    }
  }
  async function deleteProbe(probe: FlakyProbe) {
    if (probeBusy) return;
    if (!window.confirm(`删除探测「${probe.name}」？各轮执行记录会保留，可稍后重新建探测。`)) return;
    setProbeBusy(probe.id);
    try {
      await remove('flakyProbes', probe.id);
    } catch (err) {
      notify(errorMessage(err));
    } finally {
      setProbeBusy('');
    }
  }
  useEffect(() => {
    const controller = new AbortController();
    setRequirements(null);
    setReqError('');
    api<RequirementCoverage>(`/coverage/requirements${systemId ? `?systemId=${encodeURIComponent(systemId)}` : ''}`, {
      signal: controller.signal,
    })
      .then((next) => {
        if (!controller.signal.aborted) setRequirements(next);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setReqError(errorMessage(err));
      });
    return () => controller.abort();
  }, [systemId, data, tick]);
  useEffect(() => {
    const controller = new AbortController();
    setGaps(null);
    setGapsError('');
    api<CoverageGaps>(`/coverage/gaps${systemId ? `?systemId=${encodeURIComponent(systemId)}` : ''}`, {
      signal: controller.signal,
    })
      .then((next) => {
        if (!controller.signal.aborted) setGaps(next);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setGapsError(errorMessage(err));
      });
    return () => controller.abort();
  }, [systemId, data, tick]);
  useEffect(() => {
    const controller = new AbortController();
    setTrends(null);
    setTrendError('');
    api<MetricsTrends>(`/metrics/trends?days=${days}`, { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted) setTrends(next);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setTrendError(errorMessage(err));
      });
    return () => controller.abort();
  }, [days, data]);
  useEffect(() => {
    const controller = new AbortController();
    setFlakeItems({});
    setFlakeError('');
    api<{ runsConsidered: number; items: Record<string, CaseStability> }>(`/cases/stability?days=${days}`, {
      signal: controller.signal,
    })
      .then((next) => {
        if (controller.signal.aborted) return;
        setFlakeItems(next.items || {});
        setFlakeRuns(next.runsConsidered || 0);
      })
      .catch((err) => {
        if (!controller.signal.aborted) {
          setFlakeError(errorMessage(err));
          setFlakeRuns(0);
        }
      });
    return () => controller.abort();
  }, [days, data]);
  useEffect(() => {
    const controller = new AbortController();
    setCoverage(null);
    setError('');
    api<CoverageResponse>(`/coverage?days=${days}${environmentId ? `&environmentId=${encodeURIComponent(environmentId)}` : ''}`, {
      signal: controller.signal,
    })
      .then((next) => {
        if (!controller.signal.aborted) setCoverage(next);
      })
      .catch((err) => {
        if (!controller.signal.aborted) setError(errorMessage(err));
      });
    return () => controller.abort();
  }, [days, environmentId, data, tick]);
  const modules = data.modules.filter((m) => (!systemId || m.systemId === systemId) && (!domainId || m.domainId === domainId));
  const rollup = coverage
    ? coverageRollup({
        systems: data.systems.filter((s) => !s.archived).filter((s) => !systemId || s.id === systemId),
        domains: data.domains.filter((d) => (!systemId || d.systemId === systemId) && (!domainId || d.id === domainId)),
        modules,
        cases: data.cases,
        scenarios: data.scenarios,
        stats: coverage.capabilities,
      })
    : null;
  const rows = (rollup?.capabilities || []).filter((r) => !gapsOnly || r.executableCount === 0 || r.lastStatus !== 'passed');
  const environment = data.environments.find((e) => e.id === environmentId);
  return (
    <>
      <PageHeader
        eyebrow="覆盖与质量"
        title="能力覆盖看板"
        description="先找没有可执行用例、尚未执行或最近未通过的能力；有执行记录不等于验证通过。"
        actions={
          <>
            <Link className="btn ghost" to="/systems">
              管理资产
            </Link>
            <Link className="btn primary" to="/regression">
              <Play size={14} />
              发起回归
            </Link>
          </>
        }
      />
      <div className="stack">
        <div className="toolbar">
          <SelectField
            label="统计窗口"
            value={days}
            onChange={(v) => update({ days: v || '7' })}
            options={[
              { id: '7', name: '近 7 天' },
              { id: '14', name: '近 14 天' },
              { id: '30', name: '近 30 天' },
            ]}
          />
          <SelectField
            label="执行环境"
            value={environmentId}
            onChange={(v) => update({ environment: v })}
            options={data.environments}
            placeholder="全部环境（混合统计）"
          />
          <SelectField
            label="所属系统"
            value={systemId}
            onChange={(v) => update({ system: v, domain: '' })}
            options={data.systems.filter((s) => !s.archived)}
            placeholder="全部系统"
          />
          <SelectField
            label="所属域"
            value={domainId}
            onChange={(v) => update({ domain: v })}
            options={data.domains
              .filter((d) => !systemId || d.systemId === systemId)
              .map((d) => ({ id: d.id, name: `${d.name}（${data.systems.find((s) => s.id === d.systemId)?.name || '未知系统'}）` }))}
            placeholder="全部域"
          />
        </div>
        <p className="text-sm muted">
          {environment ? `${environment.name} · ${environment.baseUrl}。` : '全部环境混合统计，建议先选择目标环境。'}
          {coverage && ` 当前环境与时间窗口内共有 ${coverage.runCount} 个完成任务，不含取消与进行中。`}
        </p>
        {/* 统计口径是低频参考：默认收起，把首屏留给缺口本身。 */}
        <details className="details">
          <summary>统计口径</summary>
          <div className="details-content stack text-sm muted">
            <p>资产覆盖按当前可执行用例统计；执行覆盖按窗口内有结果的能力统计（含阻塞）；最近通过只看窗口内最后一次结果。</p>
            <p>系统与域筛选作用于下方能力；同一任务涉及多个能力时，分别累计能力执行次数。</p>
          </div>
        </details>
        {error && (
          <Alert
            action={
              <Button variant="small" onClick={() => setTick((t) => t + 1)}>
                重试
              </Button>
            }
          >
            覆盖统计加载失败：{error}
          </Alert>
        )}
        {!data.systems.length ? (
          <Panel padded={false}>
            <Empty
              title="从第一个系统开始"
              description="建立系统和能力，再准备可执行的分支用例。"
              action={
                <Link className="btn" to="/systems">
                  创建系统
                </Link>
              }
            />
          </Panel>
        ) : !data.modules.length ? (
          <Panel padded={false}>
            <Empty
              title="还没有能力"
              action={
                <Link className="btn" to="/systems">
                  新建能力
                </Link>
              }
            />
          </Panel>
        ) : !rollup ? (
          !error && <Loading text="正在统计能力覆盖…" />
        ) : (
          <>
            <div className="grid three">
              {rollup.systems.map((s) => (
                <Panel
                  key={s.id}
                  title={
                    <span className="inline">
                      <Boxes size={16} />
                      {s.name}
                    </span>
                  }
                  extra={<Badge>{s.capCount} 个能力</Badge>}
                >
                  <dl className="coverage-metrics">
                    <div>
                      <dt>资产覆盖</dt>
                      <dd>
                        {s.assetCovered} / {s.capCount}
                      </dd>
                    </div>
                    <div>
                      <dt>执行覆盖</dt>
                      <dd>
                        {s.executed} / {s.capCount}
                      </dd>
                    </div>
                    <div>
                      <dt>最近通过</dt>
                      <dd>
                        {s.verified} / {s.capCount}
                      </dd>
                    </div>
                  </dl>
                  <div className="inline text-sm">
                    <span className="muted">{s.runs} 次能力执行</span>
                    {s.failed > 0 && <Badge value="failed">{s.failed} 次失败</Badge>}
                    {s.blocked > 0 && <Badge value="blocked">{s.blocked} 次阻塞</Badge>}
                    {s.unassignedCases > 0 && !domainId && <Link to={`/cases?system=${s.id}`}>{s.unassignedCases} 个用例未挂能力</Link>}
                  </div>
                </Panel>
              ))}
            </div>
            <Panel
              title={
                <span className="inline">
                  <Unplug size={15} />
                  接口覆盖缺口
                </span>
              }
              extra={
                <span className="muted text-sm">
                  {systemId ? '当前系统' : '全部在用系统'}
                  {domainId ? ' · 接口按系统统计' : ''}
                </span>
              }
              padded={false}
            >
              <div className="panel-body stack">
                {gapsError && (
                  <Alert
                    action={
                      <Button variant="small" onClick={() => setTick((t) => t + 1)}>
                        重试
                      </Button>
                    }
                  >
                    接口缺口加载失败：{gapsError}
                  </Alert>
                )}
                {!gaps && !gapsError && <Loading text="正在对照接口与用例…" />}
                {gaps &&
                  (() => {
                    const capabilityRows = gaps.capabilityGaps.filter((row) => modules.some((m) => m.id === row.moduleId));
                    return (
                      <>
                        <p className="text-sm">{coverageGapSummary(gaps.summary)}</p>
                        {gaps.gaps.length ? (
                          <>
                            <div className="table-scroll">
                              <table>
                                <thead>
                                  <tr>
                                    <th>接口</th>
                                    <th>系统</th>
                                    <th>缺口</th>
                                    <th>用例 / 待校准</th>
                                    <th>最近状态</th>
                                    <th>操作</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {(gapsOpen ? gaps.gaps : gaps.gaps.slice(0, 8)).map((item) => (
                                    <tr key={item.id}>
                                      <td>
                                        <span className="mono">
                                          {item.method} {item.path}
                                        </span>
                                        <div className="cell-sub">
                                          {[item.summary, item.capability, item.source === 'case' ? '按用例路径归类' : item.docName]
                                            .filter(Boolean)
                                            .join(' · ')}
                                        </div>
                                      </td>
                                      <td>{item.systemName}</td>
                                      <td>
                                        <Badge value={coverageGapBadgeValue(item.gap)}>{coverageGapLabel(item.gap)}</Badge>
                                      </td>
                                      <td>
                                        {item.caseCount} / {item.skeletonCount}
                                      </td>
                                      <td>
                                        {item.lastStatus ? (
                                          <>
                                            <Badge value={item.lastStatus} />
                                            <div className="cell-sub">{formatDate(item.lastRunAt || undefined)}</div>
                                          </>
                                        ) : (
                                          <span className="muted">未执行</span>
                                        )}
                                      </td>
                                      <td>
                                        {item.caseIds?.length === 1 ? (
                                          <Link className="btn ghost small" to={`/cases?sel=${item.caseIds[0]}`}>
                                            查看用例
                                          </Link>
                                        ) : (
                                          <Link className="btn ghost small" to={`/cases?system=${item.systemId}`}>
                                            {item.caseCount ? '查看用例' : '去建用例'}
                                          </Link>
                                        )}
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                            {gaps.gaps.length > 8 && (
                              <div className="inline">
                                <Button variant="ghost small" onClick={() => setGapsOpen((open) => !open)}>
                                  {gapsOpen ? '收起' : `展开全部 ${gaps.gaps.length} 条缺口`}
                                </Button>
                                {gaps.summary.truncated && (
                                  <span className="muted text-sm">仅列出前 {gaps.gaps.length} 条，请按系统筛选查看。</span>
                                )}
                              </div>
                            )}
                          </>
                        ) : (
                          <p className="muted text-sm">
                            当前范围没有接口覆盖缺口：已有接口都有已校准可执行用例，且最近一次执行通过。
                          </p>
                        )}
                        {capabilityRows.length > 0 && (
                          <details className="details">
                            <summary>能力缺口 · {capabilityRows.length} 个</summary>
                            <div className="details-content stack">
                              <p className="text-sm muted">{capabilityGapSummary(gaps.summary)}</p>
                              <div className="table-scroll">
                                <table>
                                  <thead>
                                    <tr>
                                      <th>能力</th>
                                      <th>系统</th>
                                      <th>用例 / 已校准可执行</th>
                                      <th>缺口</th>
                                      <th>操作</th>
                                    </tr>
                                  </thead>
                                  <tbody>
                                    {capabilityRows.map((row) => (
                                      <tr key={row.moduleId}>
                                        <td>{row.moduleName}</td>
                                        <td>{row.systemName}</td>
                                        <td>
                                          {row.caseCount} / {row.executableCount}
                                        </td>
                                        <td>
                                          <Badge value={row.gap === 'no-case' ? 'failed' : 'blocked'}>
                                            {capabilityGapLabel(row.gap)}
                                          </Badge>
                                        </td>
                                        <td>
                                          <Link className="btn ghost small" to={`/capabilities/${row.moduleId}`}>
                                            查看能力
                                          </Link>
                                        </td>
                                      </tr>
                                    ))}
                                  </tbody>
                                </table>
                              </div>
                            </div>
                          </details>
                        )}
                      </>
                    );
                  })()}
              </div>
            </Panel>
            <details className="details">
              <summary>
                <Layers size={14} /> 按域查看覆盖 · {rollup.domains.length} 个域
              </summary>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>域 / 系统</th>
                      <th>资产覆盖</th>
                      <th>执行覆盖</th>
                      <th>最近通过</th>
                      <th>能力执行次数</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rollup.domains.map((d) => (
                      <tr key={d.id}>
                        <td>
                          {d.name}
                          <div className="cell-sub">
                            {data.systems.find((s) => s.id === data.domains.find((x) => x.id === d.id)?.systemId)?.name}
                          </div>
                        </td>
                        <td>
                          {d.assetCovered} / {d.capCount}
                        </td>
                        <td>
                          {d.executed} / {d.capCount}
                        </td>
                        <td>
                          {d.verified} / {d.capCount}
                        </td>
                        <td>
                          {d.runs}（通过 {d.passed} / 失败 {d.failed} / 阻塞 {d.blocked}）
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </details>
            <div className="md-columns">
              <div className="md-main">
                <Panel
                  title={
                    <span className="inline">
                      <Component size={15} />
                      能力覆盖明细
                    </span>
                  }
                  extra={
                    <span className="muted text-sm">
                      {rows.length} / {modules.length} 个能力
                    </span>
                  }
                  padded={false}
                >
                  <div className="panel-body inline">
                    <label className="check">
                      <input type="checkbox" checked={gapsOnly} onChange={(e) => update({ view: e.target.checked ? '' : 'all' })} />
                      只看缺口与最近未通过
                    </label>
                    {(systemId || domainId) && (
                      <Button variant="ghost small" onClick={() => update({ system: '', domain: '' })}>
                        清除系统与域筛选
                      </Button>
                    )}
                  </div>
                  {rows.length ? (
                    <div className="table-scroll">
                      <table className="coverage-table">
                        <thead>
                          <tr>
                            <th>能力</th>
                            <th>域</th>
                            <th>用例 / 可执行</th>
                            <th>场景组合</th>
                            <th>能力执行次数</th>
                            <th>最近状态</th>
                            <th>操作</th>
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map((r) => (
                            <tr
                              key={r.capability.id}
                              className={r.capability.id === capSel ? 'row-selected' : ''}
                              onClick={(e) => {
                                if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                                selectCap(r.capability.id === capSel ? null : r.capability.id);
                              }}
                            >
                              <td>
                                <button
                                  type="button"
                                  className="cell-title"
                                  aria-pressed={r.capability.id === capSel}
                                  onClick={() => selectCap(r.capability.id === capSel ? null : r.capability.id)}
                                >
                                  {r.capability.name}
                                </button>
                                <div className="cell-sub">{data.systems.find((s) => s.id === r.capability.systemId)?.name}</div>
                              </td>
                              <td>{data.domains.find((d) => d.id === r.capability.domainId)?.name || '未归域'}</td>
                              <td>
                                {r.caseCount} / {r.executableCount}
                              </td>
                              <td>{r.scenarioCount}</td>
                              <td>
                                {r.runs}
                                <div className="cell-sub">
                                  通过 {r.passed} / 失败 {r.failed} / 阻塞 {r.blocked}
                                </div>
                              </td>
                              <td>
                                {r.lastStatus ? (
                                  <>
                                    <Badge value={r.lastStatus} />
                                    <div className="cell-sub">{formatDate(r.lastRunAt || undefined)}</div>
                                  </>
                                ) : (
                                  <span className="muted">窗口未执行</span>
                                )}
                              </td>
                              <td>
                                <Link className="btn ghost small" to={`/capabilities/${r.capability.id}`}>
                                  查看能力
                                </Link>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <Empty
                      title={gapsOnly && modules.length ? '当前范围没有待处理缺口' : '没有匹配的能力'}
                      description={
                        gapsOnly && modules.length
                          ? '这些能力有可执行用例，且窗口内最近一次结果通过；不代表所有分支已验证。'
                          : '调整系统与域筛选，或新增能力。'
                      }
                      action={<Button onClick={() => update({ view: 'all', system: '', domain: '' })}>查看全部能力</Button>}
                    />
                  )}
                </Panel>
              </div>
              <DetailSide
                open={!!capFocus}
                onClose={() => selectCap(null)}
                title={capFocus?.name || ''}
                idle={
                  <>
                    <Panel title="覆盖概览">
                      <RailFacts
                        items={[
                          ['能力总数', modules.length],
                          ['当前明细', rows.length],
                          ['最近未通过', rows.filter((r) => r.lastStatus && r.lastStatus !== 'passed').length],
                          ['统计窗口', `${days} 天`],
                        ]}
                      />
                    </Panel>
                    <Panel title="选中一条看详情" className="grow">
                      <p className="muted text-sm">点击能力行：右侧给出概要、分支用例与编辑入口；覆盖数字含义见上方汇总。</p>
                    </Panel>
                  </>
                }
              >
                {capFocus && <CapabilitySide item={capFocus} />}
              </DetailSide>
            </div>
            <div className="grid">
              <Panel
                title="质量趋势 · 通过率与校准进度"
                extra={<Badge>近 {days} 天</Badge>}
              >
                {trendError && <Alert>趋势统计加载失败：{trendError}</Alert>}
                {!trends && !trendError && <Loading text="正在统计质量趋势…" />}
                {trends &&
                  (() => {
                    const stats = trendWindowStats(trends.points);
                    const points = trends.points;
                    return (
                      <div className="stack">
                        <p className="text-sm">
                          通过率（按执行项）：
                          <strong>{stats.passRate === null ? '—' : `${Math.round(stats.passRate * 100)}%`}</strong>
                          <span className="muted">
                            {' '}
                            · 通过 {stats.passed} / 执行项 {stats.total} · 有执行 {stats.activeDays} 天 · 完成任务{' '}
                            {trends.runsConsidered} 个
                          </span>
                        </p>
                        {stats.total > 0 ? (
                          <div className="trend-chart" aria-label="每日通过率趋势">
                            {points.map((point) => {
                              const rate = point.passRate ?? 0;
                              return (
                                <span
                                  key={point.date}
                                  className={`trend-bar ${rate >= 1 ? '' : 'failed'}`}
                                  style={{ height: point.total ? `${Math.max(10, Math.round(rate * 100))}%` : '4px', opacity: point.total ? undefined : 0.25 }}
                                  title={
                                    point.total
                                      ? `${point.date} · 通过 ${point.passed}/${point.total}（${Math.round(rate * 100)}%）· 失败 ${point.failed} 错误 ${point.error} 阻塞 ${point.blocked}`
                                      : `${point.date} · 无执行`
                                  }
                                />
                              );
                            })}
                          </div>
                        ) : (
                          <p className="muted text-sm">窗口内暂无已完成执行，无法计算通过率趋势；可切换更长窗口或等待执行后再看。</p>
                        )}
                        <p className="text-sm" aria-label="校准进度">
                          <strong>校准进度：</strong>
                          {calibrationProgressText(trends.calibration)}
                          <span className="muted">
                            {' '}
                            · 窗口内批量校准累计 {trends.calibration.calibratedInWindow} 条（{trends.calibration.batchesInWindow}{' '}
                            批，按保留的最近 20 条记录近似）
                          </span>
                        </p>
                      </div>
                    );
                  })()}
              </Panel>
              <Panel title="不稳定用例榜" extra={<Badge>近 {days} 天 · 按切换与重试通过</Badge>}>
                {flakeError && <Alert>稳定性统计加载失败：{flakeError}</Alert>}
                {!flakeError &&
                  (() => {
                    const board = flakyLeaderboard(flakeItems, 8);
                    if (!board.length) {
                      return (
                        <p className="muted text-sm">
                          {flakeRuns === 0
                            ? '窗口内暂无已完成执行，暂无稳定性排名。'
                            : '窗口内没有执行 ≥ 2 次或重试后才通过的用例，尚未形成稳定性榜单。'}
                        </p>
                      );
                    }
                    return (
                      <div className="table-scroll">
                        <table>
                          <thead>
                            <tr>
                              <th>用例</th>
                              <th>执行</th>
                              <th>通过率</th>
                              <th>通过/失败切换</th>
                              <th>最近状态</th>
                              <th>操作</th>
                            </tr>
                          </thead>
                          <tbody>
                            {board.map(({ caseId, stat }) => {
                              const item = data.cases.find((c) => c.id === caseId);
                              const quarantined = item?.quarantined ?? stat.quarantined ?? false;
                              return (
                                <tr key={caseId}>
                                  <td>
                                    {item ? <Link to={`/cases/${caseId}`}>{item.title}</Link> : <span className="mono">{caseId}</span>}
                                    {stat.flaky && <Badge value="failed">不稳定 · 失败先复跑</Badge>}
                                    {quarantined && (
                                      <span className="tag" title={item?.quarantineNote || '已隔离：不进入 PR 门禁，避免不稳定用例拦合并'}>
                                        已隔离
                                      </span>
                                    )}
                                  </td>
                                  <td>{stat.executions}</td>
                                  <td>{Math.round(stat.passRate * 100)}%</td>
                                  <td>
                                    {stat.flips} 次
                                    {stat.retryPasses ? (
                                      <div className="cell-sub">另有 {stat.retryPasses} 次重试后通过（同口径计入）</div>
                                    ) : null}
                                    {stat.contractFlips ? (
                                      <div className="cell-sub">另有 {stat.contractFlips} 次契约漂移已降权</div>
                                    ) : null}
                                  </td>
                                  <td>
                                    <Badge value={stat.lastStatus} />
                                  </td>
                                  <td>
                                    <Button
                                      variant="small"
                                      busy={quarantineBusy === caseId}
                                      onClick={() => void toggleQuarantine(caseId, quarantined, item?.title || caseId)}
                                    >
                                      {quarantined ? '解除隔离' : '隔离'}
                                    </Button>
                                  </td>
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    );
                  })()}
              </Panel>
            </div>
            <Panel
              title="场景 / 流程覆盖"
              extra={
                scenarioCov ? (
                  <span className="muted text-sm">
                    {scenarioCov.summary.total} 个场景 · 窗口执行 {scenarioCov.summary.executed} · 最近通过{' '}
                    {scenarioCov.summary.verified} · 从未执行 {scenarioCov.summary.neverExecuted} · 未执行步骤{' '}
                    {scenarioCov.summary.unexecutedSteps}
                  </span>
                ) : (
                  <Badge>近 {days} 天</Badge>
                )
              }
              padded={false}
            >
              <div className="panel-body stack">
                {scenarioCovError && <Alert>场景覆盖统计加载失败：{scenarioCovError}</Alert>}
                {!scenarioCov && !scenarioCovError && <Loading text="正在统计场景覆盖…" />}
                {scenarioCov && (() => {
                  const rows = scenarioCoverageRows(scenarioCov.scenarios);
                  if (!rows.length) {
                    return (
                      <p className="muted text-sm">
                        当前范围没有回归场景；在「回归场景」中把用例串成链路后，这里统计每条链路与每一步的执行情况。
                      </p>
                    );
                  }
                  return (
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            <th>场景</th>
                            <th>系统</th>
                            <th>步骤</th>
                            <th>执行次数</th>
                            <th>最近状态</th>
                            <th>步骤覆盖</th>
                            <th>操作</th>
                          </tr>
                        </thead>
                        <tbody>
                          {rows.map(({ id, stat }) => {
                            const scenario = data.scenarios.find((s) => s.id === id);
                            return (
                              <tr key={id}>
                                <td>
                                  {scenario ? (
                                    <Link to={`/scenarios/${id}`}>{scenario.name}</Link>
                                  ) : (
                                    <span className="mono">{id}</span>
                                  )}
                                  {stat.neverExecuted && <Badge value="blocked">从未执行</Badge>}
                                </td>
                                <td>{data.systems.find((s) => s.id === scenario?.systemId)?.name || '—'}</td>
                                <td>{stat.steps.length}</td>
                                <td>
                                  {stat.runs}
                                  {stat.runs > 0 && (
                                    <div className="cell-sub">
                                      通过 {stat.passed} / 失败 {stat.failed} / 阻塞 {stat.blocked}
                                      {stat.skipped ? ` / 跳过 ${stat.skipped}` : ''}
                                    </div>
                                  )}
                                </td>
                                <td>
                                  {stat.lastStatus ? (
                                    <>
                                      <Badge value={stat.lastStatus} />
                                      <div className="cell-sub">{formatDate(stat.lastRunAt || undefined)}</div>
                                    </>
                                  ) : (
                                    <span className="muted">窗口未执行</span>
                                  )}
                                </td>
                                <td>
                                  {scenarioStepSummary(stat.steps)}
                                  {stat.steps.length > 0 && (
                                    <details className="details">
                                      <summary>逐步明细</summary>
                                      <div className="details-content stack">
                                        {stat.steps.map((step, index) => (
                                          <div className="inline text-sm wrap" key={`${step.caseId}-${index}`}>
                                            <Link to={`/cases/${step.caseId}`}>{step.title}</Link>
                                            {step.lastStatus ? (
                                              <Badge value={step.lastStatus} />
                                            ) : (
                                              <span className="tag">未执行</span>
                                            )}
                                            <span className="muted">
                                              执行 {step.executed} · 通过 {step.passed} / 失败 {step.failed} / 阻塞{' '}
                                              {step.blocked} / 跳过 {step.skipped}
                                            </span>
                                          </div>
                                        ))}
                                      </div>
                                    </details>
                                  )}
                                </td>
                                <td>
                                  {scenario && (
                                    <Link className="btn ghost small" to={`/scenarios/${id}`}>
                                      查看场景
                                    </Link>
                                  )}
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  );
                })()}
              </div>
            </Panel>
            <Panel
              title="主动复跑探测"
              extra={
                <Button variant="small" onClick={() => setProbeCreateOpen(true)}>
                  新建探测
                </Button>
              }
              padded={false}
            >
              <div className="panel-body stack">
                <p className="text-sm muted">
                  对指定用例重复执行 N 轮（每轮独立任务、不重试），统计样本级失败率：既有通过又有失败即判不稳定，
                  不依赖历史翻转——一次偶发通过掩盖不了问题。数据驱动用例每轮按组展开。
                </p>
                {probeError && <Alert>探测报告加载失败：{probeError}</Alert>}
                {!probes.length ? (
                  <p className="muted text-sm">还没有探测任务。对怀疑偶发失败的用例新建探测，用重复执行拿证据。</p>
                ) : (
                  <div className="table-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>探测</th>
                          <th>用例</th>
                          <th>环境</th>
                          <th>轮次</th>
                          <th>结论</th>
                          <th>样本</th>
                          <th>操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {probes.map((probe) => {
                          const report = probeReports[probe.id];
                          const item = data.cases.find((c) => c.id === probe.caseId);
                          const quarantined = item?.quarantined ?? false;
                          return (
                            <tr key={probe.id}>
                              <td>{probe.name}</td>
                              <td>
                                {item ? <Link to={`/cases/${probe.caseId}`}>{item.title}</Link> : <span className="mono">{probe.caseId}</span>}
                                {quarantined && <span className="tag">已隔离</span>}
                              </td>
                              <td>{data.environments.find((e) => e.id === probe.environmentId)?.name || '环境已删除'}</td>
                              <td>
                                {report ? `${report.roundsFinished}/${report.roundsPlanned}` : `—/${probe.rounds}`}
                                {report && report.pendingRounds > 0 && <div className="cell-sub">{report.pendingRounds} 轮执行中</div>}
                              </td>
                              <td>
                                {report ? (
                                  <>
                                    <Badge value={probeVerdictBadge(report.verdict)}>{probeVerdictLabel(report.verdict)}</Badge>
                                    <div className="cell-sub">{report.message}</div>
                                  </>
                                ) : (
                                  <span className="muted">加载中</span>
                                )}
                              </td>
                              <td>
                                {report ? (
                                  <>
                                    {probeSampleSummary(report)}
                                    {report.rounds.length > 0 && (
                                      <details className="details">
                                        <summary>逐轮明细</summary>
                                        <div className="details-content stack">
                                          {report.rounds.map((round, index) => (
                                            <div className="inline text-sm wrap" key={round.runId}>
                                              <span>第 {index + 1} 轮</span>
                                              <Badge value={round.outcome} />
                                              <Link to={`/runs/${round.runId}`}>查看执行</Link>
                                            </div>
                                          ))}
                                        </div>
                                      </details>
                                    )}
                                  </>
                                ) : (
                                  '—'
                                )}
                              </td>
                              <td>
                                <div className="inline wrap">
                                  <Button variant="small" busy={probeBusy === probe.id} onClick={() => void startProbe(probe)}>
                                    再跑一轮
                                  </Button>
                                  {report?.verdict === 'flaky' && !quarantined && (
                                    <Button
                                      variant="small"
                                      busy={quarantineBusy === probe.caseId}
                                      onClick={() => void quarantineFromProbe(report, `复跑探测判定 flaky（${probe.name}）`)}
                                    >
                                      隔离用例
                                    </Button>
                                  )}
                                  {quarantined && item && (
                                    <Button variant="small" busy={quarantineBusy === probe.caseId} onClick={() => void toggleQuarantine(probe.caseId, true, item.title)}>
                                      解除隔离
                                    </Button>
                                  )}
                                  <Button variant="ghost small" busy={probeBusy === probe.id} onClick={() => void deleteProbe(probe)}>
                                    删除
                                  </Button>
                                </div>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>
            </Panel>
          </>
        )}

            <Panel
              title="需求 / 单据覆盖矩阵"
              extra={
                <span className="muted text-sm">
                  {requirements ? `${requirements.total} 个单据 · ${requirements.unassignedCount} 条用例未关联` : '按用例单据号汇总'}
                </span>
              }
              padded={false}
            >
              <div className="panel-body stack">
                <div className="toolbar">
                  <input
                    aria-label="按单据号筛选"
                    placeholder="输入需求 / 单据号筛选，如 REQ-DEMO-001"
                    value={reqFilter}
                    onChange={(e) => update({ req: e.target.value })}
                  />
                  {reqFilter && (
                    <Button variant="ghost small" onClick={() => update({ req: '' })}>
                      清除筛选
                    </Button>
                  )}
                </div>
                {reqError && <Alert>需求覆盖统计加载失败：{reqError}</Alert>}
                {!requirements && !reqError && <Loading text="正在汇总单据覆盖…" />}
                {requirements && (() => {
                  const items = requirements.items.filter((item) => !reqFilter || item.requirementKey.toLowerCase().includes(reqFilter.toLowerCase()));
                  return items.length ? (
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            <th>需求 / 单据号</th>
                            <th>用例数</th>
                            <th>通过</th>
                            <th>失败 / 阻塞</th>
                            <th>未执行</th>
                            <th>已执行覆盖率</th>
                            <th>关联用例</th>
                          </tr>
                        </thead>
                        <tbody>
                          {items.map((item) => (
                            <tr key={item.requirementKey}>
                              <td className="mono">{item.requirementKey}</td>
                              <td>{item.caseCount}</td>
                              <td>{item.passed}</td>
                              <td>
                                {item.failed + item.blocked}
                                {(item.failed > 0 || item.blocked > 0) && <Badge value="failed">需关注</Badge>}
                              </td>
                              <td>{item.unexecuted}</td>
                              <td>{Math.round(item.coverageRate * 100)}%</td>
                              <td>
                                <details className="details">
                                  <summary>查看 {item.cases.length} 条用例</summary>
                                  <div className="details-content stack">
                                    {item.cases.map((entry) => (
                                      <div className="inline text-sm wrap" key={entry.caseId}>
                                        <Link to={`/cases/${entry.caseId}`}>{entry.title}</Link>
                                        <Badge value={entry.status === 'unexecuted' ? undefined : entry.status}>
                                          {entry.status === 'unexecuted' ? '未执行' : entry.status}
                                        </Badge>
                                      </div>
                                    ))}
                                  </div>
                                </details>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="muted text-sm">
                      {reqFilter ? '没有匹配该单据号的用例关联。' : '当前范围没有带需求 / 单据号的用例；可在用例编辑器的「需求 / 单据号」中补充。'}
                    </p>
                  );
                })()}
              </div>
            </Panel>
      </div>
      {probeCreateOpen && (
        <ProbeCreateModal
          onClose={() => setProbeCreateOpen(false)}
          onCreated={(probe) => {
            setProbeCreateOpen(false);
            void startProbe(probe);
          }}
          save={save}
        />
      )}
    </>
  );
}

function ProbeCreateModal({
  onClose,
  onCreated,
  save,
}: {
  onClose: () => void;
  onCreated: (probe: FlakyProbe) => void;
  save: (entity: 'flakyProbes', body: unknown) => Promise<FlakyProbe>;
}) {
  const data = useData();
  const [name, setName] = useState('');
  const [caseId, setCaseId] = useState('');
  const [environmentId, setEnvironmentId] = useState('');
  const [rounds, setRounds] = useState('5');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const selected = data.cases.find((c) => c.id === caseId);
  const executableCases = data.cases.filter(canExecuteCase);
  const envOptions = data.environments.filter(
    (env) => !selected || !env.systemId || !selected.systemId || env.systemId === selected.systemId,
  );
  async function submit() {
    if (busy) return;
    if (!name.trim() || !caseId || !environmentId) {
      setError('请填写探测名称、用例与环境。');
      return;
    }
    const count = Number(rounds);
    if (!Number.isInteger(count) || count < 2 || count > 20) {
      setError('轮次必须是 2–20 的整数。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const probe = await save('flakyProbes', { name: name.trim(), caseId, environmentId, rounds: count });
      onCreated(probe);
    } catch (err) {
      setError(errorMessage(err));
      setBusy(false);
    }
  }
  return (
    <Modal title="新建复跑探测" onClose={onClose} busy={busy}>
      <div className="stack">
        {error && <Alert>{error}</Alert>}
        <TextField label="探测名称" value={name} onChange={setName} required placeholder="例如：下单接口偶发超时探测" />
        <SelectField
          label="用例"
          value={caseId}
          onChange={(value) => {
            setCaseId(value);
            setEnvironmentId('');
            if (!name.trim() && value) {
              const item = data.cases.find((c) => c.id === value);
              if (item) setName(`复跑探测 · ${item.title}`);
            }
          }}
          options={executableCases.map((c) => ({
            id: c.id,
            name: `${c.title}（${data.systems.find((s) => s.id === c.systemId)?.name || '未知系统'}）`,
          }))}
          placeholder="选择要复跑的用例"
          hint="只列可自动执行的用例；手工与待校准骨架不可探测"
        />
        <SelectField
          label="执行环境"
          value={environmentId}
          onChange={setEnvironmentId}
          options={envOptions.map((env) => ({ id: env.id, name: env.systemId ? env.name : `${env.name}（共享）` }))}
          placeholder="选择环境"
          hint="环境归属系统须与用例一致（共享环境不限）"
        />
        <Field label="复跑轮次" hint="2–20 轮，每轮一个独立执行任务（不重试）；数据驱动用例每轮按组展开">
          <input type="number" min={2} max={20} value={rounds} onChange={(e) => setRounds(e.target.value)} />
        </Field>
        <div className="inline">
          <Button variant="primary" busy={busy} onClick={() => void submit()}>
            创建并发起
          </Button>
          <Button variant="ghost" onClick={onClose}>
            取消
          </Button>
        </div>
      </div>
    </Modal>
  );
}
