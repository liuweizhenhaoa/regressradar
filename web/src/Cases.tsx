import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Copy, Pencil, Play, Plus, Trash2, Upload, Zap } from 'lucide-react';
import { api } from './api';
import { BatchCalibrate, type CalibrationApplied, type CalibrationFailure } from './BatchCalibrate';
import { CalibrationHistory } from './CalibrationHistory';
import { CaseEditor } from './CaseEditor';
import { QuickRun } from './QuickRun';
import {
  automationLabel,
  assertionBrief,
  assertionLabel,
  calibrationBatchBrief,
  overdueCalibrationNotice,
  canExecuteCase,
  errorMessage,
  filterCases,
  formatDate,
  isDynamicVariable,
  isSkeletonCase,
  referencedVariables,
  relativeTime,
  stabilityQuery,
  stabilitySummary,
  stabilityWindowNote,
  stabilityWindows,
  toggleId,
  undoOutcomeText,
  variableSources,
} from './domain';
import { useAction, useData, useStore } from './store';
import {
  Alert,
  Badge,
  Button,
  Code,
  CopyButton,
  DeleteButton,
  DetailSide,
  Empty,
  Modal,
  PageHeader,
  Panel,
  RailFacts,
  SelectField,
  TextField,
  options,
  useBackToList,
  useSelection,
} from './ui';
import type { CalibrationBatch, CalibrationUndoResult, CaseAttention, CaseRevision, CaseStability, CaseStabilityMeta, TestCase } from './types';
type LastRun = { runId: string; runName: string; status: string; at: string };
export function CasesPage() {
  const data = useData();
  const { notify, mutate } = useStore();
  const bulk = useAction();
  const [params, setParams] = useSearchParams();
  const [editing, setEditing] = useState<TestCase | 'new' | null>(null);
  const [quick, setQuick] = useState<TestCase | null>(null);
  const [cloning, setCloning] = useState('');
  // 复制 / 批量删除的失败必须常驻可读，不能只靠一闪而过的 toast。
  const [cloneError, setCloneError] = useState<{ item: TestCase; message: string } | null>(null);
  const [bulkResult, setBulkResult] = useState<{ summary: string; failed: { title: string; reason: string }[] } | null>(null);
  // 批量校准：入口按当前筛选内骨架用例开弹窗；应用结果常驻可读。
  // 撤销走落库记录（刷新后仍可用）：只允许撤销最近一次，保留最近 20 条；冲突项跳过不覆盖。
  const [batchCalibrate, setBatchCalibrate] = useState(false);
  const [calibrationResult, setCalibrationResult] = useState<{
    summary: string;
    failed: CalibrationFailure[];
    recordError?: string;
  } | null>(null);
  const [latestBatch, setLatestBatch] = useState<CalibrationBatch | null>(null);
  // 校准记录回看：最近 20 条批量校准（含已撤销）全量保留，供弹窗按时间倒序查看前后断言差异。
  const [calibrationBatches, setCalibrationBatches] = useState<CalibrationBatch[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  // 责任人视角待办：超过 14 天仍未校准的骨架用例（过期待校准提醒）。
  const [attention, setAttention] = useState<CaseAttention | null>(null);
  useEffect(() => {
    let active = true;
    api<CaseAttention>('/cases/attention')
      .then((payload) => {
        if (active) setAttention(payload);
      })
      .catch(() => {
        if (active) setAttention(null);
      });
    return () => {
      active = false;
    };
  }, [data]);
  const [undoReport, setUndoReport] = useState<CalibrationUndoResult | null>(null);
  const [undoing, setUndoing] = useState(false);
  const noticeRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!cloneError && !bulkResult && !calibrationResult && !undoReport) return;
    noticeRef.current?.focus();
    noticeRef.current?.scrollIntoView({ block: 'center' });
  }, [cloneError, bulkResult, calibrationResult, undoReport]);
  // 每次全局刷新后取最近一次校准记录：应用/撤销/刷新页面都能恢复正确的撤销入口。
  // 用列表端点而非 latest：空库返回 []，避免预期内 404 污染控制台。
  useEffect(() => {
    let active = true;
    api<CalibrationBatch[]>('/calibration-batches')
      .then((batches) => {
        if (!active) return;
        setCalibrationBatches(batches);
        const latest = batches[0];
        setLatestBatch(latest && latest.status === 'active' ? latest : null);
      })
      .catch(() => {
        if (active) {
          setLatestBatch(null);
          setCalibrationBatches([]);
        }
      });
    return () => {
      active = false;
    };
  }, [data]);
  function cloneCase(item: TestCase) {
    if (cloning) return;
    setCloning(item.id);
    setCloneError(null);
    void (async () => {
      try {
        const copy = await mutate<TestCase>(`/cases/${encodeURIComponent(item.id)}/clone`);
        notify(`已复制用例「${copy.title}」`);
      } catch (e) {
        setCloneError({ item, message: errorMessage(e) });
      } finally {
        setCloning('');
      }
    })();
  }
  const { selectedCaseIds: selected, setSelectedCaseIds: setSelected } = useStore();
  function onCalibrationApplied(applied: CalibrationApplied[], failed: CalibrationFailure[], recordError?: string) {
    setBatchCalibrate(false);
    const summary = `已校准 ${applied.length} 条骨架用例（断言来自最近执行，请抽查核对）${
      failed.length ? `，${failed.length} 条未应用` : ''
    }`;
    setCalibrationResult({ summary, failed, recordError });
    setUndoReport(null);
    if (!failed.length && !recordError) notify(summary);
  }
  async function undoCalibration() {
    if (!latestBatch || latestBatch.status !== 'active' || undoing) return;
    setUndoing(true);
    try {
      const result = await mutate<CalibrationUndoResult>(`/calibration-batches/${encodeURIComponent(latestBatch.id)}/undo`);
      setCalibrationResult(null);
      setUndoReport(result);
      notify(undoOutcomeText(result.restored, result.skipped), result.skipped.length ? 'error' : 'success');
    } catch (e) {
      setUndoReport({ id: latestBatch.id, restored: 0, skipped: [{ caseId: '', title: '撤销请求失败', reason: errorMessage(e) }], undoneAt: '' });
    } finally {
      setUndoing(false);
    }
  }
  const [selectedId, select] = useSelection();
  const focus = selectedId ? data.cases.find((c) => c.id === selectedId) : undefined;
  const [quickBulk, setQuickBulk] = useState(false);
  const [bulkDelete, setBulkDelete] = useState(false);
  const [lastRun, setLastRun] = useState<Record<string, LastRun>>({});
  const [lastRunError, setLastRunError] = useState('');
  const [lastRunLoading, setLastRunLoading] = useState(true);
  const [lastRunRetry, setLastRunRetry] = useState(0);
  const [stability, setStability] = useState<Record<string, CaseStability>>({});
  const [stabilityError, setStabilityError] = useState('');
  // 统计窗口：recent=最近 10 次（默认）；7d/30d=时间窗，把当下稳定性与历史翻转分开。
  const [stabilityWindow, setStabilityWindow] = useState('recent');
  const [stabilityMeta, setStabilityMeta] = useState<CaseStabilityMeta>({ runsConsidered: 0 });
  const [showSecondary, setShowSecondary] = useState(false);
  const runRevision = data.runs.map((r) => `${r.id}:${r.status}:${r.finishedAt || ''}`).join('|');
  useEffect(() => {
    const controller = new AbortController();
    setLastRunLoading(true);
    setLastRunError('');
    api<{ items: Record<string, LastRun> }>('/cases/last-run', { signal: controller.signal })
      .then((r) => {
        if (!controller.signal.aborted) setLastRun(r.items);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setLastRunError(e instanceof Error ? e.message : '无法获取执行记录');
      })
      .finally(() => {
        if (!controller.signal.aborted) setLastRunLoading(false);
      });
    setStabilityError('');
    api<CaseStabilityMeta & { items: Record<string, CaseStability> }>(`/cases/stability${stabilityQuery(stabilityWindow)}`, {
      signal: controller.signal,
    })
      .then((r) => {
        if (controller.signal.aborted) return;
        setStability(r.items);
        setStabilityMeta({ runsConsidered: r.runsConsidered, limit: r.limit, windowDays: r.windowDays });
      })
      .catch((e) => {
        if (!controller.signal.aborted) setStabilityError(e instanceof Error ? e.message : '无法获取稳定性统计');
      });
    return () => controller.abort();
  }, [data.runCounts.total, data.runCounts.active, runRevision, lastRunRetry, stabilityWindow]);
  const filter = {
    query: params.get('q') || '',
    systemId: params.get('system') || '',
    domainId: params.get('domain') || '',
    moduleId: params.get('module') || '',
    priority: params.get('priority') || '',
    type: params.get('type') || '',
    calibration: params.get('calibration') || '',
    sort: params.get('sort') || '',
  };
  function update(key: string, value: string) {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    if (key === 'system') {
      next.delete('module');
      next.delete('domain');
    }
    if (key === 'domain') next.delete('module');
    setParams(next, { replace: true, flushSync: true });
  }
  let cases = filterCases(data.cases, filter, data.modules);
  const priorityRank = { P0: 0, P1: 1, P2: 2 } as const;
  if (filter.sort === 'priority') cases = [...cases].sort((a, b) => priorityRank[a.priority] - priorityRank[b.priority]);
  else if (filter.sort === 'title') cases = [...cases].sort((a, b) => a.title.localeCompare(b.title, 'zh'));
  // 校准状态：骨架用例不计入验收，给出一键筛选与常驻计数，避免只能靠手输标签搜索。
  const pendingTotal = data.cases.filter(isSkeletonCase).length;
  const pendingShown = cases.filter(isSkeletonCase).length;
  const selectedCases = cases.filter((c) => selected.includes(c.id));
  const allSelected = cases.length > 0 && selectedCases.length === cases.length;
  return (
    <>
      <PageHeader
        eyebrow="测试资产"
        title="测试用例"
        description="一个分支用例验证能力的一种业务情形，例如「登录返回 200」。可以手写 HTTP 请求与断言，也可以直接导入 Postman。"
        actions={
          <>
            <Link className="btn" to="/import">
              <Upload size={14} />
              导入测试资产
            </Link>
            {/* 勾选后批量执行成为本屏唯一主按钮，新建退为次级，避免两个主按钮抢焦点。 */}
            <Button
              variant={selectedCases.length ? '' : 'primary'}
              onClick={() => setEditing('new')}
              disabled={!data.systems.length}
            >
              <Plus size={14} />
              新建用例
            </Button>
          </>
        }
      />
      <div className="toolbar">
        <TextField label="搜索用例" value={filter.query} onChange={(v) => update('q', v)} placeholder="标题、标签或 ID" />
        <SelectField
          label="所属系统"
          value={filter.systemId}
          onChange={(v) => update('system', v)}
          options={data.systems.filter((s) => !s.archived)}
          placeholder="全部系统"
        />
        <SelectField
          label="所属域"
          value={filter.domainId}
          onChange={(v) => update('domain', v)}
          options={data.domains
            .filter((d) => !filter.systemId || d.systemId === filter.systemId)
            .map((d) => ({ id: d.id, name: `${data.systems.find((s) => s.id === d.systemId)?.name || '未知系统'} / ${d.name}` }))}
          placeholder="全部域"
        />
        <SelectField
          label="优先级"
          value={filter.priority}
          onChange={(v) => update('priority', v)}
          options={options(['P0', 'P1', 'P2'])}
          placeholder="全部优先级"
        />
        <SelectField
          label="类型"
          value={filter.type}
          onChange={(v) => update('type', v)}
          options={options(['API', 'UI', 'UNIT', 'E2E', 'MANUAL'])}
          placeholder="全部类型"
        />
        <SelectField
          label="校准状态"
          value={filter.calibration}
          onChange={(v) => update('calibration', v)}
          options={[
            { id: 'pending', name: '待校准（骨架）' },
            { id: 'ready', name: '已校准（计入验收）' },
          ]}
          placeholder="全部校准状态"
        />
        <SelectField
          label="排序"
          value={filter.sort}
          onChange={(v) => update('sort', v)}
          options={[
            { id: 'priority', name: 'P0 在前' },
            { id: 'title', name: '标题顺序' },
          ]}
          placeholder="默认顺序"
        />
      </div>
      {filter.moduleId && (
        <div className="toolbar">
          <Badge>能力：{data.modules.find((m) => m.id === filter.moduleId)?.name || filter.moduleId}</Badge>
          <Button variant="ghost small" onClick={() => update('module', '')}>
            清除能力筛选
          </Button>
        </div>
      )}
      {calibrationBatches.length > 0 && (
        <div className="toolbar">
          <Button
            variant="ghost small"
            onClick={() => setHistoryOpen(true)}
            title="回看历次批量校准的前后断言差异与撤销记录（只读，保留最近 20 条）"
          >
            校准记录（{calibrationBatches.length}）
          </Button>
        </div>
      )}
      {pendingTotal > 0 && (
        <div className="toolbar">
          {filter.calibration === 'pending' ? (
            <>
              <Badge>只看待校准 · 命中 {cases.length} 个骨架用例</Badge>
              <Button variant="ghost small" onClick={() => update('calibration', '')}>
                清除校准筛选
              </Button>
            </>
          ) : (
            <Button
              variant="ghost small"
              onClick={() => update('calibration', 'pending')}
              title="骨架用例的断言由 Swagger 生成，不计入验收通过率；校准断言并移除「断言待校验」标签后纳入"
            >
              只看待校准（{pendingTotal}）
            </Button>
          )}
          {pendingShown > 0 && (
            <Button
              variant="small"
              onClick={() => setBatchCalibrate(true)}
              title="按每条骨架用例最近一次执行的实际响应生成断言建议，勾选确认后批量应用，可一键撤销"
            >
              批量校准（{pendingShown}）
            </Button>
          )}
        </div>
      )}
      {selectedCases.length > 0 && (
        <div className="toolbar">
          <Badge>{selectedCases.length} 个已选</Badge>
          <Button variant="primary" onClick={() => setQuickBulk(true)}>
            <Zap size={13} />
            批量执行
          </Button>
          <Button variant="danger" onClick={() => setBulkDelete(true)}>
            <Trash2 size={13} />
            批量删除
          </Button>
          <Button variant="ghost" onClick={() => setSelected([])}>
            清除选择
          </Button>
        </div>
      )}
      {lastRunError && (
        <div className="banner">
          <Alert
            action={
              <Button variant="small" onClick={() => setLastRunRetry((n) => n + 1)}>
                重试最近执行
              </Button>
            }
          >
            最近执行加载失败：{lastRunError}。用例仍可查看，请重试获取执行状态。
          </Alert>
        </div>
      )}
      {(cloneError ||
        bulkResult ||
        calibrationResult ||
        undoReport ||
        (latestBatch && latestBatch.status === 'active') ||
        (attention && (attention.overdueCount > 0 || (attention.weakCount || 0) > 0))) && (
        <div className="banner" ref={noticeRef} tabIndex={-1} aria-label="用例操作反馈">
          {attention && attention.overdueCount > 0 && (
            <Alert
              type="warning"
              action={
                <Button variant="small" onClick={() => update('calibration', 'pending')}>
                  筛选待校准用例
                </Button>
              }
            >
              {overdueCalibrationNotice(attention)}
              <span className="muted text-sm">
                {' '}
                最久未校准：
                {attention.overdue
                  .slice(0, 3)
                  .map((item) => `${item.title}（${item.owner || '未指定责任人'} · ${item.ageDays} 天）`)
                  .join('、')}
                {attention.overdueCount > 3 ? ` 等 ${attention.overdueCount} 条` : ''}
              </span>
            </Alert>
          )}
          {attention && (attention.weakCount || 0) > 0 && (
            <Alert type="info">
              断言过弱：{attention.weakCount || 0} 条已校准用例仅校验状态码或响应内容不足，建议补齐 JSON / 契约 / 数据库断言。
              <span className="muted text-sm">
                {' '}
                {(attention.weakAssertions || []).slice(0, 3).map((item) => item.title).join('、')}
                {(attention.weakCount || 0) > 3 ? ` 等 ${attention.weakCount} 条` : ''}
              </span>
            </Alert>
          )}
          {calibrationResult && (
            <Alert
              type={calibrationResult.failed.length || calibrationResult.recordError ? 'warning' : 'success'}
              action={
                <Button variant="ghost small" onClick={() => setCalibrationResult(null)} disabled={undoing}>
                  收起
                </Button>
              }
            >
              {calibrationResult.summary}
              {calibrationResult.failed.length > 0 && (
                <ul className="text-sm">
                  {calibrationResult.failed.map((f) => (
                    <li key={f.title}>
                      {f.title}：{f.reason}
                    </li>
                  ))}
                </ul>
              )}
              {calibrationResult.recordError && (
                <p className="text-sm">
                  校准记录落库失败：{calibrationResult.recordError} 本次校准已应用，但刷新后将无法一键撤销，请手动核对断言。
                </p>
              )}
            </Alert>
          )}
          {latestBatch && latestBatch.status === 'active' && (
            <Alert
              type="info"
              action={
                <Button variant="small" busy={undoing} onClick={() => void undoCalibration()}>
                  撤销本次校准
                </Button>
              }
            >
              {calibrationBatchBrief(latestBatch)}
              <span className="muted text-sm">（仅最近一次可撤销 · 保留最近 20 条记录）</span>
              <details className="text-sm">
                <summary>查看本批校准明细</summary>
                <ul>
                  {latestBatch.items.map((item) => (
                    <li key={item.caseId}>
                      {item.title}
                      {item.runId ? ` · 来源任务 ${item.runId}` : ''}
                    </li>
                  ))}
                </ul>
              </details>
            </Alert>
          )}
          {undoReport && (
            <Alert
              type={undoReport.skipped.length ? 'warning' : 'success'}
              action={
                <Button variant="ghost small" onClick={() => setUndoReport(null)}>
                  收起
                </Button>
              }
            >
              {undoOutcomeText(undoReport.restored, undoReport.skipped)}
              {undoReport.skipped.length > 0 && (
                <ul className="text-sm">
                  {undoReport.skipped.map((s, index) => (
                    <li key={`${s.caseId}-${index}`}>
                      {s.title}：{s.reason}
                    </li>
                  ))}
                </ul>
              )}
            </Alert>
          )}
          {cloneError && (
            <Alert
              action={
                <Button variant="small" busy={cloning === cloneError.item.id} onClick={() => cloneCase(cloneError.item)}>
                  重试复制
                </Button>
              }
            >
              复制用例「{cloneError.item.title}」未确认成功：{cloneError.message} 重试前请先确认库里是否已生成副本，避免重复用例。
            </Alert>
          )}
          {bulkResult && (
            <Alert
              type={bulkResult.failed.length ? 'warning' : 'success'}
              action={
                <Button variant="ghost small" onClick={() => setBulkResult(null)}>
                  收起
                </Button>
              }
            >
              {bulkResult.summary}
              {bulkResult.failed.length > 0 && (
                <>
                  <ul className="text-sm">
                    {bulkResult.failed.map((f) => (
                      <li key={f.title}>
                        {f.title}：{f.reason}
                      </li>
                    ))}
                  </ul>
                  未删除的用例仍保持勾选，解除引用后可再次批量删除。
                </>
              )}
            </Alert>
          )}
        </div>
      )}
      <div className="md-columns">
        <div className="md-main">
          <Panel
            title={`用例库 · ${cases.length}`}
            extra={
              <div className="inline">
                <span className="muted text-sm">
                  筛选内 {cases.filter(canExecuteCase).length} 个可自动执行{pendingShown > 0 ? ` · 待校准 ${pendingShown}` : ''} · 全库{' '}
                  {data.cases.length} 个用例
                </span>
                <Button variant="ghost small" aria-expanded={showSecondary} onClick={() => setShowSecondary((v) => !v)}>
                  {showSecondary ? '收起次要列' : '显示更多列'}
                </Button>
              </div>
            }
            padded={false}
          >
            {cases.length ? (
              <div className="table-scroll">
                <table className={`cases-table ${showSecondary ? 'expanded' : ''}`}>
                  <thead>
                    <tr>
                      <th>
                        <input
                          type="checkbox"
                          aria-label="全选筛选结果"
                          checked={allSelected}
                          onChange={() =>
                            setSelected((ids) =>
                              allSelected
                                ? ids.filter((id) => !cases.some((c) => c.id === id))
                                : [...new Set([...ids, ...cases.map((c) => c.id)])],
                            )
                          }
                        />
                      </th>
                      <th>用例 / 标签</th>
                      <th className="case-secondary" hidden={!showSecondary}>
                        系统 / 域 / 能力
                      </th>
                      <th className="case-secondary" hidden={!showSecondary}>
                        类型
                      </th>
                      <th>优先级</th>
                      <th className="case-secondary" hidden={!showSecondary}>
                        执行方式
                      </th>
                      <th className="case-secondary" hidden={!showSecondary}>
                        最近执行
                      </th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {cases.map((c) => (
                      <tr
                        key={c.id}
                        className={c.id === selectedId ? 'row-selected' : ''}
                        onClick={(e) => {
                          if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                          select(c.id === selectedId ? null : c.id);
                        }}
                      >
                        <td>
                          <input
                            type="checkbox"
                            aria-label={`选择用例 ${c.title}`}
                            checked={selected.includes(c.id)}
                            onChange={() => setSelected((ids) => toggleId(ids, c.id))}
                          />
                        </td>
                        <td>
                          <button
                            type="button"
                            className="cell-title"
                            onClick={() => select(c.id === selectedId ? null : c.id)}
                            aria-pressed={c.id === selectedId}
                          >
                            {c.title}
                          </button>
                          <div className="inline cell-sub">
                            {isSkeletonCase(c) && (
                              <span className="tag" title="断言由 Swagger 骨架生成，需校准后才纳入验收通过率">
                                骨架用例 · 不作为验收依据
                              </span>
                            )}
                            {stability[c.id]?.flaky && (
                              <span className="tag" title={stabilitySummary(stability[c.id])}>
                                不稳定 · 失败先复跑
                              </span>
                            )}
                            {c.quarantined && (
                              <span className="tag" title={c.quarantineNote || '已隔离：不进入 PR 门禁，避免不稳定用例拦合并'}>
                                已隔离
                              </span>
                            )}
                            {c.tags.map((t) => (
                              <span className="tag" key={t}>
                                {t}
                              </span>
                            ))}
                            {!c.tags.length && <span className="muted">无标签</span>}
                          </div>
                        </td>
                        <td className="case-secondary" hidden={!showSecondary}>
                          {data.systems.find((s) => s.id === c.systemId)?.name || '未知系统'}
                          <div className="cell-sub">
                            {data.domains.find((d) => d.id === data.modules.find((m) => m.id === c.moduleId)?.domainId)?.name || '未归域'} /{' '}
                            {data.modules.find((m) => m.id === c.moduleId)?.name || '未关联能力'}
                          </div>
                        </td>
                        <td className="case-secondary" hidden={!showSecondary}>
                          <Badge>{c.type}</Badge>
                        </td>
                        <td>
                          <Badge value={c.priority} />
                        </td>
                        <td className="case-secondary" hidden={!showSecondary}>
                          {canExecuteCase(c) ? <Badge>{automationLabel(c.automation)}</Badge> : <Badge>需人工处理</Badge>}
                        </td>
                        <td className="case-secondary" hidden={!showSecondary}>
                          {lastRunLoading ? (
                            <span className="muted text-sm">加载中…</span>
                          ) : lastRunError ? (
                            <span className="muted text-sm">暂不可用</span>
                          ) : lastRun[c.id] ? (
                            <Link className="inline text-sm" to={`/runs?sel=${lastRun[c.id].runId}`} title={lastRun[c.id].runName}>
                              <Badge value={lastRun[c.id].status} />
                              <span className="muted text-sm" title={formatDate(lastRun[c.id].at)}>
                                {relativeTime(lastRun[c.id].at)}
                              </span>
                            </Link>
                          ) : (
                            <span className="muted text-sm">未执行</span>
                          )}
                        </td>
                        <td>
                          <div className="table-actions">
                            <Button
                              variant="accent small"
                              onClick={() => setQuick(c)}
                              aria-label={`快速执行 ${c.title}`}
                              title="快速执行（一步发起）"
                            >
                              <Zap size={13} />
                              执行
                            </Button>
                            <details className="details">
                              <summary>更多操作</summary>
                              <div className="details-content stack">
                                <Link className="btn ghost small" to={`/regression?case=${c.id}`} aria-label={`执行用例 ${c.title}`}>
                                  <Play size={13} />
                                  执行向导 →
                                </Link>
                                <Button variant="ghost small" onClick={() => setEditing(c)} aria-label={`编辑用例 ${c.title}`}>
                                  <Pencil size={13} />
                                  编辑
                                </Button>
                                <Button
                                  variant="ghost small"
                                  busy={cloning === c.id}
                                  onClick={() => cloneCase(c)}
                                  aria-label={`复制用例 ${c.title}`}
                                  title="复制为新用例（名称加「副本」）"
                                >
                                  <Copy size={13} />
                                  复制
                                </Button>
                                <DeleteButton entity="cases" id={c.id} name={c.title} />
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
                title={data.cases.length ? '没有匹配的用例' : '用例库尚为空'}
                description={
                  data.cases.length
                    ? filter.calibration === 'pending'
                      ? '当前筛选内没有待校准的骨架用例：可能都已校准，或被其他筛选条件排除。清除筛选后可恢复查看。'
                      : filter.calibration === 'ready'
                        ? '当前筛选内没有已校准用例：命中的都是待校准骨架。清除筛选后可恢复查看。'
                        : '用例库中已有资产，当前筛选没有匹配结果。清除筛选后可恢复查看。'
                    : data.systems.length
                      ? '新建用例，或导入 Postman、JSON、CSV 测试资产。不会自动生成演示用例。'
                      : '请先创建一个系统，再建立测试用例。'
                }
                action={
                  data.cases.length ? (
                    <Button
                      onClick={() => {
                        setParams({}, { replace: true });
                        setSelected([]);
                      }}
                    >
                      清除筛选
                    </Button>
                  ) : data.systems.length ? (
                    <Link className="btn" to="/import">
                      导入测试资产
                    </Link>
                  ) : (
                    <Link className="btn" to="/systems">
                      创建系统
                    </Link>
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
              <Panel title="用例库概览">
                <RailFacts
                  items={[
                    ['全库用例', data.cases.length],
                    ['可自动执行', data.cases.filter(canExecuteCase).length],
                    ['待校准骨架', pendingTotal],
                    ['P0 用例', data.cases.filter((c) => c.priority === 'P0').length],
                    ['筛选命中', cases.length],
                  ]}
                />
              </Panel>
              <Panel title="选中一条看详情" className="grow">
                <div className="stack">
                  <p className="muted text-sm">
                    点击任意行：右侧即时给出概要、最近执行与常用动作，不再跳整页；勾选复选框用于批量执行 / 删除。
                  </p>
                  <p className="muted text-sm">窄屏（≤1100）时详情改为侧滑抽屉，列表保持完整宽度。</p>
                  <div className="inline">
                    <Link className="btn small" to="/import">
                      <Upload size={13} />
                      导入资产
                    </Link>
                    <Button variant="small" onClick={() => setEditing('new')} disabled={!data.systems.length}>
                      <Plus size={13} />
                      新建用例
                    </Button>
                  </div>
                </div>
              </Panel>
            </>
          }
        >
          {focus && (
            <CaseSide
              item={focus}
              lastRun={lastRun[focus.id]}
              lastRunLoading={lastRunLoading}
              lastRunError={lastRunError}
              stability={stability[focus.id]}
              stabilityError={stabilityError}
              stabilityWindow={stabilityWindow}
              stabilityMeta={stabilityMeta}
              onStabilityWindow={setStabilityWindow}
              onRetryLastRun={() => setLastRunRetry((n) => n + 1)}
              onEdit={() => setEditing(focus)}
              onQuick={() => setQuick(focus)}
              onClone={() => cloneCase(focus)}
              cloning={cloning === focus.id}
            />
          )}
        </DetailSide>
      </div>
      {editing && <CaseEditor item={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} />}
      {quick && (
        <QuickRun initial={{ name: `${quick.title} · 快速执行`, caseIds: [quick.id], scenarioIds: [] }} onClose={() => setQuick(null)} />
      )}
      {quickBulk && (
        <QuickRun
          initial={{ name: `批量执行 · ${selectedCases.length} 个用例`, caseIds: selectedCases.map((c) => c.id), scenarioIds: [] }}
          onClose={() => setQuickBulk(false)}
        />
      )}
      {batchCalibrate && (
        <BatchCalibrate
          items={cases.filter(isSkeletonCase)}
          onClose={() => setBatchCalibrate(false)}
          onApplied={onCalibrationApplied}
        />
      )}
      {historyOpen && (
        <CalibrationHistory batches={calibrationBatches} onClose={() => setHistoryOpen(false)} />
      )}
      {bulkDelete && (
        <Modal title="批量删除用例" onClose={() => setBulkDelete(false)} busy={bulk.busy}>
          <Alert type="warning">
            将永久删除所选 {selectedCases.length} 个用例。被场景或执行引用的用例会被后端拒绝删除；此操作不可撤销。
          </Alert>
          <Alert>{bulk.error}</Alert>
          <div className="modal-footer">
            <Button onClick={() => setBulkDelete(false)} disabled={bulk.busy}>
              保留
            </Button>
            <Button
              variant="danger"
              busy={bulk.busy}
              onClick={() =>
                void bulk.act(async () => {
                  let ok = 0;
                  const failed: { id: string; title: string; reason: string }[] = [];
                  for (const c of selectedCases) {
                    try {
                      // 逐条删除不再各发一条 toast：结果统一在页面常驻汇总。
                      await mutate(`/cases/${encodeURIComponent(c.id)}`, undefined, 'DELETE');
                      ok++;
                    } catch (e) {
                      failed.push({ id: c.id, title: c.title, reason: errorMessage(e) });
                    }
                  }
                  setSelected((ids) => ids.filter((id) => !selectedCases.some((c) => c.id === id) || failed.some((f) => f.id === id)));
                  setBulkDelete(false);
                  const referenced = failed.length > 0 && failed.every((f) => f.reason.includes('引用'));
                  const summary = `已删除 ${ok} 个用例${
                    failed.length ? `，${failed.length} 个${referenced ? '因被引用保留' : '未删除'}` : ''
                  }`;
                  if (failed.length) setBulkResult({ summary, failed });
                  else {
                    setBulkResult(null);
                    notify(summary);
                  }
                })
              }
            >
              确认删除
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}
function CaseSide({
  item,
  lastRun,
  lastRunLoading,
  lastRunError,
  stability,
  stabilityError,
  stabilityWindow,
  stabilityMeta,
  onStabilityWindow,
  onRetryLastRun,
  onEdit,
  onQuick,
  onClone,
  cloning,
}: {
  item: TestCase;
  lastRun?: LastRun;
  lastRunLoading: boolean;
  lastRunError: string;
  stability?: CaseStability;
  stabilityError: string;
  stabilityWindow: string;
  stabilityMeta: CaseStabilityMeta;
  onStabilityWindow: (value: string) => void;
  onRetryLastRun: () => void;
  onEdit: () => void;
  onQuick: () => void;
  onClone: () => void;
  cloning: boolean;
}) {
  const data = useData();
  const capability = data.modules.find((m) => m.id === item.moduleId);
  const scenarios = data.scenarios.filter((s) => s.steps.some((step) => step.caseId === item.id));
  return (
    <>
      {isSkeletonCase(item) && (
        <Alert
          type="warning"
          action={
            <Button variant="small" onClick={onEdit}>
              校准断言
            </Button>
          }
        >
          <strong>骨架用例 · 不计入验收</strong>
          <p className="text-sm">断言由 Swagger 骨架生成，校准并移除「断言待校验」标签后才会纳入验收通过率。</p>
        </Alert>
      )}
      <Panel title="常用动作">
        <div className="stack">
          <Button variant="primary" onClick={onQuick} title="跳过向导，一步发起">
            <Zap size={14} />
            立即执行
          </Button>
          <Button onClick={onEdit}>
            <Pencil size={14} />
            编辑用例
          </Button>
          <div className="inline">
            <Link className="btn ghost small" to={`/regression?case=${item.id}`}>
              <Play size={13} />
              执行向导 →
            </Link>
            <Link className="btn ghost small" to={`/cases/${item.id}`}>
              完整详情 <span aria-hidden="true">→</span>
            </Link>
          </div>
          <div className="inline">
            <Button variant="ghost small" busy={cloning} onClick={onClone} title="复制为新用例（名称加「副本」）">
              <Copy size={13} />
              复制
            </Button>
            <CopyButton text={curlFor(item)} label="复制 curl" />
            <DeleteButton entity="cases" id={item.id} name={item.title} />
          </div>
        </div>
      </Panel>
      <Panel title="用例概要">
        <RailFacts
          items={[
            ['优先级', <Badge value={item.priority} />],
            ['责任人', item.owner ? item.owner : <span className="muted">未指定</span>],
            ['需求 / 单据', item.requirementKey ? <Link to={`/coverage?req=${encodeURIComponent(item.requirementKey)}`}>{item.requirementKey}</Link> : <span className="muted">未关联</span>],
            ['类型', <Badge>{item.type}</Badge>],
            ['执行方式', <Badge>{automationLabel(item.automation)}</Badge>],
            ['断言 / 提取', `${item.assertions.length} / ${item.extract.length}`],
            [
              '验证能力',
              capability ? <Link to={`/systems?sel=${capability.id}`}>{capability.name}</Link> : <span className="muted">未关联</span>,
            ],
            [
              '标签',
              item.tags.length ? (
                item.tags.map((t) => (
                  <span className="tag" key={t}>
                    {t}
                  </span>
                ))
              ) : (
                <span className="muted">无</span>
              ),
            ],
          ]}
        />
        {item.automation === 'http' && (
          <p className="mono text-sm wrap md-url">
            {item.request.method} {item.request.url}
          </p>
        )}
      </Panel>
      <Panel
        title="最近执行"
        className="grow"
        extra={
          lastRunError || stabilityError ? (
            <Button variant="small" onClick={onRetryLastRun}>
              重试
            </Button>
          ) : undefined
        }
      >
        {lastRunLoading ? (
          <p className="muted text-sm">正在读取最近一次真实执行结果…</p>
        ) : lastRunError ? (
          <Alert>最近执行加载失败：{lastRunError}</Alert>
        ) : lastRun ? (
          <div className="stack">
            <div className="inline">
              <Badge value={lastRun.status} />
              <span className="text-sm muted" title={formatDate(lastRun.at)}>
                {relativeTime(lastRun.at)}
              </span>
            </div>
            <Link className="cell-title" to={`/runs?sel=${lastRun.runId}`}>
              {lastRun.runName}
            </Link>
            <Link className="btn small" to={`/runs/${lastRun.runId}`}>
              查看报告与失败定位
            </Link>
          </div>
        ) : (
          <div className="stack">
            <p className="muted text-sm">还没有执行记录。发起一次真实执行后，这里会显示最近结果与报告入口。</p>
            <Button variant="small" onClick={onQuick}>
              <Zap size={13} />
              立即快速执行
            </Button>
          </div>
        )}
      </Panel>
      <Panel title="执行稳定性">
        <div className="stack">
          <SelectField label="统计窗口" value={stabilityWindow} onChange={onStabilityWindow} options={stabilityWindows} />
          {stabilityWindow !== 'recent' && (
            <p className="muted text-sm">{stabilityWindowNote(stabilityWindow, stabilityMeta.runsConsidered)}</p>
          )}
          {lastRunLoading ? (
            <p className="muted text-sm">正在统计最近执行…</p>
          ) : stabilityError ? (
            <Alert>稳定性加载失败：{stabilityError}</Alert>
          ) : stability ? (
            <div className="stack">
              <p className="text-sm">{stabilitySummary(stability)}</p>
              <div className="inline">
                {stability.recent.map((status, index) => (
                  <Badge key={index} value={status} />
                ))}
                <span className="muted text-sm">最新 → 更早</span>
              </div>
            </div>
          ) : (
            <p className="muted text-sm">
              {stabilityWindow === 'recent'
                ? '暂无已完成的执行记录，执行后这里会给出通过率与稳定性。'
                : '统计窗口内没有该用例的已完成执行，换个窗口或先跑一轮回归。'}
            </p>
          )}
        </div>
      </Panel>
      <Panel title={`关联场景 · ${scenarios.length}`}>
        {scenarios.length ? (
          <div className="stack">
            {scenarios.map((s) => (
              <Link key={s.id} to={`/scenarios?sel=${s.id}`}>
                {s.name} →
              </Link>
            ))}
          </div>
        ) : (
          <p className="muted text-sm">此用例尚未被场景引用。</p>
        )}
      </Panel>
    </>
  );
}
function curlFor(item: TestCase): string {
  const parts = [`curl -X ${item.request.method}`];
  for (const [key, value] of Object.entries(item.request.headers || {})) parts.push(`-H '${key}: ${value}'`);
  if (item.request.body) parts.push(`--data '${item.request.body.replace(/'/g, `'\\''`)}'`);
  parts.push(`'${item.request.url}'`);
  return parts.join(' \\\n  ');
}
export function CaseDetail() {
  const { id } = useParams();
  const data = useData();
  const navigate = useNavigate();
  const back = useBackToList('/cases');
  const [edit, setEdit] = useState(false);
  const [quick, setQuick] = useState(false);
  const [lastRun, setLastRun] = useState<LastRun | null>(null);
  const [lastRunState, setLastRunState] = useState<'loading' | 'ready' | 'error'>('loading');
  const [lastRunError, setLastRunError] = useState('');
  const [retry, setRetry] = useState(0);
  const [revisions, setRevisions] = useState<CaseRevision[] | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    api<{ items: CaseRevision[] }>(`/cases/${id}/revisions`, { signal: controller.signal })
      .then((r) => { if (!controller.signal.aborted) setRevisions(r.items); })
      .catch(() => { if (!controller.signal.aborted) setRevisions([]); });
    return () => controller.abort();
  }, [id, data.cases]);
  useEffect(() => {
    const controller = new AbortController();
    setLastRunState('loading');
    setLastRunError('');
    api<{ items: Record<string, LastRun> }>('/cases/last-run', { signal: controller.signal })
      .then((r) => {
        if (controller.signal.aborted) return;
        setLastRun(r.items[id || ''] || null);
        setLastRunState('ready');
      })
      .catch((e) => {
        if (controller.signal.aborted) return;
        setLastRunError(e instanceof Error ? e.message : '无法获取执行记录');
        setLastRunState('error');
      });
    return () => controller.abort();
  }, [id, retry, data.runCounts.total, data.runCounts.active]);
  const item = data.cases.find((c) => c.id === id);
  if (!item)
    return (
      <Empty
        title="用例不存在或已删除"
        action={
          <Link className="btn" to="/cases">
            返回用例库
          </Link>
        }
      />
    );
  const scenarios = data.scenarios.filter((s) => s.steps.some((step) => step.caseId === id));
  const selfExtracted = new Set(item.extract.map((x) => x.name));
  const referenced = referencedVariables({ request: item.request, assertions: item.assertions, browserSteps: item.browserSteps }).filter(
    (name) => !selfExtracted.has(name),
  );
  const capability = data.modules.find((m) => m.id === item.moduleId);
  const hasManualText = !!(item.steps || item.expected);
  return (
    <>
      <div className="toolbar">
        <Button variant="ghost small" onClick={back}>
          <ArrowLeft size={14} />
          返回上一页
        </Button>
        <Link className="btn ghost small" to="/cases">
          前往用例库
        </Link>
      </div>
      <PageHeader
        eyebrow="分支用例"
        title={item.title}
        description={`${data.systems.find((s) => s.id === item.systemId)?.name || '未知系统'} / ${data.domains.find((d) => d.id === capability?.domainId)?.name || '未归域'} / ${capability?.name || '未关联能力'}`}
        actions={
          <>
            <Link className="btn primary" to={`/regression?case=${item.id}`}>
              <Play size={14} />
              执行用例
            </Link>
            <details className="details">
              <summary>更多操作</summary>
              <div className="details-content stack">
                <Button onClick={() => setEdit(true)}>
                  <Pencil size={14} />
                  编辑用例
                </Button>
                <Button onClick={() => setQuick(true)} title="跳过向导，一步发起">
                  <Zap size={14} />
                  快速执行
                </Button>
                <DeleteButton entity="cases" id={item.id} name={item.title} onDeleted={() => navigate('/cases')} />
              </div>
            </details>
          </>
        }
      />
      {isSkeletonCase(item) && (
        <Alert
          type="warning"
          action={
            <Button variant="small" onClick={() => setEdit(true)}>
              校准断言
            </Button>
          }
        >
          <strong>骨架用例 · 不计入验收</strong>
          <p className="text-sm">
            此用例带「断言待校验」标签，默认不计入验收通过率，也不作为验收依据。在编辑器里补齐断言并移除该标签后，才会纳入验收统计。
          </p>
        </Alert>
      )}
      <div className="detail-columns">
        <div className="stack">
          {hasManualText &&
            (item.steps && item.expected ? (
              <div className="grid">
                <Panel title="测试步骤">
                  <p className="text-sm wrap" style={{ whiteSpace: 'pre-wrap' }}>
                    {item.steps}
                  </p>
                </Panel>
                <Panel title="预期结果">
                  <p className="text-sm wrap" style={{ whiteSpace: 'pre-wrap' }}>
                    {item.expected}
                  </p>
                </Panel>
              </div>
            ) : (
              <Panel title={item.steps ? '测试步骤' : '预期结果'}>
                <p className="text-sm wrap" style={{ whiteSpace: 'pre-wrap' }}>
                  {item.steps || item.expected}
                </p>
              </Panel>
            ))}
          {item.automation === 'http' && (
            <Panel
              title="HTTP 请求"
              extra={
                <span className="inline">
                  <Badge>{item.request.method}</Badge>
                  <CopyButton text={curlFor(item)} label="复制 curl" />
                </span>
              }
            >
              <div className="stack">
                <p className="mono wrap">{item.request.url}</p>
                {Object.keys(item.request.headers).length > 0 && <Code value={item.request.headers} />}
                {item.request.body && <Code value={item.request.body} />}
                <details className="details">
                  <summary>
                    可复制的 curl 命令
                    <span className="details-count">超时 {item.request.timeout} 秒</span>
                  </summary>
                  <div className="details-content stack">
                    <Code value={curlFor(item)} />
                    <p className="muted text-sm">命令中的 {'{{变量}}'} 占位符需替换为目标环境的真实值；密钥不会出现在这里。</p>
                  </div>
                </details>
              </div>
            </Panel>
          )}
          {item.automation === 'browser' && (
            <Panel title="浏览器步骤">
              <Code value={item.browserSteps} />
            </Panel>
          )}
          {item.automation === 'postman' && (
            <Panel title="Postman 来源">
              <dl className="details-list">
                <dt>Collection</dt>
                <dd className="mono">{item.collectionId}</dd>
                <dt>Item</dt>
                <dd className="mono">{item.itemId}</dd>
              </dl>
              <p className="muted text-sm">执行时使用导入的原始 Collection 与脚本。</p>
            </Panel>
          )}
          <div className="grid">
            <Panel title="执行断言">
              {item.assertions.length ? (
                <div className="stack">
                  {item.assertions.map((a, i) => (
                    <div className="assertion" key={i}>
                      <Badge>{assertionLabel(a.type === 'json' && a.op === 'ne' ? 'json≠' : a.type)}</Badge>
                      <span className="mono wrap">{assertionBrief(a)}</span>
                    </div>
                  ))}
                  <details className="details">
                    <summary>查看 JSON</summary>
                    <div className="details-content">
                      <Code value={item.assertions} />
                    </div>
                  </details>
                </div>
              ) : (
                <p className="muted text-sm">未配置断言。编辑用例可添加 status / json / contains 判定。</p>
              )}
            </Panel>
            <Panel title="提取变量">
              {item.extract.length ? (
                <div className="stack">
                  {item.extract.map((x, i) => (
                    <div className="assertion" key={i}>
                      <span className="tag">{x.name}</span>
                      <span className="mono muted wrap">{x.path}</span>
                    </div>
                  ))}
                  <details className="details">
                    <summary>查看 JSON</summary>
                    <div className="details-content">
                      <Code value={item.extract} />
                    </div>
                  </details>
                </div>
              ) : (
                <p className="muted text-sm">未配置提取：后续场景步骤无法引用本用例的响应字段。</p>
              )}
            </Panel>
          </div>
          <Panel title="变更历史" extra={revisions && revisions.length ? <Badge>{revisions.length} 次</Badge> : undefined}>
            {revisions === null ? (
              <p className="muted text-sm">载入中…</p>
            ) : revisions.length === 0 ? (
              <p className="muted text-sm">尚无字段变更记录。编辑并保存用例后会自动记录改动与断言放松情况。</p>
            ) : (
              <div className="stack">
                {revisions.map((rev) => (
                  <details className="details" key={rev.id}>
                    <summary>
                      {formatDate(rev.createdAt)} · {rev.actor}
                      {rev.assertionRelaxed && <span className="text-danger"> · 断言放松</span>}
                      <span className="details-count">{rev.changes.length} 个字段</span>
                    </summary>
                    <div className="details-content stack">
                      {rev.assertionRelaxed && rev.relaxationReasons.length > 0 && (
                        <Alert type="warning">断言放松：{rev.relaxationReasons.join('；')}</Alert>
                      )}
                      {rev.changes.map((change) => (
                        <div className="text-sm wrap" key={change.field}>
                          <strong>{change.field}</strong>：<span className="mono muted">{change.before}</span> →{' '}
                          <span className="mono">{change.after}</span>
                        </div>
                      ))}
                    </div>
                  </details>
                ))}
              </div>
            )}
          </Panel>
        </div>
        <div className="rail">
          <Panel title="用例概要">
            <dl className="rail-facts">
              <div>
                <dt>优先级</dt>
                <dd>
                  <Badge value={item.priority} />
                </dd>
              </div>
              <div>
                <dt>责任人</dt>
                <dd>{item.owner ? item.owner : <span className="muted">未指定</span>}</dd>
              </div>
              <div>
                <dt>需求 / 单据</dt>
                <dd>
                  {item.requirementKey ? (
                    <Link to={`/coverage?req=${encodeURIComponent(item.requirementKey)}`}>{item.requirementKey}</Link>
                  ) : (
                    <span className="muted">未关联</span>
                  )}
                </dd>
              </div>
              <div>
                <dt>类型</dt>
                <dd>
                  <Badge>{item.type}</Badge>
                </dd>
              </div>
              <div>
                <dt>执行方式</dt>
                <dd>
                  <Badge>{automationLabel(item.automation)}</Badge>
                </dd>
              </div>
              {capability && (
                <div>
                  <dt>验证能力</dt>
                  <dd>
                    <Link to={`/capabilities/${capability.id}`}>{capability.name}</Link>
                  </dd>
                </div>
              )}
              {item.tags.length > 0 && (
                <div>
                  <dt>标签</dt>
                  <dd>
                    {item.tags.map((t) => (
                      <span className="tag" key={t}>
                        {t}
                      </span>
                    ))}
                  </dd>
                </div>
              )}
            </dl>
          </Panel>
          <Panel
            title="最近执行"
            className="grow"
            extra={
              lastRunState === 'error' ? (
                <Button variant="small" onClick={() => setRetry((n) => n + 1)}>
                  重试
                </Button>
              ) : undefined
            }
          >
            {lastRunState === 'loading' ? (
              <p className="muted text-sm">正在读取最近一次真实执行结果…</p>
            ) : lastRunState === 'error' ? (
              <Alert>最近执行加载失败：{lastRunError}</Alert>
            ) : lastRun ? (
              <div className="stack">
                <div className="inline">
                  <Badge value={lastRun.status} />
                  <span className="text-sm muted" title={formatDate(lastRun.at)}>
                    {relativeTime(lastRun.at)}
                  </span>
                </div>
                <Link className="cell-title" to={`/runs/${lastRun.runId}`}>
                  {lastRun.runName}
                </Link>
                <Link className="btn small" to={`/runs/${lastRun.runId}`}>
                  查看报告与失败定位
                </Link>
              </div>
            ) : (
              <div className="stack">
                <p className="muted text-sm">还没有执行记录。发起一次真实执行后，这里会显示最近结果与报告入口。</p>
                <Button variant="small" onClick={() => setQuick(true)}>
                  <Zap size={13} />
                  立即快速执行
                </Button>
              </div>
            )}
          </Panel>
          {referenced.length > 0 && (
            <Panel title={`引用变量 · ${referenced.length}`}>
              <div className="stack">
                {referenced.map((name) => {
                  const sources = variableSources(name, data.cases, data.scenarios);
                  const guidance = isDynamicVariable(name)
                    ? '执行时动态生成，无需配置。'
                    : sources.length
                      ? `由${sources.join('、')}提取，需执行上游步骤或配置到环境。`
                      : '请在环境的变量/密钥中配置。';
                  return (
                    <div className="assertion" key={name}>
                      <span className="tag">{`{{${name}}}`}</span>
                      <span className="text-sm wrap">{guidance}</span>
                    </div>
                  );
                })}
              </div>
            </Panel>
          )}
          <Panel title={`关联场景 · ${scenarios.length}`}>
            {scenarios.length ? (
              <div className="stack">
                {scenarios.map((s) => (
                  <Link key={s.id} to={`/scenarios/${s.id}`}>
                    {s.name} →
                  </Link>
                ))}
              </div>
            ) : (
              <p className="muted text-sm">此用例尚未被场景引用。</p>
            )}
          </Panel>
        </div>
      </div>
      {edit && <CaseEditor item={item} onClose={() => setEdit(false)} />}
      {quick && (
        <QuickRun initial={{ name: `${item.title} · 快速执行`, caseIds: [item.id], scenarioIds: [] }} onClose={() => setQuick(false)} />
      )}
    </>
  );
}
