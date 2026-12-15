import { useEffect, useRef, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { ArrowLeft, Boxes, Component, Layers, Pencil, Plus, Zap } from 'lucide-react';
import { CaseEditor } from './CaseEditor';
import { QuickRun } from './QuickRun';
import { automationLabel, canExecuteCase, readSystemListFilters, splitList } from './domain';
import { useAction, useData, useStore } from './store';
import {
  Alert,
  Badge,
  Button,
  DeleteButton,
  DetailSide,
  EditableTitle,
  Empty,
  FormFooter,
  Modal,
  MultiSelect,
  PageHeader,
  Panel,
  RailFacts,
  SelectField,
  TextArea,
  TextField,
  useBackToList,
  useSelection,
} from './ui';
import type { Domain, Module, System, TestCase } from './types';
export function SystemEditor({ item, onClose }: { item?: System; onClose: () => void }) {
  const data = useData();
  const { save } = useStore();
  const action = useAction();
  const [form, setForm] = useState({
    name: item?.name || '',
    code: item?.code || '',
    owner: item?.owner || '',
    description: item?.description || '',
    dependencies: item?.dependencies || [],
    archived: item?.archived || false,
  });
  const patch = (key: string, value: unknown) => setForm((f) => ({ ...f, [key]: value }));
  return (
    <Modal
      title={item ? '编辑系统' : '新建系统'}
      heading={
        <EditableTitle
          value={form.name}
          onChange={(v) => patch('name', v)}
          label="系统名称"
          fallback="未命名系统"
          maxLength={120}
          disabled={action.busy}
        />
      }
      onClose={onClose}
      busy={action.busy}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void action.act(async () => {
            if (!form.name.trim() || !form.code.trim()) throw new Error('请点击顶部标题填写系统名称，并填写系统标识。');
            await save('systems', form, item?.id);
            onClose();
          });
        }}
      >
        <Alert>{action.error}</Alert>
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            <TextField
              label="系统标识 *"
              value={form.code}
              onChange={(v) => patch('code', v)}
              required
              placeholder="例如：trade-service"
              hint="建议小写字母、数字与连字符，例如 trade-service；用于搜索与展示。"
              wide
            />
            {form.code.trim() && !/^[a-z0-9-]+$/.test(form.code.trim()) && (
              <Alert type="warning">
                系统标识「{form.code.trim()}」包含中文、空格或特殊字符。仍可保存，但建议改为小写字母、数字与连字符（如
                trade-service），便于搜索、导出与跨系统引用。
              </Alert>
            )}
            {!item && <Alert type="info">保存后将自动创建默认域「核心域」，可稍后重命名或拆分。</Alert>}
            <details className="details" open={!!(item?.owner || item?.description || item?.dependencies.length)}>
              <summary>
                选填：负责人、描述与依赖
                {(form.owner || form.description || form.dependencies.length > 0) && <span className="details-count">已填写</span>}
              </summary>
              <div className="details-content stack">
                <TextField label="负责人" value={form.owner} onChange={(v) => patch('owner', v)} />
                <TextArea label="系统描述" value={form.description} onChange={(v) => patch('description', v)} />
                <MultiSelect
                  label="依赖系统"
                  options={data.systems.filter((s) => !s.archived && s.id !== item?.id)}
                  value={form.dependencies}
                  onChange={(v) => patch('dependencies', v)}
                  hint="当前系统依赖的上游系统；用于表达跨系统影响关系。"
                />
              </div>
            </details>
          </div>
        </fieldset>
        <FormFooter busy={action.busy} onClose={onClose} />
      </form>
    </Modal>
  );
}
export function DomainEditor({ item, systemId, onClose }: { item?: Domain; systemId?: string; onClose: () => void }) {
  const data = useData();
  const { save } = useStore();
  const action = useAction();
  const [name, setName] = useState(item?.name || '');
  const [system, setSystem] = useState(item?.systemId || systemId || '');
  const [description, setDescription] = useState(item?.description || '');
  return (
    <Modal
      title={item ? '编辑域' : '新建域'}
      heading={<EditableTitle value={name} onChange={setName} label="域名称" fallback="未命名域" maxLength={120} disabled={action.busy} />}
      onClose={onClose}
      busy={action.busy}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void action.act(async () => {
            if (!name.trim() || !system) throw new Error('请点击顶部标题填写域名称，并选择所属系统。');
            await save('domains', { name, systemId: system, description }, item?.id);
            onClose();
          });
        }}
      >
        <Alert>{action.error}</Alert>
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            <SelectField label="所属系统 *" value={system} onChange={setSystem} options={data.systems.filter((s) => !s.archived)} required />
            <TextArea
              label="域描述"
              value={description}
              onChange={setDescription}
              rows={2}
              hint="域是系统内的业务边界，例如「交易域」下挂下单、改价、取消等能力。"
            />
          </div>
        </fieldset>
        <FormFooter busy={action.busy} onClose={onClose} />
      </form>
    </Modal>
  );
}
export function CapabilityEditor({
  item,
  systemId,
  domainId,
  onClose,
}: {
  item?: Module;
  systemId?: string;
  domainId?: string;
  onClose: () => void;
}) {
  const data = useData();
  const { save } = useStore();
  const action = useAction();
  const [name, setName] = useState(item?.name || '');
  const [system, setSystem] = useState(item?.systemId || systemId || '');
  const [domain, setDomain] = useState(item?.domainId || domainId || '');
  const [paths, setPaths] = useState(item?.paths.join('\n') || '');
  const [deps, setDeps] = useState(item?.dependencies || []);
  return (
    <Modal
      title={item ? '编辑能力' : '新建能力'}
      heading={
        <EditableTitle value={name} onChange={setName} label="能力名称" fallback="未命名能力" maxLength={120} disabled={action.busy} />
      }
      onClose={onClose}
      busy={action.busy}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void action.act(async () => {
            if (!name.trim() || !system || !domain) throw new Error('请点击顶部标题填写能力名称，并选择所属系统与域。');
            await save('modules', { name, systemId: system, domainId: domain, paths: splitList(paths), dependencies: deps }, item?.id);
            onClose();
          });
        }}
      >
        <Alert>{action.error}</Alert>
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            <div className="form-grid">
              <SelectField
                label="所属系统 *"
                value={system}
                onChange={(v) => {
                  setSystem(v);
                  setDomain('');
                }}
                options={data.systems.filter((s) => !s.archived)}
                required
              />
              <SelectField
                label="所属域 *"
                value={domain}
                onChange={setDomain}
                options={data.domains
                  .filter((d) => d.systemId === system)
                  .map((d) => ({ id: d.id, name: `${data.systems.find((s) => s.id === d.systemId)?.name || '未知系统'} / ${d.name}` }))}
                required
                placeholder="选择域"
              />
            </div>
            <TextArea
              label="代码路径"
              value={paths}
              onChange={setPaths}
              mono
              hint="每行一个代码文件路径或前缀，例如 services/orders/create.py 或 src/orders/，支持通配符。不要填 URL：变更分析按代码路径匹配，URL 永远无法命中。"
            />
            {splitList(paths).some((p) => p.includes('://') || /^https?:/i.test(p.trim())) && (
              <Alert type="warning">
                代码路径里出现了 URL。变更分析按代码文件路径匹配（如 services/orders/create.py），URL
                无法命中任何变更，请改为代码路径或前缀。
              </Alert>
            )}
            <details className="details" open={!!item?.dependencies.length}>
              <summary>
                选填：依赖能力
                {deps.length > 0 && <span className="details-count">{deps.length} 项</span>}
              </summary>
              <div className="details-content stack">
                <MultiSelect
                  label="依赖能力"
                  options={data.modules
                    .filter((m) => m.id !== item?.id)
                    .map((m) => ({ id: m.id, name: `${data.systems.find((s) => s.id === m.systemId)?.name || '未知系统'} / ${m.name}` }))}
                  value={deps}
                  onChange={setDeps}
                />
              </div>
            </details>
          </div>
        </fieldset>
        <FormFooter busy={action.busy} onClose={onClose} />
      </form>
    </Modal>
  );
}
export function SystemsPage() {
  const data = useData();
  const { save } = useStore();
  const action = useAction();
  const [params, setParams] = useSearchParams();
  const { query, systemId: selected, domainId: domainSelected, showArchived } = readSystemListFilters(params);
  const [systemEdit, setSystemEdit] = useState<System | 'new' | null>(null);
  const [domainEdit, setDomainEdit] = useState<Domain | 'new' | null>(null);
  const [capabilityEdit, setCapabilityEdit] = useState<Module | 'new' | null>(null);
  const [capSel, selectCap] = useSelection();
  // 一个 ?sel= 同时服务系统 / 域 / 能力三张表：id 全局唯一，右栏按命中类型切换详情。
  const capFocus = capSel ? data.modules.find((m) => m.id === capSel) : undefined;
  const domainFocus = !capFocus && capSel ? data.domains.find((d) => d.id === capSel) : undefined;
  const systemFocus = !capFocus && !domainFocus && capSel ? data.systems.find((s) => s.id === capSel) : undefined;
  const update = (values: Record<string, string>) => {
    const next = new URLSearchParams(params);
    for (const [key, value] of Object.entries(values)) {
      if (value) next.set(key, value);
      else next.delete(key);
    }
    setParams(next, { replace: true, flushSync: true });
  };
  const activeSystems = data.systems.filter((s) => !s.archived);
  const archivedSystems = data.systems.length - activeSystems.length;
  const systems = (showArchived ? data.systems : activeSystems).filter((s) =>
    `${s.name} ${s.code} ${s.owner}`.toLowerCase().includes(query.trim().toLowerCase()),
  );
  const scopedSystems = systems.filter((s) => !selected || s.id === selected);
  const domains = data.domains.filter((d) => scopedSystems.some((s) => s.id === d.systemId));
  const capabilities = data.modules.filter(
    (m) => scopedSystems.some((s) => s.id === m.systemId) && (!domainSelected || m.domainId === domainSelected),
  );
  const systemName = (id: string) => data.systems.find((s) => s.id === id)?.name || '未知系统';
  const domainOptions = domains.map((d) => ({ id: d.id, name: `${systemName(d.systemId)} / ${d.name}` }));
  const sideTitle = capFocus
    ? `${systemName(capFocus.systemId)} / ${capFocus.name}`
    : domainFocus
      ? `${systemName(domainFocus.systemId)} / ${domainFocus.name}`
      : systemFocus?.name || '';
  const jumpToCapabilities = (systemId: string, domainId = '') => {
    update({ system: systemId, domain: domainId });
    document.getElementById('capability-directory')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };
  const archiveErrorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!action.error) return;
    archiveErrorRef.current?.focus();
    archiveErrorRef.current?.scrollIntoView({ block: 'center' });
  }, [action.error]);
  const toggleArchive = (s: System) =>
    void action.act(() =>
      save(
        'systems',
        {
          name: s.name,
          code: s.code,
          owner: s.owner,
          description: s.description,
          dependencies: s.dependencies,
          archived: !s.archived,
        },
        s.id,
      ),
    );
  return (
    <>
      <PageHeader
        eyebrow="资产登记"
        title="系统 · 域 · 能力"
        description="按「系统 → 域 → 能力」登记资产：域划分业务边界，能力登记代码路径，分支用例挂在能力下，场景再把能力组合成业务链路。"
        actions={
          <>
            <Button onClick={() => setDomainEdit('new')} disabled={!activeSystems.length}>
              <Plus size={14} />
              新建域
            </Button>
            <Button onClick={() => setCapabilityEdit('new')} disabled={!activeSystems.length}>
              <Plus size={14} />
              新建能力
            </Button>
            <Button variant="primary" onClick={() => setSystemEdit('new')}>
              <Plus size={14} />
              新建系统
            </Button>
          </>
        }
      />
      <div className="stack">
        {action.error && (
          <div className="banner" ref={archiveErrorRef} tabIndex={-1} aria-label="系统归档操作失败">
            <Alert>{action.error} 本次归档 / 恢复未确认成功，请核对系统状态后重试。</Alert>
          </div>
        )}
        <div className="toolbar">
          <TextField
            label="搜索系统"
            value={query}
            onChange={(v) => update({ q: v, system: '', domain: '' })}
            placeholder="系统名称、标识、负责人"
          />
          {archivedSystems > 0 && (
            <Button
              variant="ghost small"
              onClick={() => update({ archived: showArchived ? '' : '1' })}
              aria-pressed={showArchived}
            >
              {showArchived ? '隐藏已归档' : `显示已归档（${archivedSystems}）`}
            </Button>
          )}
        </div>
        <div className="md-columns">
          <div className="md-main">
            <Panel
              title={
                <span className="inline">
                  <Boxes size={15} />
                  系统目录
                </span>
              }
              extra={<span className="muted text-sm">{systems.length} 个系统 · 点击行在右侧看详情</span>}
              padded={false}
            >
              {systems.length ? (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>系统 / 标识</th>
                        <th>负责人</th>
                        <th>域 · 能力 · 用例</th>
                        <th>状态</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {systems.map((s) => (
                        <tr
                          key={s.id}
                          className={s.id === capSel ? 'row-selected' : ''}
                          onClick={(e) => {
                            if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                            selectCap(s.id === capSel ? null : s.id);
                          }}
                        >
                          <td>
                            <button
                              type="button"
                              className="cell-title"
                              aria-pressed={s.id === capSel}
                              onClick={() => selectCap(s.id === capSel ? null : s.id)}
                            >
                              {s.name}
                            </button>
                            <div className="cell-sub mono">{s.code}</div>
                          </td>
                          <td className="text-sm">{s.owner || '未设置'}</td>
                          <td className="text-sm">
                            {data.domains.filter((d) => d.systemId === s.id).length} /{' '}
                            {data.modules.filter((m) => m.systemId === s.id).length} /{' '}
                            {data.cases.filter((c) => c.systemId === s.id).length}
                          </td>
                          <td>{s.archived ? <Badge>已归档</Badge> : <span className="muted text-sm">在用</span>}</td>
                          <td>
                            <div className="table-actions">
                              <Button
                                variant="ghost small"
                                onClick={() => jumpToCapabilities(s.id)}
                                aria-label={`查看能力 ${s.name}`}
                              >
                                查看能力
                              </Button>
                              <Button variant="ghost small" onClick={() => setSystemEdit(s)} aria-label={`编辑系统 ${s.name}`}>
                                <Pencil size={13} />
                                编辑
                              </Button>
                              <Button
                                variant="ghost small"
                                disabled={action.busy}
                                onClick={() => toggleArchive(s)}
                                aria-label={`${s.archived ? '恢复' : '归档'}系统 ${s.name}`}
                              >
                                {s.archived ? '恢复' : '归档'}
                              </Button>
                              <DeleteButton entity="systems" id={s.id} name={s.name} />
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty
                  title={query ? '没有匹配的系统' : archivedSystems ? '当前没有在用系统' : '从第一个系统开始'}
                  description={
                    query
                      ? '创建系统后，可按域 → 能力建立资产结构，再导入用例并开展回归测试。'
                      : archivedSystems
                        ? '演示/历史系统已归档并从默认列表移出；归档保留用例与运行记录，可随时恢复。'
                        : '创建系统后，可按域 → 能力建立资产结构，再导入用例并开展回归测试。'
                  }
                  action={
                    !query &&
                    (archivedSystems && !showArchived ? (
                      <Button onClick={() => update({ archived: '1' })}>显示已归档（{archivedSystems}）</Button>
                    ) : (
                      <Button onClick={() => setSystemEdit('new')}>新建系统</Button>
                    ))
                  }
                />
              )}
            </Panel>
            <Panel
              title={
                <span className="inline">
                  <Layers size={15} />
                  域目录
                </span>
              }
              extra={<span className="muted text-sm">{domains.length} 个域 · 点击行在右侧看详情</span>}
              padded={false}
            >
              {domains.length ? (
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>域</th>
                        <th>所属系统</th>
                        <th>能力 / 分支用例</th>
                        <th>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {domains.map((d) => {
                        const caps = data.modules.filter((m) => m.domainId === d.id);
                        return (
                          <tr
                            key={d.id}
                            className={d.id === capSel ? 'row-selected' : ''}
                            onClick={(e) => {
                              if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                              selectCap(d.id === capSel ? null : d.id);
                            }}
                          >
                            <td>
                              <button
                                type="button"
                                className="cell-title"
                                aria-pressed={d.id === capSel}
                                onClick={() => selectCap(d.id === capSel ? null : d.id)}
                              >
                                {d.name}
                              </button>
                            </td>
                            <td>{data.systems.find((s) => s.id === d.systemId)?.name || '未知系统'}</td>
                            <td>
                              {caps.length} / {data.cases.filter((c) => caps.some((m) => m.id === c.moduleId)).length}
                            </td>
                            <td>
                              <div className="table-actions">
                                <Button
                                  variant="ghost small"
                                  onClick={() => jumpToCapabilities(d.systemId, d.id)}
                                  aria-label={`查看能力 ${systemName(d.systemId)} / ${d.name}`}
                                >
                                  查看能力
                                </Button>
                                <Button
                                  variant="ghost small"
                                  onClick={() => setDomainEdit(d)}
                                  aria-label={`编辑域 ${systemName(d.systemId)} / ${d.name}`}
                                >
                                  <Pencil size={13} />
                                  编辑
                                </Button>
                                <DeleteButton entity="domains" id={d.id} name={`${systemName(d.systemId)} / ${d.name}`} />
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty
                  title={query || selected ? '当前范围没有域' : '还没有域'}
                  description={
                    query || selected
                      ? '调整系统搜索或筛选，可查看其他系统下的域。'
                      : '域是系统内的业务边界；每个系统已自带一个默认域，可重命名或继续拆分。'
                  }
                  action={
                    query || selected ? (
                      <Button onClick={() => update({ q: '', system: '', domain: '' })}>清除筛选</Button>
                    ) : activeSystems.length ? (
                      <Button onClick={() => setDomainEdit('new')}>新建域</Button>
                    ) : undefined
                  }
                />
              )}
            </Panel>
            <div id="capability-directory">
              <Panel
                title={
                  <span className="inline">
                    <Component size={15} />
                    能力目录{selected && <Badge>{data.systems.find((s) => s.id === selected)?.name || selected}</Badge>}
                    {domainSelected && <Badge>{domainOptions.find((d) => d.id === domainSelected)?.name || domainSelected}</Badge>}
                  </span>
                }
                extra={<Link to="/impact">查看影响关系 →</Link>}
                padded={false}
              >
                <div className="panel-body">
                  <div className="form-grid">
                    <SelectField
                      label="筛选所属系统"
                      value={selected}
                      onChange={(v) => update({ system: v, domain: '' })}
                      options={systems}
                      placeholder={query ? '搜索结果内全部系统' : '全部系统'}
                    />
                    <SelectField
                      label="筛选所属域"
                      value={domainSelected}
                      onChange={(v) => update({ domain: v })}
                      options={domainOptions}
                      placeholder="全部域"
                    />
                  </div>
                </div>
                {capabilities.length ? (
                  <div className="table-scroll">
                    <table>
                      <thead>
                        <tr>
                          <th>能力</th>
                          <th>所属域</th>
                          <th>代码路径</th>
                          <th>依赖 / 分支用例</th>
                          <th>操作</th>
                        </tr>
                      </thead>
                      <tbody>
                        {capabilities.map((m) => (
                          <tr
                            key={m.id}
                            className={m.id === capSel ? 'row-selected' : ''}
                            onClick={(e) => {
                              if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
                              selectCap(m.id === capSel ? null : m.id);
                            }}
                          >
                            <td>
                              <button
                                type="button"
                                className="cell-title"
                                aria-pressed={m.id === capSel}
                                onClick={() => selectCap(m.id === capSel ? null : m.id)}
                              >
                                {systemName(m.systemId)} / {m.name}
                              </button>
                            </td>
                            <td>
                              {systemName(m.systemId)} / {data.domains.find((d) => d.id === m.domainId)?.name || '未归域'}
                            </td>
                            <td>
                              {m.paths.length ? (
                                m.paths.map((p) => (
                                  <div key={p} className="mono text-sm">
                                    {p}
                                  </div>
                                ))
                              ) : (
                                <span className="muted">未映射</span>
                              )}
                            </td>
                            <td>
                              {m.dependencies.length} /{' '}
                              <Link to={`/cases?module=${m.id}`}>{data.cases.filter((c) => c.moduleId === m.id).length}</Link>
                            </td>
                            <td>
                              <div className="table-actions">
                                <Link className="btn ghost small" to={`/capabilities/${m.id}`}>
                                  分支用例
                                </Link>
                                <Button
                                  variant="ghost small"
                                  onClick={() => setCapabilityEdit(m)}
                                  aria-label={`编辑能力 ${systemName(m.systemId)} / ${m.name}`}
                                >
                                  <Pencil size={13} />
                                  编辑
                                </Button>
                                <DeleteButton entity="modules" id={m.id} name={`${systemName(m.systemId)} / ${m.name}`} />
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <Empty
                    title={selected || domainSelected ? '该范围还没有能力' : '暂无能力'}
                    description="为域添加能力和代码路径，规则分析才能关联变更；分支用例随后挂在能力下。"
                    action={
                      selected && (
                        <Button onClick={() => setCapabilityEdit('new')}>
                          为「{data.systems.find((s) => s.id === selected)?.name || selected}」新建能力
                        </Button>
                      )
                    }
                  />
                )}
              </Panel>
            </div>
          </div>
          <DetailSide
            open={!!(capFocus || domainFocus || systemFocus)}
            onClose={() => selectCap(null)}
            title={sideTitle}
            idle={
              <>
                <Panel title="资产概览">
                  <RailFacts
                    items={[
                      ['系统', data.systems.length],
                      ['域', data.domains.length],
                      ['能力', data.modules.length],
                      ['分支用例', data.cases.length],
                    ]}
                  />
                </Panel>
                <Panel title="选中一条看详情" className="grow">
                  <div className="stack">
                    <p className="muted text-sm">
                      点击系统 / 域 / 能力任意一行：右侧给出该条完整概要、下级资产与编辑动作，不再跳整页。
                    </p>
                    <p className="muted text-sm">右栏标题旁的关闭按钮取消选中，回到这份概览；窄屏（≤1100）时详情改为侧滑抽屉。</p>
                  </div>
                </Panel>
              </>
            }
          >
            {capFocus && <CapabilitySide item={capFocus} onEdit={() => setCapabilityEdit(capFocus)} />}
            {domainFocus && (
              <DomainSide
                item={domainFocus}
                onEdit={() => setDomainEdit(domainFocus)}
                onJump={() => jumpToCapabilities(domainFocus.systemId, domainFocus.id)}
                onSelect={(id) => selectCap(id)}
              />
            )}
            {systemFocus && (
              <SystemSide
                item={systemFocus}
                onEdit={() => setSystemEdit(systemFocus)}
                onJump={() => jumpToCapabilities(systemFocus.id)}
                onToggleArchive={() => toggleArchive(systemFocus)}
                archiveBusy={action.busy}
                onSelect={(id) => selectCap(id)}
              />
            )}
          </DetailSide>
        </div>
      </div>
      {systemEdit && <SystemEditor item={systemEdit === 'new' ? undefined : systemEdit} onClose={() => setSystemEdit(null)} />}{' '}
      {domainEdit && (
        <DomainEditor item={domainEdit === 'new' ? undefined : domainEdit} systemId={selected} onClose={() => setDomainEdit(null)} />
      )}{' '}
      {capabilityEdit && (
        <CapabilityEditor
          item={capabilityEdit === 'new' ? undefined : capabilityEdit}
          systemId={selected}
          domainId={domainSelected}
          onClose={() => setCapabilityEdit(null)}
        />
      )}
    </>
  );
}
export function CapabilitySide({ item, onEdit }: { item: Module; onEdit?: () => void }) {
  const data = useData();
  const systemName = (id: string) => data.systems.find((s) => s.id === id)?.name || '未知系统';
  const branchCases = data.cases.filter((c) => c.moduleId === item.id);
  return (
    <>
      <Panel title="常用动作">
        <div className="stack">
          <Link className="btn primary" to={`/cases?module=${item.id}`}>
            <Zap size={14} />
            查看分支用例 · {branchCases.length} →
          </Link>
          {onEdit && (
            <Button onClick={onEdit}>
              <Pencil size={14} />
              编辑能力
            </Button>
          )}
          <div className="inline">
            <Link className="btn ghost small" to={`/capabilities/${item.id}`}>
              完整详情 <span aria-hidden="true">→</span>
            </Link>
            <DeleteButton entity="modules" id={item.id} name={`${systemName(item.systemId)} / ${item.name}`} />
          </div>
        </div>
      </Panel>
      <Panel title="能力概要">
        <RailFacts
          items={[
            ['所属系统', systemName(item.systemId)],
            ['所属域', data.domains.find((d) => d.id === item.domainId)?.name || '未归域'],
            ['代码路径', `${item.paths.length} 条`],
            ['依赖能力', `${item.dependencies.length} 个`],
            ['可执行用例', `${branchCases.filter(canExecuteCase).length} / ${branchCases.length}`],
          ]}
        />
      </Panel>
      <Panel title={`分支用例 · ${branchCases.length}`} className="grow">
        {branchCases.length ? (
          <div className="stack">
            {branchCases.slice(0, 6).map((c) => (
              <Link key={c.id} className="text-sm" to={`/cases?sel=${c.id}`}>
                {c.title} →
              </Link>
            ))}
            {branchCases.length > 6 && (
              <Link className="text-sm muted" to={`/cases?module=${item.id}`}>
                其余 {branchCases.length - 6} 条在用例库查看
              </Link>
            )}
          </div>
        ) : (
          <p className="muted text-sm">该能力还没有分支用例；在用例库新建或导入后挂到此能力。</p>
        )}
      </Panel>
      <Panel title="代码路径">
        {item.paths.length ? (
          <div className="stack">
            {item.paths.map((p) => (
              <span key={p} className="mono text-sm wrap">
                {p}
              </span>
            ))}
          </div>
        ) : (
          <p className="muted text-sm">未映射代码路径；规则分析无法通过文件匹配关联变更。</p>
        )}
      </Panel>
    </>
  );
}
/** 系统右栏：原卡片里的描述 / 负责人 / 依赖 / 资产计数全部保留，并给出下级域入口。 */
export function SystemSide({
  item,
  onEdit,
  onJump,
  onToggleArchive,
  archiveBusy,
  onSelect,
}: {
  item: System;
  onEdit: () => void;
  onJump: () => void;
  onToggleArchive: () => void;
  archiveBusy: boolean;
  onSelect: (id: string) => void;
}) {
  const data = useData();
  const domains = data.domains.filter((d) => d.systemId === item.id);
  const capabilities = data.modules.filter((m) => m.systemId === item.id);
  const branchCases = data.cases.filter((c) => c.systemId === item.id);
  return (
    <>
      <Panel title="常用动作">
        <div className="stack">
          <Button variant="primary" onClick={onJump}>
            <Component size={14} />
            在能力目录中筛选
          </Button>
          <div className="inline">
            <Button onClick={onEdit}>
              <Pencil size={14} />
              编辑系统
            </Button>
            <Button variant="ghost small" disabled={archiveBusy} onClick={onToggleArchive}>
              {item.archived ? '恢复' : '归档'}
            </Button>
          </div>
          <DeleteButton entity="systems" id={item.id} name={item.name} />
        </div>
      </Panel>
      <Panel title="系统概要">
        <div className="stack">
          <p className="muted text-sm wrap">{item.description || '尚未添加系统描述'}</p>
          <RailFacts
            items={[
              ['系统标识', <span className="mono">{item.code}</span>],
              ['负责人', item.owner || '未设置'],
              ['状态', item.archived ? <Badge>已归档</Badge> : <Badge>在用</Badge>],
              ['域 / 能力', `${domains.length} / ${capabilities.length}`],
              ['分支用例', `${branchCases.length} 个`],
            ]}
          />
        </div>
      </Panel>
      <Panel title="系统依赖">
        {item.dependencies.length ? (
          <div className="stack">
            {item.dependencies.map((id) => (
              <Link key={id} className="text-sm" to={`/systems?sel=${id}`}>
                {data.systems.find((s) => s.id === id)?.name || id} →
              </Link>
            ))}
          </div>
        ) : (
          <p className="muted text-sm">无依赖系统。</p>
        )}
      </Panel>
      <Panel title={`域 · ${domains.length}`} className="grow">
        {domains.length ? (
          <div className="stack">
            {domains.map((d) => (
              <button key={d.id} type="button" className="cell-title" onClick={() => onSelect(d.id)}>
                {d.name} · {data.modules.filter((m) => m.domainId === d.id).length} 个能力
              </button>
            ))}
          </div>
        ) : (
          <p className="muted text-sm">该系统还没有域；新建域后可继续登记能力与代码路径。</p>
        )}
      </Panel>
    </>
  );
}
/** 域右栏：描述与资产计数从行内移到这里，能力列表可直接切到能力详情。 */
export function DomainSide({
  item,
  onEdit,
  onJump,
  onSelect,
}: {
  item: Domain;
  onEdit: () => void;
  onJump: () => void;
  onSelect: (id: string) => void;
}) {
  const data = useData();
  const system = data.systems.find((s) => s.id === item.systemId);
  const caps = data.modules.filter((m) => m.domainId === item.id);
  const branchCases = data.cases.filter((c) => caps.some((m) => m.id === c.moduleId));
  return (
    <>
      <Panel title="常用动作">
        <div className="stack">
          <Button variant="primary" onClick={onJump}>
            <Component size={14} />
            在能力目录中筛选
          </Button>
          <Button onClick={onEdit}>
            <Pencil size={14} />
            编辑域
          </Button>
          <DeleteButton entity="domains" id={item.id} name={`${system?.name || '未知系统'} / ${item.name}`} />
        </div>
      </Panel>
      <Panel title="域概要">
        <div className="stack">
          <p className="muted text-sm wrap">{item.description || '未填写域描述'}</p>
          <RailFacts
            items={[
              ['所属系统', system ? <Link to={`/systems?sel=${system.id}`}>{system.name}</Link> : '未知系统'],
              ['能力', `${caps.length} 个`],
              ['分支用例', `${branchCases.length} 个`],
            ]}
          />
        </div>
      </Panel>
      <Panel title={`能力 · ${caps.length}`} className="grow">
        {caps.length ? (
          <div className="stack">
            {caps.map((m) => (
              <button key={m.id} type="button" className="cell-title" onClick={() => onSelect(m.id)}>
                {m.name} →
              </button>
            ))}
          </div>
        ) : (
          <p className="muted text-sm">该域还没有能力；登记代码路径后规则分析才能关联变更。</p>
        )}
      </Panel>
    </>
  );
}
export function CapabilityDetail() {
  const { id } = useParams();
  const data = useData();
  const navigate = useNavigate();
  const back = useBackToList('/systems');
  const [edit, setEdit] = useState(false);
  const [newCase, setNewCase] = useState(false);
  const [editCase, setEditCase] = useState<TestCase | null>(null);
  const [quick, setQuick] = useState<TestCase[] | null>(null);
  const item = data.modules.find((m) => m.id === id);
  if (!item)
    return (
      <Empty
        title="能力不存在或已删除"
        action={
          <Link className="btn" to="/systems">
            返回系统 · 域 · 能力
          </Link>
        }
      />
    );
  const system = data.systems.find((s) => s.id === item.systemId);
  const domain = data.domains.find((d) => d.id === item.domainId);
  const branches = data.cases.filter((c) => c.moduleId === item.id);
  const compositions = data.scenarios.filter((s) => s.steps.some((step) => branches.some((c) => c.id === step.caseId)));
  return (
    <>
      <div className="toolbar">
        <Button variant="ghost small" onClick={back}>
          <ArrowLeft size={14} />
          返回上一页
        </Button>
        <Link className="btn ghost small" to="/systems">
          前往系统 · 域 · 能力
        </Link>
      </div>
      <PageHeader
        eyebrow="能力"
        title={item.name}
        description={`${system?.name || '未知系统'} / ${domain?.name || '未归域'}`}
        actions={
          <>
            <DeleteButton entity="modules" id={item.id} name={item.name} onDeleted={() => navigate('/systems')} />
            <Button onClick={() => setEdit(true)}>
              <Pencil size={14} />
              编辑能力
            </Button>
            <Button variant="primary" onClick={() => setNewCase(true)}>
              <Plus size={14} />
              新建分支用例
            </Button>
            <Button onClick={() => setQuick(branches)} disabled={!branches.length} title="一步执行该能力的全部分支">
              <Zap size={14} />
              快速执行分支
            </Button>
          </>
        }
      />
      <div className="stack">
        <div className="inline">
          <Badge>{domain?.name || '未归域'}</Badge>
          <Badge>{branches.length} 个分支用例</Badge>
          <Badge>{branches.filter(canExecuteCase).length} 个可自动执行</Badge>
          <Badge>{compositions.length} 个组合场景</Badge>
        </div>
        <Panel
          title={`分支用例 · ${branches.length}`}
          extra={<span className="muted text-sm">同一能力的不同分支，例如成功 / 失败 / 边界</span>}
          padded={false}
        >
          {branches.length ? (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>分支用例</th>
                    <th>优先级</th>
                    <th>类型</th>
                    <th>执行方式</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {branches.map((c) => (
                    <tr key={c.id}>
                      <td>
                        <Link className="cell-title" to={`/cases/${c.id}`}>
                          {c.title}
                        </Link>
                      </td>
                      <td>
                        <Badge value={c.priority} />
                      </td>
                      <td>
                        <Badge>{c.type}</Badge>
                      </td>
                      <td>{canExecuteCase(c) ? <Badge>{automationLabel(c.automation)}</Badge> : <Badge>需人工处理</Badge>}</td>
                      <td>
                        <div className="table-actions">
                          <Button
                            variant="ghost small"
                            onClick={() => setQuick([c])}
                            aria-label={`快速执行 ${c.title}`}
                            title="快速执行（一步发起）"
                          >
                            <Zap size={13} />
                          </Button>
                          <Button variant="ghost small" onClick={() => setEditCase(c)} aria-label={`编辑用例 ${c.title}`}>
                            <Pencil size={13} />
                            编辑
                          </Button>
                          <DeleteButton entity="cases" id={c.id} name={c.title} />
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <Empty
              title="该能力还没有分支用例"
              description="为能力添加分支用例：一个分支验证一种业务情形，例如「余额支付成功」「余额不足」。"
              action={<Button onClick={() => setNewCase(true)}>新建分支用例</Button>}
            />
          )}
        </Panel>
        <div className="grid">
          <Panel title="代码路径与依赖">
            <div className="stack">
              {item.paths.length ? (
                item.paths.map((p) => (
                  <p className="mono wrap" key={p}>
                    {p}
                  </p>
                ))
              ) : (
                <p className="muted text-sm">未映射代码路径：变更分析将无法按路径命中该能力。</p>
              )}
              <dl className="details-list">
                <dt>依赖能力</dt>
                <dd>
                  {item.dependencies.map((dep) => (
                    <Link key={dep} className="tag" to={`/capabilities/${dep}`}>
                      {data.systems.find((s) => s.id === data.modules.find((m) => m.id === dep)?.systemId)?.name || '未知系统'} /{' '}
                      {data.modules.find((m) => m.id === dep)?.name || dep}
                    </Link>
                  ))}
                  {!item.dependencies.length && '无'}
                </dd>
              </dl>
            </div>
          </Panel>
          <Panel title={`被组合于场景 · ${compositions.length}`}>
            {compositions.length ? (
              <div className="stack">
                {compositions.map((s) => (
                  <Link key={s.id} to={`/scenarios/${s.id}`}>
                    {s.name} →
                  </Link>
                ))}
              </div>
            ) : (
              <p className="muted text-sm">该能力的分支尚未被场景组合。新建场景可把多个能力按顺序串成业务链路。</p>
            )}
          </Panel>
        </div>
      </div>
      {edit && <CapabilityEditor item={item} onClose={() => setEdit(false)} />}{' '}
      {newCase && <CaseEditor preset={{ systemId: item.systemId, moduleId: item.id }} onClose={() => setNewCase(false)} />}{' '}
      {editCase && <CaseEditor item={editCase} onClose={() => setEditCase(null)} />}{' '}
      {quick && (
        <QuickRun
          initial={{ name: `${item.name} · 分支回归`, caseIds: quick.map((c) => c.id), scenarioIds: [] }}
          onClose={() => setQuick(null)}
        />
      )}
    </>
  );
}
