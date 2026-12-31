import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowRight, Boxes, CheckCircle2, Play, ShieldCheck, TrendingUp } from 'lucide-react';
import { api } from './api';
import { canExecuteCase, errorMessage, nextStep, p0OutsideScenarios, runTrend, uncoveredModules } from './domain';
import { useData, useStore } from './store';
import { DemoProjectLoader } from './DemoProject';
import { RunTable } from './Runs';
import type { RunSummary } from './types';
import { Alert, Badge, Button, Empty, PageHeader, Panel, SelectField } from './ui';

export function OverviewPage() {
  const data = useData();
  const { refresh } = useStore();
  const [showMigration, setShowMigration] = useState(() => {
    try {
      return localStorage.getItem('radar-8765-notice-dismissed') !== '1';
    } catch {
      return true;
    }
  });
  const dismissMigration = () => {
    setShowMigration(false);
    try {
      localStorage.setItem('radar-8765-notice-dismissed', '1');
    } catch {}
  };
  const active = data.runCounts.active;
  const [trendRuns, setTrendRuns] = useState<RunSummary[]>(data.runs);
  const [trendError, setTrendError] = useState('');
  const [tick, setTick] = useState(0);
  const [environmentId, setEnvironmentId] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    void api<{ items: RunSummary[] }>('/runs?limit=50', { signal: controller.signal })
      .then((page) => {
        if (!controller.signal.aborted) {
          setTrendRuns(page.items);
          setTrendError('');
        }
      })
      .catch((error) => {
        if (!controller.signal.aborted) setTrendError(errorMessage(error));
      });
    return () => controller.abort();
  }, [data.runs, tick]);
  useEffect(() => {
    if (!active) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      await refresh();
      if (!stopped) timer = setTimeout(poll, 1000);
    }
    timer = setTimeout(poll, 1000);
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [active, refresh]);
  const recent = [...data.runs].sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime()).slice(0, 5);
  const pendingChanges = data.changes.filter((c) => c.validation?.status !== 'passed');
  const latestCompleted = trendRuns.find((r) => ['passed', 'failed', 'error'].includes(r.status));
  const activeSystems = data.systems.filter((s) => !s.archived);
  const setup = [
    { title: '建立系统边界', done: !!activeSystems.length, text: '维护系统、域、能力与代码路径', to: '/systems' },
    { title: '准备测试资产', done: !!data.cases.length, text: '创建用例或导入测试资产', to: '/cases' },
    { title: '配置执行环境', done: !!data.environments.length, text: '设置目标地址、变量与密钥', to: '/environments' },
    { title: '启动真实回归', done: !!data.runCounts.total, text: '确认范围后启动第一次验证', to: '/regression' },
  ];
  const doneCount = setup.filter((s) => s.done).length;
  const step = nextStep({
    systems: activeSystems.length,
    cases: data.cases.length,
    environments: data.environments.length,
    runs: data.runCounts.total,
    changes: data.changes.length,
    pendingChanges: pendingChanges.length,
    latestRunId: recent[0]?.id,
    latestFailureId: latestCompleted && ['failed', 'error'].includes(latestCompleted.status) ? latestCompleted.id : undefined,
  });
  const trend = runTrend(trendRuns.filter((r) => !environmentId || r.environmentId === environmentId));
  const uncovered = uncoveredModules(data.modules, data.cases.filter(canExecuteCase));
  const p0Out = p0OutsideScenarios(data.cases, data.scenarios);
  return (
    <>
      <PageHeader eyebrow="工作区总览" title="回归工作台" description="从待处理问题出发，确认每次变更的验证依据。" />
      <div className="stack">
        {showMigration && (
          <Alert
            type="info"
            action={
              <Button variant="small" onClick={dismissMigration}>
                知道了
              </Button>
            }
          >
            <strong>已从 8765 迁移：</strong>旧 8765 入口已停用，其本地数据不会自动同步到当前工作区。
            {data.version ? ` 当前版本 v${data.version.version}（${data.version.release}）。` : ''}
          </Alert>
        )}
        <section className="panel hero">
          <div>
            <div className="inline hero-head">
              <h2>{step.title}</h2>
              <Badge>{step.label}</Badge>
            </div>
            <p>{step.text}</p>
            <div className="inline">
              <Link className="btn primary" to={step.to}>
                {step.cta}
                <ArrowRight size={14} />
              </Link>
              {step.secondary && step.secondary.to !== step.to && (
                <Link className="btn ghost" to={step.secondary.to}>
                  {step.secondary.label}
                </Link>
              )}
              {active > 0 && (
                <Link className="btn" to="/runs">
                  {active} 个任务进行中
                </Link>
              )}
            </div>
          </div>
        </section>
        <div className="workspace-inventory" aria-label="工作区资产概况">
          <Link to="/cases">
            <strong>{data.cases.length}</strong> 用例 <span className="muted">/ {data.cases.filter(canExecuteCase).length} 可执行</span>
          </Link>
          <Link to="/scenarios">
            <strong>{data.scenarios.length}</strong> 场景
          </Link>
          <Link to="/systems">
            <strong>{data.modules.length}</strong> 能力 · {activeSystems.length} 系统
          </Link>
          <Link to="/runs">
            <strong>{data.runCounts.total}</strong> 历史任务
          </Link>
        </div>
        {doneCount < 4 && (
          <Panel
            title={`准备工作 · ${doneCount}/4`}
            extra={<DemoProjectLoader redirectTo="/suites" small />}
          >
            <ol className="setup-checklist">
              {setup.map((item) => (
                <li key={item.title}>
                  <CheckCircle2 size={16} className={item.done ? 'text-success' : 'muted'} />
                  <Link to={item.to}>{item.title}</Link>
                  <span className="muted text-sm">{item.done ? '已准备' : item.text}</span>
                </li>
              ))}
            </ol>
          </Panel>
        )}
        {pendingChanges.length > 0 && (
          <Panel
            title={`尚未获得有效通过结果的变更 · ${pendingChanges.length}`}
            extra={
              <Link className="text-sm" to="/changes">
                管理变更 →
              </Link>
            }
          >
            <div className="attention-list">
              {pendingChanges.slice(0, 3).map((c) => (
                <div className="attention-row" key={c.id}>
                  <div>
                    <Link className="cell-title" to={`/changes?sel=${c.id}`}>
                      {c.title}
                    </Link>
                    <p className="text-sm muted">
                      {c.validation?.status === 'stale'
                        ? '分析或执行依据已过期'
                        : c.validation?.status === 'running'
                          ? '正在执行，请等待结果'
                          : c.validation?.status === 'failed'
                            ? '最近验证未通过'
                            : c.validation?.status === 'unrun'
                              ? '已分析，尚未完成有效验证'
                              : '需要分析影响范围'}
                    </p>
                  </div>
                  <Link
                    className="btn small"
                    to={
                      c.validation?.lastRunId && ['failed', 'running'].includes(c.validation.status)
                        ? `/runs/${c.validation.lastRunId}`
                        : `/changes/${c.id}`
                    }
                  >
                    查看下一步
                  </Link>
                </div>
              ))}
            </div>
          </Panel>
        )}
        <div className="overview-columns">
          <Panel
            title="最近执行"
            extra={
              <Link className="text-sm" to="/runs">
                全部记录 →
              </Link>
            }
            padded={false}
          >
            {recent.length ? (
              <RunTable runs={recent} compact />
            ) : (
              <Empty
                title="等待第一次真实执行"
                description="准备好系统、用例和环境后，再发起验证。"
                action={
                  <Link className="btn" to="/regression">
                    <Play size={14} />
                    创建回归任务
                  </Link>
                }
              />
            )}
          </Panel>
          <Panel
            title="覆盖关注项"
            extra={
              <Link className="text-sm" to="/coverage">
                覆盖看板 →
              </Link>
            }
          >
            <div className="coverage-rail">
              <div className="coverage-block">
                <div className="coverage-head">
                  <Boxes size={15} />
                  缺少可执行分支
                </div>
                {uncovered.length ? (
                  <div className="coverage-list">
                    {uncovered.slice(0, 5).map((m) => (
                      <Link className="coverage-item" key={m.id} to={`/systems?sel=${m.id}`}>
                        {m.name}
                        <span className="text-sm muted">补充用例 →</span>
                      </Link>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm muted">
                    {data.modules.length ? '所有能力都有可执行用例；是否通过请查看覆盖看板。' : '尚未建立能力。'}
                  </p>
                )}
              </div>
              <div className="coverage-block">
                <div className="coverage-head">
                  <ShieldCheck size={15} />
                  P0 未编入场景
                </div>
                {p0Out.length ? (
                  <div className="coverage-list">
                    {p0Out.slice(0, 4).map((c) => (
                      <Link className="coverage-item" key={c.id} to={`/cases?sel=${c.id}`}>
                        {c.title}
                      </Link>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm muted">
                    {data.cases.some((c) => c.priority === 'P0') ? '全部 P0 用例已编入场景。' : '尚无 P0 用例。'}
                  </p>
                )}
              </div>
            </div>
          </Panel>
        </div>
        <Panel
          title={
            <span className="inline">
              <TrendingUp size={15} />
              最近执行结果分布
            </span>
          }
          extra={<span className="text-sm muted">最近 50 个任务中最多取 10 次完成执行</span>}
        >
          <div className="stack">
            <SelectField
              label="结果环境"
              value={environmentId}
              onChange={setEnvironmentId}
              options={data.environments}
              placeholder="全部环境（不可直接比较）"
            />
            {trendError && (
              <Alert
                action={
                  <Button variant="small" onClick={() => setTick((n) => n + 1)}>
                    重试
                  </Button>
                }
              >
                结果历史加载失败，当前仅供参考：{trendError}
              </Alert>
            )}
            {trend.length ? (
              <>
                <div className="trend-chart">
                  {trend.map((t) => (
                    <Link
                      key={t.id}
                      className={`trend-bar ${t.status}`}
                      to={`/runs?sel=${t.id}`}
                      style={{ height: `${Math.max(12, Math.round(t.rate * 100))}%` }}
                      title={`${t.name} · 执行项通过率 ${Math.round(t.rate * 100)}%`}
                      aria-label={`${t.name}，执行项通过率 ${Math.round(t.rate * 100)}%`}
                    />
                  ))}
                </div>
                <p className="text-sm muted">按执行项（独立用例或场景）计算，包含错误任务。不同任务范围可能不同，不作为同基准质量趋势。</p>
              </>
            ) : (
              <p className="text-sm muted">当前范围没有完成的执行记录。</p>
            )}
          </div>
        </Panel>
      </div>
    </>
  );
}
