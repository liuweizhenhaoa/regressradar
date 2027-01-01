import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { RefreshCw, ShieldCheck } from 'lucide-react';
import { api } from './api';
import { errorMessage, formatDate, gateDecisionBadge, gateDecisionLabel, gateReasonLabel, gateRunSummary, gateScope, gateScopeLabel } from './domain';
import { useData } from './store';
import { Alert, Badge, Button, DetailSide, Empty, PageHeader, Panel, RailFacts, SelectField, TextField, useSelection } from './ui';
import type { CiGateRecord } from './types';

// 门禁历史（G3-4/G6-3/G6-4）：PR 变更门禁与发布前全量卡点的历史结论。
// 只读视图：数据来自 GET /api/ci/gates；报告推送里的「门禁页面」链接落到本页。
export function GatePage() {
  const data = useData();
  const [records, setRecords] = useState<CiGateRecord[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const [decision, setDecision] = useState('');
  const [scope, setScope] = useState('');
  const [query, setQuery] = useState('');
  const [selectedId, select] = useSelection();
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError('');
    api<{ items: CiGateRecord[]; total: number }>('/ci/gates?limit=100', { signal: controller.signal })
      .then((r) => {
        if (controller.signal.aborted) return;
        setRecords(r.items);
        setTotal(r.total);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(errorMessage(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [retry, data.runCounts.total]);
  const keyword = query.trim().toLowerCase();
  const list = records.filter((record) => {
    if (decision && record.decision !== decision) return false;
    if (scope && gateScope(record) !== scope) return false;
    if (!keyword) return true;
    return `${record.range || ''} ${record.repoPath || ''} ${record.batchNo || ''} ${(record.changedFiles || []).join(' ')}`
      .toLowerCase()
      .includes(keyword);
  });
  const focus = selectedId ? records.find((record) => record.id === selectedId) : undefined;
  const caseTitle = (id: string) => data.cases.find((c) => c.id === id)?.title || id;
  const moduleName = (id: string) => data.modules.find((m) => m.id === id)?.name || '已删除能力';
  return (
    <>
      <PageHeader
        eyebrow="流水线集成"
        title="门禁记录"
        description="PR 变更门禁与发布前全量卡点的历史结论：按范围圈定用例并实时执行，这里回看每次放行 / 拦截与失败详情。"
        actions={
          <Button onClick={() => setRetry((n) => n + 1)} disabled={loading}>
            <RefreshCw size={14} /> 刷新
          </Button>
        }
      />
      {error && (
        <Alert action={<Button variant="small" onClick={() => setRetry((n) => n + 1)}>重试</Button>}>
          门禁记录加载失败：{error}
        </Alert>
      )}
      <div className="toolbar">
        <TextField label="搜索" value={query} onChange={setQuery} placeholder="提交范围、仓库路径、批次或变更文件" />
        <SelectField
          label="类型"
          value={scope}
          onChange={setScope}
          options={[
            { id: 'change', name: 'PR 变更' },
            { id: 'release', name: '发布全量' },
          ]}
          placeholder="全部类型"
        />
        <SelectField
          label="结论"
          value={decision}
          onChange={setDecision}
          options={[
            { id: 'pass', name: '放行' },
            { id: 'fail', name: '拦截' },
            { id: 'timeout', name: '等待超时' },
            { id: 'pending', name: '未等待结果' },
          ]}
          placeholder="全部结论"
        />
        {(query || decision || scope) && (
          <Button onClick={() => { setQuery(''); setDecision(''); setScope(''); }}>清除筛选</Button>
        )}
      </div>
      <div className="md-columns">
        <div className="md-main">
          <Panel title={`门禁记录 · ${list.length} / ${total}`} padded={false}>
            {loading ? (
              <div className="panel-body"><p className="muted text-sm">正在读取门禁记录…</p></div>
            ) : !records.length ? (
              <div className="panel-body">
                <Empty
                  title="还没有门禁记录"
                  description="CI 里调用 POST /api/ci/gate（scope=change）或 bin/radarctl gate / release-gate 后，每次门禁的范围与结论会留存在这里。"
                />
              </div>
            ) : !list.length ? (
              <div className="panel-body">
                <Empty title="没有匹配的门禁记录" description="换个关键词，或清除类型 / 结论筛选。" />
              </div>
            ) : (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>范围</th>
                      <th>类型 / 结论</th>
                      <th>用例</th>
                      <th>执行结果</th>
                      <th>时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {list.map((record) => (
                      <tr
                        key={record.id}
                        className={record.id === selectedId ? 'row-selected' : ''}
                        onClick={(e) => {
                          if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                          select(record.id === selectedId ? null : record.id);
                        }}
                      >
                        <td>
                          <button
                            type="button"
                            className="cell-title"
                            aria-pressed={record.id === selectedId}
                            onClick={() => select(record.id === selectedId ? null : record.id)}
                          >
                            {record.range || '调用方提供的变更文件'}
                          </button>
                          <div className="cell-sub">
                            {gateScope(record) === 'release' ? '发布前全量回归' : (record.repoPath || '未提供仓库路径')}
                          </div>
                        </td>
                        <td>
                          <span className="tag">{gateScopeLabel(record)}</span>{' '}
                          <Badge value={gateDecisionBadge(record.decision)}>{gateDecisionLabel(record.decision)}</Badge>
                          <div className="cell-sub">{gateReasonLabel(record.reason)}</div>
                        </td>
                        <td>
                          {record.caseIds.length} 条
                          {record.quarantinedCaseIds.length > 0 && (
                            <div className="cell-sub">另有 {record.quarantinedCaseIds.length} 条已隔离未纳入</div>
                          )}
                        </td>
                        <td>
                          {record.runId ? gateRunSummary(record) : <span className="muted">未创建执行</span>}
                        </td>
                        <td>
                          <span className="text-sm" title={formatDate(record.createdAt)}>{formatDate(record.createdAt)}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>
        </div>
        <DetailSide
          open={!!focus}
          onClose={() => select(null)}
          title={focus?.range || '门禁详情'}
          idle={
            <>
              <Panel title="门禁概览">
                <RailFacts
                  items={[
                    ['记录总数', total],
                    ['放行', records.filter((r) => r.decision === 'pass').length],
                    ['拦截', records.filter((r) => r.decision === 'fail').length],
                    ['超时 / 未等待', records.filter((r) => ['timeout', 'pending'].includes(r.decision)).length],
                  ]}
                />
              </Panel>
              <Panel title="选中一条看详情" className="grow">
                <div className="stack">
                  <p className="muted text-sm">点击记录行：右侧给出结论原因、命中能力（PR 变更）、用例清单与执行入口。</p>
                  <p className="muted text-sm">门禁由 CI 调用发起（radarctl gate / release-gate）；本页只读回看，不在页面上触发执行。</p>
                </div>
              </Panel>
            </>
          }
        >
          {focus && (
            <>
              <Panel title="结论">
                <div className="stack">
                  <div className="inline">
                    <span className="tag">{gateScopeLabel(focus)}</span>
                    <Badge value={gateDecisionBadge(focus.decision)}>{gateDecisionLabel(focus.decision)}</Badge>
                    <span className="tag">{gateReasonLabel(focus.reason)}</span>
                  </div>
                  <p className="text-sm">{focus.message}</p>
                  {focus.batchNo && <p className="muted text-sm">批次：{focus.batchNo}</p>}
                  {focus.runId && (
                    <Link className="btn small" to={`/runs/${focus.runId}`}>
                      <ShieldCheck size={13} /> 查看执行详情与失败定位
                    </Link>
                  )}
                </div>
              </Panel>
              {gateScope(focus) === 'change' && (
                <Panel title={`命中能力 · ${focus.matchedModules.length}`}>
                  {focus.matchedModules.length ? (
                    <div className="stack">
                      {focus.matchedModules.map((module) => (
                        <div key={module.moduleId} className="stack" style={{ gap: 2 }}>
                          <Link className="cell-title" to={`/capabilities/${module.moduleId}`}>
                            {module.moduleName || moduleName(module.moduleId)}
                          </Link>
                          <span className="muted text-sm">命中文件：{module.files.join('、')}</span>
                        </div>
                      ))}
                      {focus.dependentModules.length > 0 && (
                        <p className="muted text-sm">
                          下游依赖能力：{focus.dependentModules.map((m) => m.moduleName || moduleName(m.moduleId)).join('、')}
                        </p>
                      )}
                    </div>
                  ) : (
                    <p className="muted text-sm">变更未命中任何能力配置路径。</p>
                  )}
                </Panel>
              )}
              <Panel title={`${gateScope(focus) === 'release' ? '全量用例' : '受影响用例'} · ${focus.caseIds.length}`}>
                {focus.caseIds.length ? (
                  <ul className="stack" style={{ gap: 4 }}>
                    {focus.caseIds.map((id) => (
                      <li key={id}>
                        <Link className="text-sm" to={`/cases?sel=${id}`}>{caseTitle(id)}</Link>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p className="muted text-sm">
                    {gateScope(focus) === 'release' ? '范围内没有可自动执行的用例。' : '没有可自动执行的受影响用例。'}
                  </p>
                )}
                {focus.quarantinedCaseIds.length > 0 && (
                  <p className="muted text-sm">
                    已隔离（flaky）未纳入：{focus.quarantinedCaseIds.map(caseTitle).join('、')}
                  </p>
                )}
              </Panel>
              {gateScope(focus) === 'change' && (
                <Panel title={`变更文件 · ${focus.changedFiles.length}`}>
                  {focus.changedFiles.length ? (
                    <ul className="stack" style={{ gap: 2 }}>
                      {focus.changedFiles.map((file) => (
                        <li key={file} className="text-sm wrap">{file}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="muted text-sm">范围内没有文件改动。</p>
                  )}
                </Panel>
              )}
            </>
          )}
        </DetailSide>
      </div>
    </>
  );
}