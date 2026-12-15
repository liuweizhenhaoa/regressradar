import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, Network, Play } from 'lucide-react';
import { useData } from './store';
import { Badge, Empty, PageHeader, Panel, SelectField } from './ui';
export function ImpactPage() {
  const data = useData();
  const [params, setParams] = useSearchParams();
  // 默认不自动聚焦第一个能力：未选择时给空闲态，选择结果写进 URL，刷新/回退可恢复。
  const moduleId = params.get('module') || '';
  const modules = data.modules.filter((m) => moduleId === 'all' || m.id === moduleId);
  const moduleOptions = data.modules.map((m) => ({
    id: m.id,
    name: `${data.systems.find((s) => s.id === m.systemId)?.name || '未知系统'} / ${m.name}`,
  }));
  return (
    <>
      <PageHeader
        eyebrow="依赖地图"
        title="影响关系"
        description="查看系统、域、能力、分支用例之间的真实关联：改了某个能力，哪些分支用例和组合场景会受影响，一目了然。"
        actions={
          <>
            <Link className="btn ghost" to="/systems">
              维护系统 · 域 · 能力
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
            label="聚焦能力"
            value={moduleId === 'all' || modules.length ? moduleId : ''}
            onChange={(v) => {
              const next = new URLSearchParams(params);
              if (v) next.set('module', v);
              else next.delete('module');
              setParams(next);
            }}
            options={[...moduleOptions, { id: 'all', name: '查看全部能力' }]}
            placeholder="选择聚焦能力"
          />
        </div>
        {!data.modules.length ? (
          <Panel padded={false}>
            <Empty
              title="还没有可展示的影响关系"
              description="先创建系统、域和能力，并把分支用例关联到能力。"
              action={
                <Link className="btn" to="/systems">
                  建立映射
                </Link>
              }
            />
          </Panel>
        ) : !moduleId ? (
          <Panel padded={false}>
            <Empty
              title="选择要聚焦的能力"
              description={`共 ${data.modules.length} 个能力。选一个能力看它的直接用例、业务链路与上下游依赖，或一次查看全部能力。`}
              action={
                <Link className="btn" to="/impact?module=all">
                  查看全部能力
                </Link>
              }
            />
          </Panel>
        ) : modules.length ? (
          modules.map((m) => {
            const system = data.systems.find((s) => s.id === m.systemId);
            const domain = data.domains.find((d) => d.id === m.domainId);
            const cases = data.cases.filter((c) => c.moduleId === m.id);
            const scenarios = data.scenarios.filter((s) => s.steps.some((step) => cases.some((c) => c.id === step.caseId)));
            const downstream = data.modules.filter((x) => x.dependencies.includes(m.id));
            return (
              <Panel
                key={m.id}
                title={
                  <span className="inline">
                    <Network size={15} />
                    {system?.name || '未知系统'} / {m.name}
                  </span>
                }
                extra={<Badge>{cases.length} 个直接用例</Badge>}
              >
                <div className="stack">
                  <div className="relationship">
                    <div className="relationship-node">
                      <div className="eyebrow">Capability</div>
                      <h3>{m.name}</h3>
                      <p className="text-sm muted">{domain?.name || '未归域'}</p>
                      {m.paths.length ? (
                        m.paths.map((p) => (
                          <p className="mono wrap" key={p}>
                            {p}
                          </p>
                        ))
                      ) : (
                        <p>未配置代码路径</p>
                      )}
                    </div>
                    <ArrowRight className="relationship-arrow" size={20} />
                    <div className="relationship-node">
                      <div className="eyebrow">Test cases</div>
                      <h3>直接验证 · {cases.length}</h3>
                      {cases.map((c) => (
                        <Link className="flow-link" key={c.id} to={`/cases?sel=${c.id}`}>
                          {c.title}
                        </Link>
                      ))}
                      {!cases.length && <p>尚未关联用例</p>}
                    </div>
                    <ArrowRight className="relationship-arrow" size={20} />
                    <div className="relationship-node">
                      <div className="eyebrow">Scenarios</div>
                      <h3>业务链路 · {scenarios.length}</h3>
                      {scenarios.map((s) => (
                        <Link className="flow-link" key={s.id} to={`/scenarios?sel=${s.id}`}>
                          {s.name}
                        </Link>
                      ))}
                      {!scenarios.length && <p>尚未被场景引用</p>}
                    </div>
                  </div>
                  <dl className="details-list">
                    <dt>上游能力依赖</dt>
                    <dd>
                      {m.dependencies.map((id) => (
                        <Link key={id} className="tag" to={`/impact?module=${id}`}>
                          {moduleOptions.find((x) => x.id === id)?.name || id}
                        </Link>
                      ))}
                      {!m.dependencies.length && '无'}
                    </dd>
                    <dt>下游依赖者</dt>
                    <dd>
                      {downstream.map((x) => (
                        <Link className="tag" to={`/impact?module=${x.id}`} key={x.id}>
                          {moduleOptions.find((option) => option.id === x.id)?.name || x.name}
                        </Link>
                      ))}
                      {!downstream.length && '无'}
                    </dd>
                    <dt>系统依赖</dt>
                    <dd>{system?.dependencies.map((id) => data.systems.find((s) => s.id === id)?.name || id).join('、') || '无'}</dd>
                  </dl>
                  {cases.length > 0 && (
                    <div>
                      <Link className="btn accent small" to={`/regression?cases=${cases.map((c) => c.id).join(',')}`}>
                        <Play size={13} />
                        带这些用例发起回归
                      </Link>
                    </div>
                  )}
                </div>
              </Panel>
            );
          })
        ) : (
          <Empty
            title="能力不存在"
            description="链接中的能力已删除或无效，请重新选择能力；不会自动切换到其他用例范围。"
            action={
              <Link className="btn" to="/impact?module=all">
                显示全部能力
              </Link>
            }
          />
        )}
      </div>
    </>
  );
}
