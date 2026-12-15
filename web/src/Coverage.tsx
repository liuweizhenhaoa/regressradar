import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Boxes, Component, Layers, Play } from 'lucide-react';
import { api } from './api';
import { coverageRollup, errorMessage, formatDate } from './domain';
import type { CoverageStat } from './domain';
import { useData } from './store';
import { CapabilitySide } from './Systems';
import { Alert, Badge, Button, DetailSide, Empty, Loading, PageHeader, Panel, RailFacts, SelectField, useSelection } from './ui';

interface CoverageResponse {
  days: number;
  since: string;
  environmentId?: string | null;
  runCount: number;
  capabilities: Record<string, CoverageStat>;
}

export function CoveragePage() {
  const data = useData();
  const [params, setParams] = useSearchParams();
  const [capSel, selectCap] = useSelection();
  const capFocus = capSel ? data.modules.find((m) => m.id === capSel) : undefined;
  const days = ['7', '14', '30'].includes(params.get('days') || '') ? params.get('days')! : '7';
  const systemId = params.get('system') || '';
  const domainId = params.get('domain') || '';
  const environmentId = params.get('environment') || '';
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
          </>
        )}
      </div>
    </>
  );
}
