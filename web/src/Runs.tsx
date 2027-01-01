import { useEffect, useId, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, CheckCircle2, Download, LoaderCircle, Play, RefreshCw, RotateCw, Square, XCircle } from 'lucide-react';
import { api, downloadReport } from './api';
import { CrossPlatformLinks } from './CrossPlatformLinks';
import {
  CROSS_PLATFORM_FIELDS,
  crossPlatformParamsForRun,
  hasCrossPlatformContext,
} from './crossPlatform.ts';
import { DefectDialog } from './DefectDialog';
import { QuickRun } from './QuickRun';
import { PreflightNotice, usePreflight } from './preflight';
import {
  durationLabel,
  formatMs,
  errorMessage,
  formatDate,
  isActive,
  canRetry,
  relativeTime,
  resultHint,
  resultCounts,
  triageFailures,
  triageSummary,
  runDiffSummary,
  readRunList,
  runListSearch,
  resolveRunPageDisplay,
  assertionLabel,
  assertionChangeLabel,
  displayResultError,
  plainFailureSummary,
  RUN_PAGE_SIZES,
} from './domain';
import { useAction, useData, useStore } from './store';
import {
  Alert,
  Badge,
  Button,
  Code,
  CopyButton,
  DetailSide,
  Empty,
  Loading,
  Modal,
  PageHeader,
  Panel,
  RailFacts,
  SelectField,
  TextField,
  statusLabel,
  useBackToList,
  useSelection,
} from './ui';
import type { FailureTriageItem } from './domain';
import type { AttributionEvent, AttributionPayload, DefectRecord, Result, ResultAssertion, Run, RunDiff, RunDiffAssertionChange, RunPage, RunSummary } from './types';

function assertionValue(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function AssertionChanges({ changes }: { changes?: RunDiffAssertionChange[] }) {
  if (!changes || changes.length === 0) return null;
  return (
    <details className="details">
      <summary className="text-sm">断言变化 {changes.length}</summary>
      <div className="details-content stack">
        {changes.map((change, index) => (
          <div key={`${change.kind}-${change.name}-${index}`} className="inline text-sm">
            <Badge value={(change.targetPassed ?? change.basePassed) ? 'passed' : 'failed'} />
            <span>{assertionChangeLabel(change)}</span>
            {change.expected !== undefined && change.expected !== null && (
              <span className="muted">期望 {assertionValue(change.expected)}</span>
            )}
            {change.message && (
              <span className="muted wrap" title={change.message}>
                {displayResultError(change.message)}
              </span>
            )}
          </div>
        ))}
      </div>
    </details>
  );
}

function AssertionDetail({ assertion }: { assertion: ResultAssertion }) {
  const message = assertion.message || assertion.error;
  const hasValues = assertion.expected !== undefined || assertion.actual !== undefined;
  if (!message && !hasValues && !(assertion.violations || []).length && !(assertion.sub || []).length) return null;
  return (
    <>
      {message && <p className={assertion.passed ? 'text-sm muted wrap' : 'text-danger wrap'}>{displayResultError(message)}</p>}
      {hasValues && (
        <p className="text-sm muted wrap">
          {assertion.expected !== undefined && (
            <>
              期望 <code>{assertionValue(assertion.expected)}</code>
            </>
          )}
          {assertion.expected !== undefined && assertion.actual !== undefined && ' · '}
          {assertion.actual !== undefined && (
            <>
              实际 <code>{assertionValue(assertion.actual)}</code>
            </>
          )}
        </p>
      )}
      {assertion.sql && (
        <p className="text-sm muted wrap">
          只读查询 <code>{assertion.sql}</code>
          {assertion.query && ` · 返回 ${assertion.query.rowCount} 行 / ${assertion.query.columns.length} 列 · ${assertion.query.elapsedMs}ms`}
        </p>
      )}
      {typeof assertion.attempts === 'number' && (
        <p className="text-sm muted">共发起 {assertion.attempts} 次请求（时间窗内轮询）</p>
      )}
      {(assertion.violations || []).length > 0 && (
        <ul className="text-sm muted wrap">
          {assertion.violations!.map((item, index) => (
            <li key={index}>{item}</li>
          ))}
        </ul>
      )}
      {(assertion.sub || []).length > 0 && (
        <ul className="text-sm wrap">
          {assertion.sub!.map((item, index) => (
            <li key={index} className={item.passed ? 'muted' : 'text-danger'}>
              {item.passed ? '✓' : '✗'} {item.name}
              {(item.message || item.error) && ` · ${displayResultError(item.message || item.error || '')}`}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}

export function RunTable({
  runs,
  compact = false,
  busy = false,
  onRerun,
  onCancel,
  onReport,
  selectedId = '',
  onSelect,
}: {
  runs: RunSummary[];
  compact?: boolean;
  busy?: boolean;
  onRerun?: (run: RunSummary) => void;
  onCancel?: (run: RunSummary) => void;
  onReport?: (run: RunSummary) => void;
  selectedId?: string;
  onSelect?: (run: RunSummary) => void;
}) {
  const data = useData();
  const { crossPlatform } = useStore();
  const navigate = useNavigate();
  const withActions = !compact && !!(onRerun || onCancel || onReport);
  return (
    <div className="table-scroll">
      <table className={`runs-table ${compact ? 'compact' : ''} ${busy ? 'is-updating' : ''}`} aria-busy={busy || undefined}>
        <thead>
          <tr>
            <th>任务</th>
            {!compact && <th>批次</th>}
            <th>状态</th>
            <th>结果</th>
            {!compact && <th>执行环境</th>}
            <th>创建时间</th>
            {withActions && <th>操作</th>}
          </tr>
        </thead>
        <tbody>
          {runs.map((run) => {
            const change = run.changeId ? data.changes.find((c) => c.id === run.changeId) : undefined;
            const duration = durationLabel(run.startedAt, run.finishedAt);
            const active = isActive(run.status);
            return (
              <tr
                key={run.id}
                className={`row-link ${run.status === 'failed' || run.status === 'error' ? 'row-bad' : ''} ${
                  run.id === selectedId ? 'row-selected' : ''
                }`}
                onClick={(e) => {
                  if ((e.target as HTMLElement).closest('a,button')) return;
                  if (onSelect) onSelect(run);
                  else navigate(`/runs/${run.id}`);
                }}
              >
                <td>
                  {onSelect ? (
                    <button type="button" className="cell-title" aria-pressed={run.id === selectedId} onClick={() => onSelect(run)}>
                      {run.name}
                    </button>
                  ) : (
                    <Link className="cell-title" to={`/runs/${run.id}`}>
                      {run.name}
                    </Link>
                  )}
                  <div className="cell-sub">
                    {duration ? `耗时 ${duration} · ` : ''}
                    {change ? `变更：${change.title}` : '未关联变更'}
                  </div>
                  {withActions && (
                    <CrossPlatformLinks params={crossPlatformParamsForRun(run, crossPlatform)} compact />
                  )}
                </td>
                {!compact && (
                  <td className="mono text-sm" title={run.batchNo || '未设置批次'}>
                    {run.batchNo || <span className="muted">—</span>}
                  </td>
                )}
                <td>
                  <Badge value={run.status} />
                </td>
                <td>
                  {(() => {
                    const stats = run.acceptanceStats || run.stats;
                    const rate = run.acceptanceStats?.passRate;
                    return (
                      <>
                        <span className={stats.passed ? 'text-success' : 'muted'}>{stats.passed}</span>
                        <span className="muted"> / {stats.total}</span>
                        {rate !== null && rate !== undefined && <span className="muted"> · {rate}%</span>}
                        {stats.failed > 0 && <span className="text-danger"> · {stats.failed} 失败</span>}
                        {stats.blocked > 0 && <span className="text-warning"> · {stats.blocked} 阻塞</span>}
                        {(stats.skipped || 0) > 0 && <span className="muted"> · {stats.skipped} 跳过</span>}
                        {!!run.acceptanceStats?.excluded && (
                          <span className="muted" title="标记「断言待校验」的骨架用例不计入验收通过率；括号内为包含骨架的原始执行结果">
                            {' '}· 排除骨架 {run.acceptanceStats.excluded}
                            {run.acceptanceStats.rawTotal > 0 && (
                              <>
                                {' '}(原始 {run.acceptanceStats.rawPassRate === null ? '—' : `${run.acceptanceStats.rawPassRate}%`})
                              </>
                            )}
                          </span>
                        )}
                      </>
                    );
                  })()}
                </td>
                {!compact && <td>{data.environments.find((e) => e.id === run.environmentId)?.name || '环境已删除'}</td>}
                <td className="text-sm muted" title={formatDate(run.createdAt)}>
                  {relativeTime(run.createdAt)}
                </td>
                {withActions && (
                  <td>
                    <div className="table-actions">
                      {onRerun && (
                        <Button
                          variant="ghost small"
                          title="按最新配置重跑"
                          aria-label={`按最新配置重跑 ${run.name}`}
                          onClick={() => onRerun(run)}
                        >
                          <RotateCw size={13} />
                        </Button>
                      )}
                      {onReport && (
                        <Button
                          variant="ghost small"
                          title={active ? '任务结束后可下载报告' : '下载 HTML 报告'}
                          aria-label={`下载报告 ${run.name}`}
                          disabled={active}
                          onClick={() => onReport(run)}
                        >
                          <Download size={13} />
                        </Button>
                      )}
                      {onCancel && active && (
                        <Button variant="ghost small" title="取消执行" aria-label={`取消 ${run.name}`} onClick={() => onCancel(run)}>
                          <Square size={13} />
                        </Button>
                      )}
                    </div>
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
const runPageCache = new Map<string, RunPage>();
export function RunsPage() {
  const data = useData();
  const { refresh, mutate, notify, crossPlatform, updateCrossPlatform, clearCrossPlatform } = useStore();
  const [params, setParams] = useSearchParams();
  const [selectedId, select] = useSelection();
  const action = useAction();
  const report = useAction();
  const rerunAction = useAction();
  const [rerun, setRerun] = useState<Run | null>(null);
  const list = readRunList(params, crossPlatform);
  const search = list.query.trim();
  const status = list.status;
  const batch = list.batch.trim();
  const offset = list.offset;
  const size = list.size;
  const cacheKey = `${offset}|${status}|${search}|${batch}|${size}`;
  const [loadedPage, setLoadedPage] = useState<{ key: string; page: RunPage } | null>(() => {
    const cached = runPageCache.get(cacheKey);
    return cached ? { key: cacheKey, page: cached } : null;
  });
  const [loadingKey, setLoadingKey] = useState('');
  const [error, setError] = useState('');
  const display = resolveRunPageDisplay(loadedPage, cacheKey, loadingKey);
  const page = display.page;
  const updating = !!page && (display.loading || (display.stale && !error));
  const [reload, setReload] = useState(0);
  const [query, setQuery] = useState(list.query);
  const [batchFilter, setBatchFilter] = useState(list.batch);
  const [refreshing, setRefreshing] = useState(false);
  useEffect(() => {
    setQuery(list.query);
  }, [list.query]);
  useEffect(() => {
    setBatchFilter(list.batch);
  }, [list.batch]);
  useEffect(() => {
    const timer = setTimeout(() => {
      if (query !== list.query || batchFilter !== list.batch) writeList({ query, batch: batchFilter, offset: 0 });
    }, 350);
    return () => clearTimeout(timer);
  }, [query, batchFilter, list.query, list.batch, status, size, setParams]);
  function writeList(next: { query?: string; status?: string; batch?: string; offset?: number; size?: number }) {
    const searchParams = new URLSearchParams(
      runListSearch({
        query: next.query ?? list.query,
        status: next.status ?? status,
        batch: next.batch ?? list.batch,
        offset: next.offset ?? 0,
        size: next.size ?? size,
      }).replace(/^\?/, ''),
    );
    const sel = params.get('sel');
    if (sel) searchParams.set('sel', sel);
    // 保留跨平台上下文参数：切换状态 / 分页 / 搜索不应丢掉 deep link 的 traceId 与 runId。
    for (const key of ['traceId', 'runId'] as const) {
      const value = (params.get(key) || crossPlatform[key] || '').trim();
      if (value) searchParams.set(key, value);
    }
    setParams(searchParams, { replace: true });
  }
  const clearContext = () => {
    clearCrossPlatform();
    setBatchFilter('');
    const next = new URLSearchParams(params);
    for (const key of CROSS_PLATFORM_FIELDS) next.delete(key);
    setParams(next, { replace: true });
  };
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let hadActive = data.runCounts.active > 0;
    setError('');
    setLoadingKey(cacheKey);
    async function load() {
      try {
        const params = new URLSearchParams({ limit: String(size), offset: String(offset) });
        if (search) params.set('q', search);
        if (status) params.set('status', status);
        if (batch) params.set('batch', batch);
        const next = await api<RunPage>(`/runs?${params}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (next.total > 0 && offset >= next.total) {
          writeList({ offset: Math.floor((next.total - 1) / size) * size });
          return;
        }
        setLoadedPage({ key: cacheKey, page: next });
        setError('');
        runPageCache.set(cacheKey, next);
        if (runPageCache.size > 12) runPageCache.delete(runPageCache.keys().next().value as string);
        const active = next.activeTotal > 0;
        if (hadActive && !active) void refresh();
        hadActive = active;
        if (active) timer = setTimeout(load, 1000);
      } catch (e) {
        if (!controller.signal.aborted) setError(errorMessage(e));
      } finally {
        if (!controller.signal.aborted) {
          setRefreshing(false);
          setLoadingKey((key) => (key === cacheKey ? '' : key));
        }
      }
    }
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [reload, refresh, offset, status, search, batch, size]);
  const pageCount = Math.max(1, Math.ceil((page?.total ?? 0) / size));
  return (
    <>
      <PageHeader
        eyebrow="执行历史"
        title="执行记录"
        description="每次回归的进度和结果都在这里。点开任务可查看每条用例的断言、响应与日志，并下载 HTML / JSON / MD 报告。"
        actions={
          <>
            <Button
              busy={refreshing}
              onClick={() => {
                setRefreshing(true);
                setReload((n) => n + 1);
              }}
            >
              <RefreshCw size={14} />
              刷新
            </Button>
            <Link className="btn primary" to="/regression">
              <Play size={14} />
              发起回归
            </Link>
          </>
        }
      />
      <div className="stack">
        <Alert
          action={
            <Button variant="small" onClick={() => setReload((n) => n + 1)}>
              重试
            </Button>
          }
        >
          {error && `${page ? '同步中断，显示最后收到的数据：' : ''}${error}`}
        </Alert>
        <Alert>{action.error || report.error || rerunAction.error}</Alert>
        {hasCrossPlatformContext(crossPlatform) && (
          <section className="cross-platform-context" aria-label="跨平台上下文">
            <div className="inline text-sm">
              <strong>跨平台上下文</strong>
              {crossPlatform.batch && (
                <span>
                  批次 <code className="mono">{crossPlatform.batch}</code>
                </span>
              )}
              {crossPlatform.traceId && (
                <span>
                  Trace <code className="mono">{crossPlatform.traceId}</code>
                </span>
              )}
              {crossPlatform.runId && (
                <span>
                  运行 <code className="mono">{crossPlatform.runId}</code>
                </span>
              )}
            </div>
            <div className="inline">
              <CrossPlatformLinks params={crossPlatform} compact />
              <Button variant="ghost small" onClick={clearContext}>
                清除上下文
              </Button>
            </div>
          </section>
        )}
        <div className="toolbar">
          <TextField label="搜索任务" value={query} onChange={setQuery} placeholder="任务名称、ID 或批次号" />
          <TextField
            label="批次筛选"
            value={batchFilter}
            onChange={(value) => {
              setBatchFilter(value);
              if (value.trim() !== crossPlatform.batch) updateCrossPlatform({ batch: value });
            }}
            placeholder="精确匹配批次号"
          />
          <SelectField
            label="执行状态"
            value={status}
            onChange={(value) => writeList({ status: value, offset: 0 })}
            options={[
              { id: 'queued', name: '排队中' },
              { id: 'running', name: '执行中' },
              { id: 'passed', name: '通过' },
              { id: 'failed', name: '失败' },
              { id: 'error', name: '错误' },
              { id: 'cancelled', name: '已取消' },
            ]}
            placeholder="全部状态"
          />
          <div className="chips" role="group" aria-label="状态快捷筛选">
            <button
              type="button"
              className={`chip ${status === 'failed' ? 'active' : ''}`}
              aria-pressed={status === 'failed'}
              onClick={() => writeList({ status: status === 'failed' ? '' : 'failed', offset: 0 })}
            >
              仅看失败
            </button>
            <button
              type="button"
              className={`chip ${status === 'running' ? 'active' : ''}`}
              aria-pressed={status === 'running'}
              onClick={() => writeList({ status: status === 'running' ? '' : 'running', offset: 0 })}
            >
              进行中
            </button>
          </div>
        </div>
        <div className="md-columns">
          <div className="md-main">
            <Panel
              className="runs-panel"
              title={`回归任务${page ? ` · ${page.total}` : ''}`}
              extra={
                updating ? (
                  <span className="panel-status" role="status" aria-live="polite">
                    <LoaderCircle className="spin" size={14} />
                    {display.stale ? '正在加载筛选结果…' : '正在更新…'}
                  </span>
                ) : undefined
              }
              padded={false}
            >
              {updating && (
                <div className="runs-progress" aria-hidden="true">
                  <span />
                </div>
              )}
              {!page && !error ? (
                <Loading />
              ) : !page ? (
                <Empty title="无法加载执行记录" description="请求失败不代表没有执行历史。请使用上方重试按钮重新获取。" />
              ) : page.items.length ? (
                <RunTable
                  runs={page.items}
                  busy={updating}
                  selectedId={selectedId}
                  onSelect={(r) => select(r.id === selectedId ? null : r.id)}
                  onRerun={(r) =>
                    void rerunAction.act(async () => {
                      setRerun(await api<Run>(`/runs/${encodeURIComponent(r.id)}`));
                    })
                  }
                  onReport={(r) => void report.act(() => downloadReport(r.id, 'html'))}
                  onCancel={(r) =>
                    void action.act(async () => {
                      await mutate<Run>(`/runs/${encodeURIComponent(r.id)}/cancel`);
                      notify('执行已取消');
                      setReload((n) => n + 1);
                    })
                  }
                />
              ) : (
                <Empty
                  title={search || status || batch || offset ? '没有匹配的任务' : '尚未执行回归'}
                  description={
                    search || status || batch ? '请调整搜索条件、批次或清除状态筛选。' : '创建真实任务后，执行记录会出现在这里。不展示模拟历史。'
                  }
                  action={
                    search || status || batch || offset ? (
                      <Button
                        onClick={() => {
                          setQuery('');
                          setBatchFilter('');
                          updateCrossPlatform({ batch: '' });
                          writeList({ query: '', status: '', batch: '', offset: 0 });
                        }}
                      >
                        清除筛选
                      </Button>
                    ) : (
                      <Link className="btn primary" to="/regression">
                        发起回归
                      </Link>
                    )
                  }
                />
              )}
            </Panel>
            {page && (
              <nav className="inline" aria-label="执行记录分页">
                <Button disabled={offset === 0} onClick={() => writeList({ offset: Math.max(0, offset - size) })}>
                  上一页
                </Button>
                <span className="muted text-sm">
                  第 {Math.floor(offset / size) + 1} / {pageCount} 页 · 共 {page.total} 条
                </span>
                <Button disabled={offset + size >= page.total} onClick={() => writeList({ offset: offset + size })}>
                  下一页
                </Button>
                <SelectField
                  label="跳至页"
                  value={String(Math.floor(offset / size) + 1)}
                  onChange={(v) => writeList({ offset: (Number(v) - 1) * size })}
                  options={Array.from({ length: pageCount }, (_, i) => ({ id: String(i + 1), name: `第 ${i + 1} 页` }))}
                />
                <SelectField
                  label="每页条数"
                  value={String(size)}
                  onChange={(v) => writeList({ offset: 0, size: Number(v) })}
                  options={RUN_PAGE_SIZES.map((n) => ({ id: String(n), name: `${n} 条 / 页` }))}
                />
              </nav>
            )}
          </div>
          <DetailSide
            open={!!selectedId}
            onClose={() => select(null)}
            title={page?.items.find((r) => r.id === selectedId)?.name || '执行详情'}
            idle={
              <>
                <Panel title="执行概览">
                  <RailFacts
                    items={[
                      ['历史任务', page?.total ?? data.runCounts.total],
                      ['进行中', data.runCounts.active],
                      ['本页失败', page ? page.items.filter((r) => r.status === 'failed' || r.status === 'error').length : '…'],
                      ['每页条数', size],
                    ]}
                  />
                </Panel>
                <Panel title="选中一条看详情" className="grow">
                  <div className="stack">
                    <p className="muted text-sm">
                      点击任务行：右侧给出状态、失败概览与报告 / 重跑动作，不再跳整页；完整断言与请求 / 响应对照仍在报告页。
                    </p>
                    <p className="muted text-sm">窄屏（≤1100）时详情改为侧滑抽屉。</p>
                    <Link className="btn small" to="/regression">
                      <Play size={13} />
                      发起回归
                    </Link>
                  </div>
                </Panel>
              </>
            }
          >
            {selectedId && (
              <RunSide
                runId={selectedId}
                onRerun={(r) => setRerun(r)}
                onReport={(id) => void report.act(() => downloadReport(id, 'html'))}
                onCancel={(id) =>
                  void action.act(async () => {
                    await mutate<Run>(`/runs/${encodeURIComponent(id)}/cancel`);
                    notify('执行已取消');
                    setReload((n) => n + 1);
                  })
                }
              />
            )}
          </DetailSide>
        </div>
      </div>
      {rerun && (
        <QuickRun
          initial={{
            name: `${rerun.name} · 重跑`,
            changeId: rerun.changeId,
            environmentId: rerun.environmentId,
            caseIds: rerun.caseIds,
            scenarioIds: rerun.scenarioIds,
          }}
          onClose={() => setRerun(null)}
        />
      )}
    </>
  );
}
function RunSide({
  runId,
  onRerun,
  onReport,
  onCancel,
}: {
  runId: string;
  onRerun: (run: Run) => void;
  onReport: (id: string) => void;
  onCancel: (id: string) => void;
}) {
  const data = useData();
  const { crossPlatform } = useStore();
  const [run, setRun] = useState<Run | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [tick, setTick] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setState('loading');
    setError('');
    api<Run>(`/runs/${encodeURIComponent(runId)}`, { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted) {
          setRun(next);
          setState('ready');
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          setError(errorMessage(e));
          setState('error');
        }
      });
    return () => controller.abort();
  }, [runId, tick]);
  if (state === 'error')
    return (
      <Panel title="执行详情">
        <div className="stack">
          <Alert>无法加载该任务：{error}</Alert>
          <Button variant="small" onClick={() => setTick((n) => n + 1)}>
            重试
          </Button>
        </div>
      </Panel>
    );
  if (!run)
    return (
      <Panel title="执行详情">
        <Loading text="正在读取任务概要…" />
      </Panel>
    );
  const active = isActive(run.status);
  const failures = run.results.filter((r) => r.status !== 'passed');
  const change = run.changeId ? data.changes.find((c) => c.id === run.changeId) : undefined;
  return (
    <>
      <Panel title="常用动作">
        <div className="stack">
          <Link className="btn primary" to={`/runs/${run.id}`}>
            <CheckCircle2 size={14} />
            查看完整报告
          </Link>
          <Button disabled={active} title={active ? '任务结束后可下载报告' : '下载 HTML 报告'} onClick={() => onReport(run.id)}>
            <Download size={14} />
            下载 HTML 报告
          </Button>
          <div className="inline">
            <Button variant="ghost small" title="按最新配置重跑" onClick={() => onRerun(run)}>
              <RotateCw size={13} />
              重跑
            </Button>
            {active && (
              <Button variant="ghost small" title="取消执行" onClick={() => onCancel(run.id)}>
                <Square size={13} />
                取消
              </Button>
            )}
            <CopyButton text={run.id} label="复制 ID" />
          </div>
          <CrossPlatformLinks params={crossPlatformParamsForRun(run, crossPlatform)} compact />
        </div>
      </Panel>
      <Panel title="任务概要">
        <RailFacts
          items={[
            ['状态', <Badge value={run.status} />],
            ['结果', `${run.stats.passed} / ${run.stats.total} 通过`],
            ['失败 / 阻塞 / 跳过', `${run.stats.failed} / ${run.stats.blocked} / ${run.stats.skipped || 0}`],
            ['耗时', durationLabel(run.startedAt, run.finishedAt) || '—'],
            ['环境', data.environments.find((e) => e.id === run.environmentId)?.name || '环境已删除'],
            ['批次号', run.batchNo || '未指定'],
            ['运行 ID', <span className="mono">{run.id}</span>],
            ['创建时间', <span title={formatDate(run.createdAt)}>{relativeTime(run.createdAt)}</span>],
            ['关联变更', change ? <Link to={`/changes?sel=${change.id}`}>{change.title}</Link> : <span className="muted">未关联</span>],
          ]}
        />
      </Panel>
      <Panel title={failures.length ? `失败概览 · ${failures.length}` : '失败概览'} className="grow">
        {failures.length ? (
          <div className="stack">
            {failures.slice(0, 6).map((r) => (
              <div className="coverage-item" key={r.id}>
                <span className="cell-clip" title={r.name}>
                  {r.name}
                </span>
                <Badge value={r.status} />
              </div>
            ))}
            {failures.length > 6 && <span className="muted text-sm">其余 {failures.length - 6} 条见完整报告</span>}
            <Link className="btn small" to={`/runs/${run.id}`}>
              定位失败与请求 / 响应对照
            </Link>
          </div>
        ) : (
          <p className="muted text-sm">
            {active ? '任务仍在执行，结束后这里汇总未通过项。' : '全部执行项通过；完整报告含每条断言与请求 / 响应快照。'}
          </p>
        )}
      </Panel>
      <AttributionPanel run={run} />
    </>
  );
}
/** 失败归因面板：把本批失败收敛为少数事件，环境类失败标记「疑似环境」，支持事件级批量重跑。 */
function AttributionPanel({ run }: { run: Run }) {
  const { mutate, notify } = useStore();
  const [tick, setTick] = useState(0);
  const [payload, setPayload] = useState<AttributionPayload | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const active = isActive(run.status);
  const failed = (run.stats?.failed || 0) > 0;
  useEffect(() => {
    if (active || !failed) return;
    const controller = new AbortController();
    setState('loading');
    setError('');
    api<AttributionPayload>(`/runs/${encodeURIComponent(run.id)}/attribution`, { signal: controller.signal })
      .then((next) => {
        if (!controller.signal.aborted) {
          setPayload(next);
          setState('ready');
        }
      })
      .catch((e) => {
        if (!controller.signal.aborted) {
          setError(errorMessage(e));
          setState('error');
        }
      });
    return () => controller.abort();
  }, [run.id, active, failed, tick]);
  if (active || !failed) return null;
  const rerunEvent = (event: AttributionEvent) => {
    setBusy(true);
    void mutate<Run>(`/runs/${encodeURIComponent(run.id)}/retry`, { resultIds: event.items.map((item) => item.resultId) })
      .then(() => notify(`已按事件创建重跑任务：${event.title}（${event.count} 条）`))
      .catch((e) => notify(errorMessage(e), 'error'))
      .finally(() => setBusy(false));
  };
  return (
    <Panel title={payload ? `失败归因 · ${payload.summary.eventCount} 个事件` : '失败归因'}>
      {state === 'error' && (
        <div className="stack">
          <Alert>无法生成失败归因：{error}</Alert>
          <Button variant="small" onClick={() => setTick((n) => n + 1)}>
            重试
          </Button>
        </div>
      )}
      {state === 'loading' && <Loading text="正在聚类失败原因…" />}
      {state === 'ready' && payload && (
        <div className="stack">
          <p className="muted text-sm">
            {payload.summary.failedCount} 条失败收敛为 {payload.summary.eventCount} 个事件；
            {payload.summary.environmentEventCount > 0
              ? `其中 ${payload.summary.environmentEventCount} 个疑似环境问题（连接超时 / DNS / 5xx 等），不计入用例稳定性翻转。`
              : '未发现环境类失败特征。'}
          </p>
          {payload.events.map((event) => (
            <div className="stack" key={event.id}>
              <div className="coverage-item">
                <span className="cell-clip" title={`${event.signaturePath} · ${event.signatureMessage}`}>
                  {event.title}
                </span>
                <Badge value={event.suspectedEnvironment ? 'error' : 'failed'}>
                  {event.suspectedEnvironment ? '疑似环境' : '业务失败'}
                </Badge>
              </div>
              <ul className="muted text-sm">
                {event.items.map((item, index) => (
                  <li key={`${item.resultId}-${item.stepId || index}`} title={item.message}>
                    {item.name}
                  </li>
                ))}
              </ul>
              <div className="inline">
                <Button variant="small" disabled={busy} title="只重跑该事件内的失败项" onClick={() => rerunEvent(event)}>
                  <RotateCw size={13} />
                  重跑该事件（{event.count} 条）
                </Button>
                {event.suspectedEnvironment && event.envReasons.length > 0 && (
                  <span className="muted text-sm">特征：{event.envReasons.join('、')}</span>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}
function ResultTabs({ result }: { result: Result }) {
  const [tab, setTab] = useState<'assert' | 'response' | 'logs'>('assert');
  const id = useId();
  const assertions = [...(result.assertions || [])].sort((a, b) => Number(a.passed) - Number(b.passed));
  const tabs: { id: 'assert' | 'response' | 'logs'; label: string }[] = [{ id: 'assert', label: `断言 · ${assertions.length}` }];
  if (result.response) tabs.push({ id: 'response', label: `请求 / 响应 · HTTP ${result.response.status}` });
  if (result.logs?.length) tabs.push({ id: 'logs', label: `日志 · ${result.logs.length}` });
  const activeTab = tabs.some((t) => t.id === tab) ? tab : 'assert';
  return (
    <>
      <div className="result-tabs" role="tablist" aria-label="结果详情">
        {tabs.map((t, index) => (
          <button
            key={t.id}
            id={`${id}-tab-${t.id}`}
            type="button"
            role="tab"
            aria-selected={activeTab === t.id}
            aria-controls={`${id}-panel-${t.id}`}
            tabIndex={activeTab === t.id ? 0 : -1}
            className="result-tab"
            onClick={() => setTab(t.id)}
            onKeyDown={(e) => {
              const next =
                e.key === 'Home'
                  ? 0
                  : e.key === 'End'
                    ? tabs.length - 1
                    : e.key === 'ArrowRight'
                      ? (index + 1) % tabs.length
                      : e.key === 'ArrowLeft'
                        ? (index - 1 + tabs.length) % tabs.length
                        : -1;
              if (next < 0) return;
              e.preventDefault();
              setTab(tabs[next].id);
              document.getElementById(`${id}-tab-${tabs[next].id}`)?.focus();
            }}
          >
            {t.label}
          </button>
        ))}
      </div>
      {tabs.map((t) => (
        <div
          key={t.id}
          id={`${id}-panel-${t.id}`}
          role="tabpanel"
          aria-labelledby={`${id}-tab-${t.id}`}
          hidden={activeTab !== t.id}
          tabIndex={0}
        >
          {t.id === 'assert' && (
            <>
              <h3>断言结果 · {assertions.length}</h3>
              {result.poll && (
                <p className="muted text-sm">
                  轮询执行：时间窗 {result.poll.maxSeconds} 秒 · 间隔 {result.poll.intervalSeconds} 秒 · 共发起{' '}
                  {result.poll.attempts} 次请求。
                </p>
              )}
              {assertions.length ? (
                assertions.map((a, i) => (
                  <div className="assertion" key={i}>
                    {a.passed ? <CheckCircle2 size={15} className="text-success" /> : <XCircle size={15} className="text-danger" />}
                    <div>
                      {assertionLabel(a.name)}
                      <AssertionDetail assertion={a} />
                    </div>
                  </div>
                ))
              ) : (
                <p className="muted text-sm">执行器未返回断言结果。</p>
              )}
            </>
          )}
          {t.id === 'response' && result.response && (
            <div className="compare-grid">
              <div className="compare-col">
                <div className="copy-row">
                  <span className="compare-label">
                    发出的请求
                    {result.request?.method && <Badge>{result.request.method}</Badge>}
                  </span>
                </div>
                {result.request ? (
                  <>
                    <p className="text-sm mono wrap">{result.request.url}</p>
                    {Object.keys(result.request.headers || {}).length > 0 && (
                      <details className="details">
                        <summary className="text-sm">请求头 · {Object.keys(result.request.headers).length} 项（密钥已脱敏）</summary>
                        <div className="details-content">
                          <Code value={result.request.headers} />
                        </div>
                      </details>
                    )}
                    {result.request.body ? (
                      <>
                        <span className="compare-label">请求体</span>
                        <Code value={result.request.body} />
                      </>
                    ) : (
                      <p className="muted text-sm">无请求体。</p>
                    )}
                  </>
                ) : (
                  <p className="muted text-sm">该结果未记录请求快照（历史任务或旧执行器）。可在用例详情查看请求定义并复制 curl。</p>
                )}
              </div>
              <div className="compare-col">
                <div className="copy-row">
                  <span className="compare-label">
                    收到的响应
                    <Badge>HTTP {result.response.status}</Badge>
                  </span>
                  <CopyButton
                    small
                    label="复制响应"
                    text={typeof result.response.body === 'string' ? result.response.body : JSON.stringify(result.response.body, null, 2)}
                  />
                </div>
                {result.response.headers && Object.keys(result.response.headers).length > 0 && (
                  <details className="details">
                    <summary className="text-sm">响应头 · {Object.keys(result.response.headers).length} 项</summary>
                    <div className="details-content">
                      <Code value={result.response.headers} />
                    </div>
                  </details>
                )}
                <Code value={result.response.body} />
              </div>
            </div>
          )}
          {t.id === 'logs' && <Code value={result.logs.join('\n')} />}
        </div>
      ))}
    </>
  );
}
interface ResultTarget {
  resultId: string;
  stepId?: string | null;
  sequence: number;
}
const resultElementId = (resultId: string, stepId?: string | null) =>
  `result-${encodeURIComponent(JSON.stringify([resultId, stepId || null]))}`;
function revealElement(elementId: string) {
  const element = document.getElementById(elementId);
  element?.querySelector('summary')?.focus({ preventScroll: true });
  element?.scrollIntoView({ block: 'start', behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
}
function revealResult(resultId: string, stepId?: string | null) {
  revealElement(resultElementId(resultId, stepId));
}
function firstFailure(results: Result[]): { result: Result; resultId: string; stepId?: string } | undefined {
  for (const result of results) {
    const step = result.steps?.find((s) => s.status === 'failed' || s.status === 'error');
    if (step) return { result: step, resultId: result.id, stepId: step.id };
    if (result.status === 'failed' || result.status === 'error') return { result, resultId: result.id };
  }
}
const badStatus = (s: string) => s === 'failed' || s === 'error' || s === 'blocked';
function ResultView({
  result,
  rid,
  open,
  onToggleOpen,
  rootId = rid,
  target,
  skeletonCaseIds = new Set<string>(),
}: {
  result: Result;
  rid: string;
  open: boolean;
  onToggleOpen: (id: string, open: boolean) => void;
  rootId?: string;
  target?: ResultTarget | null;
  skeletonCaseIds?: Set<string>;
}) {
  const steps = result.steps || [];
  const stepIds = steps.map((s, i) => s.id || `${rid}-s${i}`);
  const assertions = result.assertions || [];
  const passedCount = assertions.filter((a) => a.passed).length;
  const hint = resultHint(result);
  // 失败摘要人话化：把断言失败翻译成哪类问题、哪个字段、期望与实际；契约漂移仍以漂移诊断为主。
  const plainSummary = result.status === 'failed' && !result.contractHint ? plainFailureSummary(result) : '';
  // 默认全部收起：失败步骤只在用户点击（或从「首个失败」定位）时展开，列表保持可扫。
  const [openStep, setOpenStep] = useState<string | null>(null);
  const toggleStep = (id: string, isOpen: boolean) => setOpenStep((prev) => (isOpen ? id : prev === id ? null : prev));
  useEffect(() => {
    if (target?.resultId === rid && target.stepId && stepIds.includes(target.stepId)) setOpenStep(target.stepId);
  }, [target, rid]);
  const jump = (id: string) => {
    toggleStep(id, true);
    requestAnimationFrame(() => revealResult(rootId, id));
  };
  return (
    <details
      id={resultElementId(rootId, rootId === rid ? null : rid)}
      className="details result-row"
      open={open}
      onToggle={(e) => onToggleOpen(rid, e.currentTarget.open)}
    >
      <summary>
        <Badge value={result.status} />
        <span className="result-name">{result.name}</span>
        {result.caseId && skeletonCaseIds.has(result.caseId) && (
          <span className="result-hint" title="骨架用例不作为验收依据，未计入验收通过率">
            骨架用例 · 不计验收
          </span>
        )}
        {hint && (
          <span className="result-hint" title={hint}>
            {hint}
          </span>
        )}
        <span className="result-meta">
          {assertions.length > 0 && (
            <span className={`meta-assert ${passedCount === assertions.length ? 'ok' : 'bad'}`}>
              {passedCount}/{assertions.length} 断言
            </span>
          )}
          <span>{formatMs(result.durationMs)}</span>
        </span>
      </summary>
      <div className="details-content result-body stack">
        {result.error && <Alert>{displayResultError(result.error)}</Alert>}
        {result.contractHint && <Alert type="warning">{result.contractHint}</Alert>}
        {plainSummary && (
          <p className="text-sm wrap" aria-label="失败摘要">
            <strong>失败摘要：</strong>
            {plainSummary}
          </p>
        )}
        {result.skipReason && <p className="text-sm muted wrap">{result.skipReason}</p>}
        <div className="inline text-sm result-source">
          {result.caseId ? (
            <>
              <span>
                用例 ID <code className="mono">{result.caseId}</code>
              </span>
              <Link to={`/cases/${result.caseId}`}>查看源用例 →</Link>
            </>
          ) : result.scenarioId ? (
            <span>
              场景 ID <code className="mono">{result.scenarioId}</code>
            </span>
          ) : (
            <span>用例 ID 未指定</span>
          )}
        </div>
        {steps.length > 0 ? (
          <>
            {assertions.length > 0 && (
              <div className="assert-chips" aria-label="场景断言汇总">
                {assertions.map((a, i) => (
                  <span
                    key={i}
                    className={`assert-chip ${a.passed ? '' : 'bad'}`}
                    title={
                      (a.message || a.error)
                        ? displayResultError(a.message || a.error || '')
                        : a.expected !== undefined || a.actual !== undefined
                          ? `期望 ${assertionValue(a.expected)} · 实际 ${assertionValue(a.actual)}`
                          : '通过'
                    }
                  >
                    {a.passed ? <CheckCircle2 size={12} /> : <XCircle size={12} />}
                    <span>{assertionLabel(a.name)}</span>
                  </span>
                ))}
              </div>
            )}
            <h3>场景内部步骤</h3>
            <div className="step-jump" role="group" aria-label="场景步骤导航">
              {steps.map((s, i) => (
                <button
                  key={stepIds[i]}
                  type="button"
                  className={`step-jump-item ${s.status}`}
                  aria-pressed={openStep === stepIds[i]}
                  onClick={() => jump(stepIds[i])}
                >
                  <span className="idx">{i + 1}</span>
                  <span className="step-jump-name">{s.name}</span>
                  <span className="step-jump-ms">{formatMs(s.durationMs)}</span>
                </button>
              ))}
            </div>
            <div className="stack result-steps">
              {steps.map((s, i) => (
                <ResultView
                  key={stepIds[i]}
                  result={s}
                  rid={stepIds[i]}
                  rootId={rootId}
                  open={openStep === stepIds[i]}
                  onToggleOpen={toggleStep}
                  skeletonCaseIds={skeletonCaseIds}
                />
              ))}
            </div>
          </>
        ) : (
          <ResultTabs result={result} />
        )}
      </div>
    </details>
  );
}
export function RunDetail() {
  const { id } = useParams();
  const data = useData();
  const { refresh, mutate, notify, crossPlatform } = useStore();
  const navigate = useNavigate();
  const back = useBackToList('/runs');
  const action = useAction();
  const download = useAction();
  const [run, setRun] = useState<Run | null>(null);
  const [error, setError] = useState('');
  const [reload, setReload] = useState(0);
  const [filter, setFilter] = useState('');
  const [rerun, setRerun] = useState(false);
  const [driftRerun, setDriftRerun] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const loadedId = useRef('');
  const [openResult, setOpenResult] = useState<string | null>(null);
  const [retryConfirm, setRetryConfirm] = useState(false);
  const [resultTarget, setResultTarget] = useState<ResultTarget | null>(null);
  const [openCap, setOpenCap] = useState<string | null>(null);
  const [logOpen, setLogOpen] = useState(false);
  const [diff, setDiff] = useState<RunDiff | null>(null);
  const [diffError, setDiffError] = useState('');
  const [diffBusy, setDiffBusy] = useState(false);
  const [drafting, setDrafting] = useState('');
  const [defects, setDefects] = useState<DefectRecord[]>([]);
  const [defectTarget, setDefectTarget] = useState<FailureTriageItem | null>(null);
  // 重试继承原环境快照：预检必须对准快照地址而非当前环境配置（覆盖探测不写环境摘要）。
  // 环境记录已删或快照无地址时跳过预检，仅提示不阻断重试。
  const retrySnapshotBaseUrl = run?.retryEnvironment?.baseUrl || '';
  const retryEnv = data.environments.find((e) => e.id === run?.environmentId);
  const retryPreflight = usePreflight(
    retryEnv,
    retryConfirm && !!retryEnv && !!retrySnapshotBaseUrl,
    retrySnapshotBaseUrl || undefined,
  );
  // 默认不展开任何折叠区；换任务时把上一任务展开的项收起，避免串台。
  const openedRunId = useRef('');
  const firstBadResult = run?.results.find((r) => badStatus(r.status))?.id;
  const firstBadCapability = run?.capabilitySummary?.find((g) => badStatus(g.status));
  const firstBadCapId = firstBadCapability ? firstBadCapability.moduleId || '__unassigned__' : null;
  useEffect(() => {
    const runId = run?.id || '';
    if (openedRunId.current !== runId) {
      openedRunId.current = runId;
      setOpenResult(null);
      setOpenCap(null);
      setLogOpen(false);
    }
  }, [run?.id]);
  const jumpToResult = (resultId?: string, stepId?: string | null) => {
    if (!resultId) return;
    setFilter('');
    setOpenResult(resultId);
    setResultTarget((prev) => ({ resultId, stepId, sequence: (prev?.sequence ?? 0) + 1 }));
  };
  const jumpToCapability = () => {
    if (!firstBadCapId) return;
    setOpenCap(firstBadCapId);
    requestAnimationFrame(() => revealElement(`capability-${firstBadCapId}`));
  };
  const showLogs = () => {
    setLogOpen(true);
    requestAnimationFrame(() => revealElement('run-log'));
  };
  // 折叠区首次展开才拉取差异，避免给每个任务详情增加默认请求。
  const loadDiff = async () => {
    if (!run || diff || diffBusy) return;
    setDiffBusy(true);
    setDiffError('');
    try {
      setDiff(await api<RunDiff>(`/runs/${run.id}/diff`));
    } catch (e) {
      setDiffError(errorMessage(e));
    } finally {
      setDiffBusy(false);
    }
  };
  useEffect(() => {
    if (!resultTarget) return;
    const frame = requestAnimationFrame(() => revealResult(resultTarget.resultId, resultTarget.stepId));
    return () => cancelAnimationFrame(frame);
  }, [resultTarget]);
  useEffect(() => {
    setRetryConfirm(false);
    setResultTarget(null);
    setFilter('');
    setDiff(null);
    setDiffError('');
    setDriftRerun(false);
  }, [id]);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    let wasActive = isActive(data.runs.find((r) => r.id === id)?.status || '');
    if (loadedId.current !== id) {
      setRun(null);
      loadedId.current = id || '';
    }
    setError('');
    async function load() {
      try {
        const next = await api<Run>(`/runs/${encodeURIComponent(id || '')}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setRun(next);
        setError('');
        if (wasActive && !isActive(next.status)) void refresh();
        wasActive = isActive(next.status);
        if (wasActive) timer = setTimeout(load, 1000);
      } catch (e) {
        if (!controller.signal.aborted) setError(errorMessage(e));
      } finally {
        if (!controller.signal.aborted) setRefreshing(false);
      }
    }
    void load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [id, reload, refresh]);
  useEffect(() => {
    const runId = run?.id;
    if (!runId) return;
    let active = true;
    api<{ items: DefectRecord[] }>(`/defects?runId=${encodeURIComponent(runId)}`)
      .then((next) => {
        if (active) setDefects(next.items || []);
      })
      .catch(() => {
        if (active) setDefects([]);
      });
    return () => {
      active = false;
    };
  }, [run?.id]);
  if (!run)
    return error ? (
      <div className="stack">
        <Alert
          action={
            <Button variant="small" onClick={() => setReload((n) => n + 1)}>
              重试
            </Button>
          }
        >
          {error}
        </Alert>
        <Button onClick={back}>返回执行记录</Button>
      </div>
    ) : (
      <Loading text="正在获取执行详情…" />
    );
  const active = isActive(run.status);
  const results = run.results.filter((r) => !filter || r.status === filter);
  const skeletonCaseIds = new Set(run.acceptanceStats?.skeletonCaseIds || []);
  const total = Math.max(1, run.stats.total);
  const duration = durationLabel(run.startedAt, run.finishedAt);
  const change = run.changeId ? data.changes.find((c) => c.id === run.changeId) : undefined;
  const runEnv = data.environments.find((e) => e.id === run.environmentId);
  const failure = firstFailure(run.results);
  const triage = triageFailures(run.results, run);
  const runId = run.id;
  // 从历史失败样本生成用例草稿：请求复用源用例，断言取自该次响应并入待校准清单。
  async function draftFromFailure(item: { resultId: string; stepId?: string }) {
    const key = item.resultId + (item.stepId || '');
    if (drafting) return;
    setDrafting(key);
    try {
      const created = await mutate<{ id: string; title: string }>('/cases/drafts/from-failure', {
        runId,
        resultId: item.resultId,
        ...(item.stepId ? { stepId: item.stepId } : {}),
      });
      notify(`已生成用例草稿「${created.title}」，可在用例库筛选「待校准」查看并校准`);
    } catch (e) {
      notify(errorMessage(e), 'error');
    } finally {
      setDrafting('');
    }
  }
  const defectFor = (item: { resultId: string; stepId?: string }) =>
    defects.find((defect) => defect.resultId === item.resultId && (defect.stepId || '') === (item.stepId || ''));
  function defectCreated(defect: DefectRecord) {
    setDefects((previous) => [defect, ...previous.filter((entry) => entry.id !== defect.id)]);
    setDefectTarget(null);
    if (defect.status === 'pushed') {
      notify(`已建缺陷单${defect.externalKey ? ' ' + defect.externalKey : ''}（回执 HTTP ${defect.receipt?.statusCode ?? '—'}）`);
    } else if (defect.status === 'push-failed') {
      notify(`缺陷单已保存，但推送失败：${defect.receipt?.message || '请稍后重推'}`, 'error');
    } else {
      notify('缺陷单已保存到本地；配置推送通道后可重推。');
    }
  }
  const driftCaseIds = [...new Set(triage.drift.map((item) => item.caseId).filter((v): v is string => !!v))];
  const failureReason = failure
    ? displayResultError(
        failure.result.contractHint ||
          failure.result.error ||
          failure.result.assertions?.find((a) => !a.passed)?.error ||
          '执行器未返回具体原因，请查看断言、响应与日志。',
      )
    : '';
  const retryFailed = () =>
    action.act(async () => {
      if (retryPreflight.blocked) return;
      const next = await mutate<Run>(`/runs/${run.id}/retry`);
      setRetryConfirm(false);
      notify(next.id === id ? '已重试失败项' : '已创建重试任务');
      if (next.id === id) {
        setRun(next);
        setReload((n) => n + 1);
      } else navigate(`/runs/${next.id}`);
    });
  return (
    <>
      <div className="toolbar">
        <Button variant="ghost small" onClick={back}>
          <ArrowLeft size={14} />
          返回执行记录
        </Button>
      </div>
      <PageHeader
        eyebrow={`任务 / ${runEnv?.name || '未指定环境'}`}
        title={run.name}
        description={
          active
            ? '真实执行进行中 · 每 1 秒同步一次服务端状态'
            : `任务已结束 · ${relativeTime(run.finishedAt)}${duration ? ` · 耗时 ${duration}` : ''}`
        }
        actions={
          <>
            <CrossPlatformLinks params={crossPlatformParamsForRun(run, crossPlatform)} />
            <Button
              busy={refreshing}
              onClick={() => {
                setRefreshing(true);
                setReload((n) => n + 1);
              }}
            >
              <RefreshCw size={14} />
              刷新
            </Button>
            {active ? (
              <Button
                variant="danger"
                busy={action.busy}
                onClick={() =>
                  void action.act(async () => {
                    const updated = await mutate<Run>(`/runs/${run.id}/cancel`);
                    notify('执行已取消');
                    setRun(updated);
                    setReload((n) => n + 1);
                  })
                }
              >
                <Square size={13} />
                取消执行
              </Button>
            ) : (
              <>
                <Button onClick={() => setRerun(true)} title="沿用范围，读取当前资产和所选环境的最新配置">
                  <RotateCw size={14} />
                  按最新配置重跑
                </Button>
                {canRetry(run) ? (
                  <Button variant="primary" busy={action.busy} onClick={() => setRetryConfirm(true)}>
                    <Play size={14} />
                    按原快照重试失败项
                  </Button>
                ) : (
                  <Link className="btn primary" to="/regression">
                    新建回归
                  </Link>
                )}
              </>
            )}
          </>
        }
      />
      <div className="stack">
        <Alert>{action.error || download.error}</Alert>
        {failure && (
          <Panel title="首个失败 / 错误">
            <div className="stack">
              <strong>{failure.result.name}</strong>
              <p className="text-danger wrap">{failureReason}</p>
              <Button variant="small" onClick={() => jumpToResult(failure.resultId, failure.stepId)}>
                定位失败详情
              </Button>
              <div className="inline">
                {failure.result.caseId && (
                  <Link to={`/cases/${failure.result.caseId}`} className="text-sm">
                    检查并修改源用例
                  </Link>
                )}
                <span className="text-sm muted">
                  修正资产后，选择「按最新配置重跑」验证改动；无需改动资产时，选择「按原快照重试失败项」复现。
                </span>
              </div>
            </div>
          </Panel>
        )}
        {run.status === 'error' && !failure && (
          <Alert
            action={
              <Button variant="small" onClick={showLogs}>
                查看运行日志
              </Button>
            }
          >
            <strong>执行器报错，未返回用例结果</strong>
            <p className="text-sm">
              原因写在运行日志里（{run.logs.length} 条）：先确认是环境地址、鉴权还是请求配置问题，修正后选择「按最新配置重跑」。
            </p>
          </Alert>
        )}
        {!!run.configurationChanges?.length && (
          <Alert type="warning">
            <strong>配置变更提示</strong>
            <ul>
              {run.configurationChanges.map((message, i) => (
                <li key={i}>{message}</li>
              ))}
            </ul>
            <p>最新配置重跑会读取当前资产；原快照重试不受这些改动影响。</p>
          </Alert>
        )}
        <Alert
          action={
            <Button variant="small" onClick={() => setReload((n) => n + 1)}>
              恢复同步
            </Button>
          }
        >
          {error && `状态同步中断，下面显示最后收到的数据：${error}`}
        </Alert>
        <Panel
          title={
            <span className="inline">
              执行摘要 <Badge value={run.status} />
            </span>
          }
        >
          <div className="grid four summary-stats">
            {[
              ['总计（执行项）', run.stats.total],
              ['通过', run.stats.passed],
              ['失败', run.stats.failed],
              ['阻塞', run.stats.blocked],
              ['跳过', run.stats.skipped || 0],
            ].map(([label, value]) => (
              <div key={label}>
                <div className="muted text-sm">{label}</div>
                <div className="stat-number">{value}</div>
              </div>
            ))}
          </div>
          <p className="text-sm muted">每个独立用例或场景计为 1 个执行项；场景内步骤不重复计入总计。</p>
          {run.acceptanceStats && (
            <p className="text-sm">
              验收通过率（不含骨架用例）：<strong>{run.acceptanceStats.passRate === null ? '—' : `${run.acceptanceStats.passRate}%`}</strong>
              {' · '}验收项 {run.acceptanceStats.passed}/{run.acceptanceStats.total}
              {run.acceptanceStats.excluded > 0 && (
                <span className="muted">
                  {' '}
                  · 已排除 {run.acceptanceStats.excluded} 项「断言待校验」骨架用例（不作为验收依据）
                  {run.acceptanceStats.rawTotal > 0 && (
                    <>
                      ，包含骨架的原始通过率为{' '}
                      {run.acceptanceStats.rawPassRate === null ? '—' : `${run.acceptanceStats.rawPassRate}%`}
                    </>
                  )}
                </span>
              )}
            </p>
          )}
          <div
            className="progress"
            aria-label={`总计 ${run.stats.total} 个执行项，通过 ${run.stats.passed}，失败 ${run.stats.failed}，阻塞 ${run.stats.blocked}，跳过 ${run.stats.skipped || 0}`}
          >
            <span style={{ width: `${Math.min(100, (run.stats.passed / total) * 100)}%` }} />
            <span className="failed" style={{ width: `${Math.min(100, (run.stats.failed / total) * 100)}%` }} />
            <span className="blocked" style={{ width: `${Math.min(100, (run.stats.blocked / total) * 100)}%` }} />
          </div>
          <div className="meta-row">
            <span>
              环境 <strong>{runEnv?.name || run.environmentId}</strong>
              {runEnv?.systemId && <Badge>{data.systems.find((s) => s.id === runEnv.systemId)?.name || runEnv.systemId}</Badge>}
            </span>
            <span>变更 {change ? <Link to={`/changes/${run.changeId}`}>{change.title}</Link> : '未关联'}</span>
            {run.probeId && (
              <span>
                来源 <Badge value="running">复跑探测</Badge>
              </span>
            )}
            <span>
              批次 <strong>{run.batchNo || '未指定'}</strong>
            </span>
            <span>
              运行 ID <code className="mono">{run.id}</code>
            </span>
            {crossPlatform.traceId && (
              <span>
                Trace ID <code className="mono">{crossPlatform.traceId}</code>
              </span>
            )}
            <span>
              创建 <span title={formatDate(run.createdAt)}>{relativeTime(run.createdAt)}</span>
            </span>
            <span>
              结束 <span title={formatDate(run.finishedAt)}>{relativeTime(run.finishedAt)}</span>
            </span>
          </div>
        </Panel>
        {!active && (
          <details
            className="details"
            onToggle={(e) => {
              if (e.currentTarget.open) void loadDiff();
            }}
          >
            <summary>回归差异 · 与上一次执行对比</summary>
            <div className="details-content stack">
              {diffBusy && <Loading text="正在计算执行差异…" />}
              {diffError && (
                <Alert
                  action={
                    <Button variant="small" onClick={() => void loadDiff()}>
                      重试
                    </Button>
                  }
                >
                  {diffError}
                </Alert>
              )}
              {diff && !diff.base && <p className="text-sm muted">{diff.note || '没有更早的已完成任务可对比。'}</p>}
              {diff && diff.base && (
                <>
                  <p className="text-sm">{runDiffSummary(diff)}</p>
                  {diff.newlyFailed.length > 0 && (
                    <div className="stack">
                      <strong className="text-danger">新增失败 {diff.newlyFailed.length}</strong>
                      {diff.newlyFailed.map((item) => (
                        <div key={item.caseId} className="stack text-sm">
                          <div className="inline text-sm">
                            <Badge value={item.targetStatus || 'failed'} />
                            <Link to={`/cases/${item.caseId}`}>{item.name}</Link>
                            <span className="muted">
                              {item.baseStatus} → {item.targetStatus}
                            </span>
                            {item.contractHint && (
                              <span className="result-hint" title={item.contractHint}>
                                环境契约切换
                              </span>
                            )}
                            {item.error && !item.contractHint && (
                              <span className="muted wrap" title={item.error}>
                                {displayResultError(item.error)}
                              </span>
                            )}
                          </div>
                          <AssertionChanges changes={item.assertionChanges} />
                        </div>
                      ))}
                    </div>
                  )}
                  {diff.newlyPassed.length > 0 && (
                    <div className="stack">
                      <strong className="text-success">恢复通过 {diff.newlyPassed.length}</strong>
                      {diff.newlyPassed.map((item) => (
                        <div key={item.caseId} className="stack text-sm">
                          <div className="inline text-sm">
                            <Badge value="passed" />
                            <Link to={`/cases/${item.caseId}`}>{item.name}</Link>
                            <span className="muted">
                              {item.baseStatus} → {item.targetStatus}
                            </span>
                          </div>
                          <AssertionChanges changes={item.assertionChanges} />
                        </div>
                      ))}
                    </div>
                  )}
                  {diff.stillFailed.length > 0 && (
                    <div className="stack">
                      <strong className="muted">持续失败 {diff.stillFailed.length}</strong>
                      {diff.stillFailed.map((item) => (
                        <div key={item.caseId} className="stack text-sm">
                          <div className="inline text-sm">
                            <Badge value={item.targetStatus || 'failed'} />
                            <Link to={`/cases/${item.caseId}`}>{item.name}</Link>
                            <span className="muted">
                              {item.baseStatus} → {item.targetStatus}
                            </span>
                          </div>
                          <AssertionChanges changes={item.assertionChanges} />
                        </div>
                      ))}
                    </div>
                  )}
                  {(diff.added.length > 0 || diff.removed.length > 0) && (
                    <p className="text-sm muted">
                      范围变化：新增 {diff.added.length} 条、移除 {diff.removed.length} 条（不计入迁移分类）。
                    </p>
                  )}
                  {diff.newlyFailed.length === 0 && diff.stillFailed.length === 0 && (
                    <p className="text-sm muted">相对基线没有新增或持续失败。</p>
                  )}
                </>
              )}
            </div>
          </details>
        )}
        {run.capabilitySummary && run.capabilitySummary.length > 0 && (
          <Panel
            title={`能力汇总 · ${run.capabilitySummary.length}`}
            extra={
              <span className="inline text-sm">
                <span className="muted">计数单位：叶子用例 / 步骤 · 点击成员定位具体结果</span>
                {firstBadCapId && (
                  <Button variant="small" onClick={jumpToCapability}>
                    定位首个失败能力
                  </Button>
                )}
              </span>
            }
          >
            <div className="stack">
              {run.capabilitySummary.map((group) => {
                const key = group.moduleId || '__unassigned__';
                return (
                  <details
                    key={key}
                    id={`capability-${key}`}
                    className="details capability-row"
                    open={openCap === key}
                    onToggle={(e) => {
                      const isOpen = e.currentTarget.open;
                      setOpenCap((prev) => (isOpen ? key : prev === key ? null : prev));
                    }}
                  >
                    <summary>
                      <Badge value={group.status === 'pending' ? 'queued' : group.status}>
                        {group.status === 'pending' ? '未完成' : undefined}
                      </Badge>
                      <span className="result-name">{group.capability}</span>
                      {group.system && <Badge>{group.system}</Badge>}
                      <span className="result-meta">
                        <span className={`meta-assert ${group.failed || group.blocked ? 'bad' : 'ok'}`}>
                          {group.passed}/{group.total} 通过
                        </span>
                        {group.failed > 0 && <span className="meta-assert bad">{group.failed} 失败</span>}
                        {group.blocked > 0 && <span>{group.blocked} 阻塞</span>}
                        {(group.skipped || 0) > 0 && <span>{group.skipped} 跳过</span>}
                        {group.items.some((item) => item.skeleton) && (
                          <span className="muted" title="标记「断言待校验」的骨架用例不作为验收依据">
                            含骨架用例
                          </span>
                        )}
                      </span>
                    </summary>
                    <div className="details-content stack">
                      {group.items.map((item, i) => (
                        <button
                          key={i}
                          type="button"
                          className="capability-item"
                          title="定位到对应执行结果"
                          disabled={!item.resultId}
                          onClick={() => jumpToResult(item.resultId, item.stepId)}
                        >
                          <Badge value={item.status} />
                          <span className="wrap">{item.name}</span>
                          {item.skeleton && <span className="muted text-sm">骨架 · 不计验收</span>}
                          {item.source && <span className="muted text-sm">{item.source}</span>}
                        </button>
                      ))}
                    </div>
                  </details>
                );
              })}
            </div>
          </Panel>
        )}
        {!active && triage.total > 0 && (
          <Panel
            key={`triage-${run.id}`}
            title={`失败分流 · ${triage.total}`}
            extra={<span className="muted text-sm">按失败性质分流 · 默认收起，展开逐项处理</span>}
          >
            <div className="stack">
              <p className="muted text-sm">{triageSummary(triage)}</p>
              {triage.drift.length > 0 && (
                <details className="details" id="triage-drift">
                  <summary>
                    <Badge value="failed">契约漂移</Badge>
                    <span className="result-name">疑似上游契约变更 · {triage.drift.length} 项</span>
                    <span className="result-meta">
                      <span className="muted">不是业务回归</span>
                    </span>
                  </summary>
                  <div className="details-content stack">
                    <Alert type="warning">
                      这些失败带契约漂移诊断（如链路追踪开关切换），大概率是环境契约变了而不是代码回归。建议先「复跑漂移项」确认现状；仍漂移且确认上游已变更时，去用例库按最近执行建议重新校准断言。复跑只圈选漂移用例（场景步骤按用例单独复跑）。
                    </Alert>
                    <div className="inline text-sm">
                      <Button variant="small" disabled={!driftCaseIds.length} onClick={() => setDriftRerun(true)}>
                        复跑漂移项
                      </Button>
                      {driftCaseIds[0] && <Link to={`/cases/${driftCaseIds[0]}`}>去用例库校准 →</Link>}
                    </div>
                    {triage.drift.map((item, i) => (
                      <div key={i} className="stack" style={{ gap: 2 }}>
                        <div className="inline text-sm">
                          {item.caseId ? <Link to={`/cases/${item.caseId}`}>{item.name}</Link> : <span className="wrap">{item.name}</span>}
                          <Button variant="small" onClick={() => jumpToResult(item.resultId, item.stepId)}>
                            定位结果
                          </Button>
                          {item.repro && <CopyButton small label="复制复现命令" text={item.repro} />}
                        </div>
                        {item.hint && (
                          <span className="result-hint text-sm" title={item.hint}>
                            {item.hint}
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                </details>
              )}
              {triage.business.length > 0 && (
                <details className="details" id="triage-business">
                  <summary>
                    <Badge value="failed" />
                    <span className="result-name">业务断言失败 · {triage.business.length} 项</span>
                    <span className="result-meta">
                      <span className="muted">按真实回归排查</span>
                    </span>
                  </summary>
                  <div className="details-content stack">
                    <p className="muted text-sm">
                      没有契约漂移诊断的失败按真实回归处理：定位断言差异 → 检查本次变更与源用例，修复后重跑验证。
                    </p>
                    {triage.business.map((item, i) => (
                      <div key={i} className="stack" style={{ gap: 2 }}>
                        <div className="inline text-sm">
                          {item.caseId ? <Link to={`/cases/${item.caseId}`}>{item.name}</Link> : <span className="wrap">{item.name}</span>}
                          <Button variant="small" onClick={() => jumpToResult(item.resultId, item.stepId)}>
                            定位结果
                          </Button>
                          <Button
                            variant="small"
                            busy={drafting === item.resultId + (item.stepId || '')}
                            title="复用源用例请求，断言取自本次失败响应并标为待校准，进入用例库待校准清单"
                            onClick={() => void draftFromFailure(item)}
                          >
                            存为用例草稿
                          </Button>
                          <Button
                            variant="small"
                            title="按本次失败生成缺陷单；配置推送通道后推送到 Jira/禅道 并回显外部单号与回执"
                            onClick={() => setDefectTarget(item)}
                          >
                            建缺陷单
                          </Button>
                          {item.repro && <CopyButton small label="复制复现命令" text={item.repro} />}
                        </div>
                        {(item.plain || item.hint) && (
                          <span className="result-hint text-sm" title={item.hint || item.plain}>
                            {item.plain || item.hint}
                          </span>
                        )}
                        {defectFor(item) && (
                          <span className="result-hint text-sm">
                            缺陷单：
                            {defectFor(item)!.externalKey || (defectFor(item)!.status === 'push-failed' ? '已保存 · 推送失败' : '已保存（本地）')}
                            {defectFor(item)!.receipt?.message ? ` · ${defectFor(item)!.receipt!.message}` : ''}
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                </details>
              )}
              {triage.execution.length > 0 && (
                <details className="details" id="triage-execution">
                  <summary>
                    <Badge value="error">执行异常</Badge>
                    <span className="result-name">错误 / 阻塞 · {triage.execution.length} 项</span>
                    <span className="result-meta">
                      <span className="muted">先查环境与日志</span>
                    </span>
                  </summary>
                  <div className="details-content stack">
                    <p className="muted text-sm">
                      连接失败、超时或前置阻塞不代表业务断言失败：先核对环境连通性，再看运行日志定位原因。
                    </p>
                    <div className="inline text-sm">
                      <Button variant="small" onClick={showLogs}>
                        查看运行日志
                      </Button>
                      <Link to="/environments">核对执行环境 →</Link>
                    </div>
                    {triage.execution.map((item, i) => (
                      <div key={i} className="stack" style={{ gap: 2 }}>
                        <div className="inline text-sm">
                          {item.caseId ? <Link to={`/cases/${item.caseId}`}>{item.name}</Link> : <span className="wrap">{item.name}</span>}
                          <Button variant="small" onClick={() => jumpToResult(item.resultId, item.stepId)}>
                            定位结果
                          </Button>
                          {item.repro && <CopyButton small label="复制复现命令" text={item.repro} />}
                        </div>
                        {(item.plain || item.hint) && (
                          <span className="result-hint text-sm" title={item.hint || item.plain}>
                            {item.plain || item.hint}
                          </span>
                        )}
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </div>
          </Panel>
        )}
        <Panel
          title={`执行结果 · ${run.results.length}`}
          extra={
            firstBadResult ? (
              <span className="inline text-sm">
                <span className="muted">默认收起 · 点击某项看断言与响应</span>
                <Button variant="small" onClick={() => jumpToResult(failure?.resultId || firstBadResult, failure?.stepId)}>
                  定位首个失败
                </Button>
              </span>
            ) : (
              <span className="muted text-sm">点击某项看断言与响应</span>
            )
          }
        >
          <div className="stack">
            <div className="chips" role="group" aria-label="结果筛选">
              <button type="button" className={`chip ${filter ? '' : 'active'}`} aria-pressed={!filter} onClick={() => setFilter('')}>
                全部<span className="chip-count">{run.results.length}</span>
              </button>
              {Object.entries(resultCounts(run.results)).map(([s, n]) => (
                <button
                  type="button"
                  key={s}
                  className={`chip ${filter === s ? 'active' : ''}`}
                  aria-pressed={filter === s}
                  onClick={() => setFilter(filter === s ? '' : s)}
                >
                  {statusLabel(s)}
                  <span className="chip-count">{n}</span>
                </button>
              ))}
            </div>
            {results.map((result, i) => {
              const rid = result.id || `r${i}`;
              return (
                <ResultView
                  key={rid}
                  result={result}
                  rid={rid}
                  target={resultTarget}
                  open={openResult === rid}
                  skeletonCaseIds={skeletonCaseIds}
                  onToggleOpen={(id, isOpen) => setOpenResult((prev) => (isOpen ? id : prev === id ? null : prev))}
                />
              );
            })}
            {!results.length && (
              <Empty
                title={filter ? '没有此状态的结果' : active ? '等待执行器返回结果' : '执行器未返回用例结果'}
                description={active ? '页面会自动同步，无需手动刷新。' : '请检查运行日志，了解是否在执行前发生错误。'}
                action={
                  !filter && !active ? (
                    <Button variant="small" onClick={showLogs}>
                      查看运行日志
                    </Button>
                  ) : undefined
                }
              />
            )}
          </div>
        </Panel>
        <div className="detail-columns">
          <details
            id="run-log"
            className="details"
            open={logOpen}
            onToggle={(e) => setLogOpen(e.currentTarget.open)}
          >
            <summary>
              运行日志
              <span className="details-count">{run.logs.length} 条</span>
            </summary>
            <div className="details-content">
              <Code value={run.logs.join('\n') || '执行器尚未写入日志。'} />
            </div>
          </details>
          <div className="rail">
            <Panel title="下载报告">
              <div className="stack">
                <div className="inline">
                  {(['html', 'json', 'md'] as const).map((format) => (
                    <Button
                      key={format}
                      disabled={active}
                      busy={download.busy}
                      onClick={() => void download.act(() => downloadReport(run.id, format))}
                    >
                      <Download size={14} />
                      {format.toUpperCase()}
                    </Button>
                  ))}
                </div>
                <span className="muted text-sm">{active ? '任务结束后可下载最终报告。' : '从服务端下载真实结果报告。'}</span>
              </div>
            </Panel>
            <Panel title="下一步">
              <div className="stack text-sm">
                {failure ? (
                  <>
                    <p className="muted">先定位失败原因，修完再验证：</p>
                    <Button variant="small" onClick={() => jumpToResult(failure.resultId, failure.stepId)}>
                      定位失败详情
                    </Button>
                    {failure.result.caseId && <Link to={`/cases/${failure.result.caseId}`}>检查并修改源用例 →</Link>}
                  </>
                ) : run.status === 'error' ? (
                  <>
                    <p className="muted">执行器报错，先看日志定位原因：</p>
                    <Button variant="small" onClick={showLogs}>
                      查看运行日志
                    </Button>
                  </>
                ) : (
                  <p className="muted">{active ? '执行进行中，结束后这里会给出后续动作。' : '本次没有失败项，可以继续扩大验证范围。'}</p>
                )}
                {change && <Link to={`/changes/${change.id}`}>回到变更「{change.title}」→</Link>}
                <Link to="/environments">核对执行环境配置 →</Link>
                <Link to="/regression">发起新一轮回归 →</Link>
              </div>
            </Panel>
          </div>
        </div>
      </div>
      {retryConfirm && (
        <Modal title="确认按原快照重试" onClose={() => setRetryConfirm(false)} busy={action.busy}>
          <div className="stack">
            <Alert>{action.error}</Alert>
            <p>仅重试原任务的失败 / 错误项；场景失败时会按原场景快照重跑。不会读取源用例的改动，也不会读取源场景的改动。</p>
            <p>继承原任务的环境快照、并发数、重试次数与失败即停设置，不使用当前环境配置或最近一次执行偏好。</p>
            {retryEnv && retrySnapshotBaseUrl ? (
              <>
                <p className="text-sm muted">
                  预检目标（原快照地址）：{retrySnapshotBaseUrl}
                  {retryEnv.baseUrl && retryEnv.baseUrl !== retrySnapshotBaseUrl
                    ? `；当前环境配置为 ${retryEnv.baseUrl}，重试不会使用它`
                    : ''}
                </p>
                <PreflightNotice preflight={retryPreflight} />
              </>
            ) : (
              <Alert type="info">
                {!retryEnv
                  ? '原环境记录已删除，无法预检连通性；重试仍使用原快照地址，请自行确认目标服务可用。'
                  : '原任务没有环境快照地址，跳过连通性预检。'}
              </Alert>
            )}
            <Alert type="warning">仍会访问真实目标并可能产生业务数据。若要验证刚修改的用例或环境，请取消并选择「按最新配置重跑」。</Alert>
          </div>
          <div className="modal-footer">
            <Button disabled={action.busy} onClick={() => setRetryConfirm(false)}>
              取消
            </Button>
            <Button
              variant="primary"
              busy={action.busy}
              disabled={action.busy || retryPreflight.blocked}
              onClick={() => void retryFailed()}
            >
              按原快照重试失败项
            </Button>
          </div>
        </Modal>
      )}
      {defectTarget && (
        <DefectDialog
          runId={run.id}
          runName={run.name}
          batchNo={run.batchNo}
          environmentId={run.environmentId}
          environmentName={runEnv?.name}
          item={defectTarget}
          onClose={() => setDefectTarget(null)}
          onCreated={defectCreated}
        />
      )}
      {rerun && (
        <QuickRun
          initial={{
            name: `${run.name} · 重跑`,
            changeId: run.changeId,
            environmentId: run.environmentId,
            caseIds: run.caseIds,
            scenarioIds: run.scenarioIds,
          }}
          onClose={() => setRerun(false)}
        />
      )}
      {driftRerun && (
        <QuickRun
          initial={{
            name: `${run.name} · 漂移复跑`,
            changeId: run.changeId,
            environmentId: run.environmentId,
            caseIds: driftCaseIds,
            scenarioIds: [],
          }}
          onClose={() => setDriftRerun(false)}
        />
      )}
    </>
  );
}
