import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { editSnapshot, jsonEditorValue } from './editingSafety';
import { Copy, Globe2, KeyRound, Pencil, Plus, ArrowLeftRight } from 'lucide-react';
import { api } from './api';
import { environmentPayload, errorMessage, formatDate, isDynamicVariable, parseStringMap, pretty, probeBadge, probeCellLabel, referencedVariables, relativeTime } from './domain';
import { StringMapRows } from './rowEditors';
import { useAction, useData, useStore } from './store';
import {
  Alert,
  Badge,
  Button,
  Code,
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
  useSelection,
  useUnsavedChanges,
} from './ui';
import type { ChangeLogEntry, Environment, EnvironmentProbe, TestCase } from './types';
function EnvironmentPurpose({ name }: { name: string }) {
  return /生产|prod/i.test(name) ? (
    <Alert type="warning">
      <strong>名称含生产 / prod：执行前请核实用途。</strong> 不能据此确认是真正生产环境；请确认地址、账号和可写数据范围，避免误操作。
    </Alert>
  ) : null;
}
function EnvironmentChangeLog({ entries }: { entries?: ChangeLogEntry[] }) {
  if (!entries?.length) return <p className="muted text-sm">变更记录：暂无（历史环境未记录操作人）。</p>;
  const latest = entries[entries.length - 1];
  return (
    <div className="stack">
      <div className="inline">
        <KeyRound size={14} className="muted" />
        <span className="text-sm">
          最近变更：<strong>{latest.actor}</strong> · {formatDate(latest.at)} · {latest.fields.join('、')}
        </span>
      </div>
      {entries.length > 1 && (
        <details className="details">
          <summary className="text-sm">查看全部 {entries.length} 条变更</summary>
          <div className="details-content">
            <ul className="text-sm">
              {entries
                .slice()
                .reverse()
                .map((entry, index) => (
                  <li key={index}>
                    {formatDate(entry.at)} · {entry.actor} · {entry.action} · {entry.fields.join('、')}
                  </li>
                ))}
            </ul>
          </div>
        </details>
      )}
    </div>
  );
}
export function EnvironmentEditor({
  item,
  onClose,
  onSaved,
}: {
  item?: Environment;
  onClose: () => void;
  onSaved?: (env: Environment) => void;
}) {
  const { save } = useStore();
  const action = useAction();
  const data = useData();
  const errorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!action.error || action.busy) return;
    errorRef.current?.focus();
    errorRef.current?.scrollIntoView({ block: 'center' });
  }, [action.error, action.busy]);
  const [name, setName] = useState(item?.name || '');
  const [systemId, setSystemId] = useState(item?.systemId || '');
  const [baseUrl, setBaseUrl] = useState(item?.baseUrl || '');
  const [variables, setVariables] = useState(pretty(item?.variables || {}));
  const [secrets, setSecrets] = useState('{}');
  const [deletions, setDeletions] = useState<string[]>([]);
  const [actor, setActor] = useState(() => localStorage.getItem('radar-operator') || '');
  const current = editSnapshot({
    name,
    systemId,
    baseUrl,
    variables: jsonEditorValue(variables),
    secrets: jsonEditorValue(secrets),
    deletions: [...deletions].sort(),
    actor,
  });
  const initial = useRef(current);
  const dirty = current !== initial.current;
  const releaseGuard = useUnsavedChanges(dirty, { busy: action.busy });
  return (
    <Modal
      title={item ? '编辑环境' : '新建环境'}
      heading={
        <EditableTitle value={name} onChange={setName} label="环境名称" fallback="未命名环境" maxLength={120} disabled={action.busy} />
      }
      onClose={onClose}
      busy={action.busy}
      dirty={dirty}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void action.act(async () => {
            if (!name.trim()) throw new Error('请点击顶部标题，填写环境名称。');
            if (baseUrl && !/^https?:\/\//i.test(baseUrl)) throw new Error('基础 URL 必须以 http:// 或 https:// 开头。');
            if (actor.trim()) localStorage.setItem('radar-operator', actor.trim());
            const body = environmentPayload(
              { name, systemId: systemId || null, baseUrl, variables: parseStringMap(variables, '环境变量'), actor: actor.trim() || null },
              secrets,
              deletions,
            );
            const saved = await save('environments', body, item?.id);
            releaseGuard();
            onSaved?.(saved);
            onClose();
          });
        }}
      >
        {action.error && (
          <div ref={errorRef} tabIndex={-1} aria-label="环境编辑错误">
            <Alert>{action.error}</Alert>
          </div>
        )}
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            <EnvironmentPurpose name={name} />
            <SelectField
              label="所属系统"
              value={systemId}
              onChange={setSystemId}
              options={data.systems.filter((s) => !s.archived)}
              placeholder="共享环境 · 所有系统可用"
            />
            <TextField
              label="基础 URL"
              value={baseUrl}
              onChange={setBaseUrl}
              placeholder="https://api.example.com"
              hint="HTTP 相对地址将基于此 URL 执行。"
            />
            <StringMapRows
              label="环境变量"
              value={variables}
              onChange={setVariables}
              namePlaceholder="变量名，如 orderId"
              valuePlaceholder="值，如 1001"
              addLabel="添加环境变量"
            />
            <TextArea
              label="环境变量 · JSON"
              value={variables}
              onChange={setVariables}
              mono
              json
              hint={'与上方表格同步。字符串键值对象，在用例中使用 {{variableName}} 引用。'}
            />
            {variables.includes('[REDACTED]') && (
              <Alert type="info">
                变量中的 [REDACTED] 是后端识别出的敏感值（如 token、password），真实值不会回显。保存时原样保留 [REDACTED]
                即保留原值；需要更换时建议把该变量移到下方密钥中，用例里继续用 {'{{变量名}}'} 引用。
              </Alert>
            )}
            <details className="details" open={!!item?.secretKeys?.length}>
              <summary>
                密钥：新增 / 替换 / 删除
                <span className="details-count">{item?.secretKeys?.length || 0} 个已保存</span>
              </summary>
              <div className="details-content stack">
                <Alert type="warning">
                  密钥值不会回显。下方只填写需要新增或替换的密钥；留空对象将保留已有值。不要将敏感值写入普通变量。
                </Alert>
                <StringMapRows
                  label="密钥"
                  value={secrets}
                  onChange={setSecrets}
                  nameLabel="密钥名"
                  valueLabel="新值"
                  namePlaceholder="密钥名，如 apiToken"
                  valuePlaceholder="新值，保存后不回显"
                  addLabel="添加密钥"
                />
                <TextArea
                  label="新增 / 替换密钥 · JSON"
                  value={secrets}
                  onChange={setSecrets}
                  mono
                  json
                  hint={'与上方表格同步。例如 {"apiToken":"new-value"}，保存后仅显示键名。'}
                />
                {!!item?.secretKeys?.length && (
                  <MultiSelect
                    label="删除已有密钥（勾选后随保存删除）"
                    options={item.secretKeys.map((id) => ({ id, name: id }))}
                    value={deletions}
                    onChange={setDeletions}
                  />
                )}
              </div>
            </details>
            <details className="details">
              <summary>
                选填：本次操作人
                {actor.trim() && <span className="details-count">已填写</span>}
              </summary>
              <div className="details-content stack">
                <TextField
                  label="本次操作人"
                  value={actor}
                  onChange={setActor}
                  placeholder="例如：张三 / CI 机器人"
                  hint="仅写入环境变更记录（操作人 + 时间 + 变更字段），不做身份认证；留空记为「未记录操作人」。"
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
interface BulkItem {
  id: string;
  name: string;
  from: string;
  to: string;
}
interface BulkResult {
  apply: boolean;
  count: number;
  applied?: number;
  items: BulkItem[];
  invalid: (BulkItem & { reason: string })[];
  warning?: string | null;
  actor?: string;
}
function BulkBaseUrlEditor({ onClose }: { onClose: () => void }) {
  const { mutate, notify } = useStore();
  const action = useAction();
  const [match, setMatch] = useState('host.docker.internal');
  const [replace, setReplace] = useState('127.0.0.1');
  const [actor, setActor] = useState(() => localStorage.getItem('radar-operator') || '');
  const [preview, setPreview] = useState<BulkResult | null>(null);
  return (
    <Modal title="批量修改环境基础地址" onClose={onClose} busy={action.busy}>
      <div className="stack">
        <Alert>{action.error}</Alert>
        <Alert type="info">
          只替换「匹配文本」在 baseUrl 中的字面内容，先预览将修改的环境清单，确认后才写回。独立容器内 127.0.0.1 / localhost
          指向容器自身；macOS Docker 访问宿主机请保留 host.docker.internal。
        </Alert>
        <div className="form-grid">
          <TextField
            label="匹配文本"
            value={match}
            onChange={(v) => {
              setMatch(v);
              setPreview(null);
            }}
            placeholder="host.docker.internal"
          />
          <TextField
            label="替换为"
            value={replace}
            onChange={(v) => {
              setReplace(v);
              setPreview(null);
            }}
            placeholder="127.0.0.1"
          />
        </div>
        <TextField
          label="本次操作人"
          value={actor}
          onChange={setActor}
          placeholder="例如：张三 / 迁移脚本"
          hint="写入每个环境变更记录的操作人字段，不做身份认证。"
        />
        <div className="actions">
          <Button
            busy={action.busy}
            onClick={() =>
              void action.act(async () => {
                if (actor.trim()) localStorage.setItem('radar-operator', actor.trim());
                setPreview(
                  await api<BulkResult>('/environments/bulk-update', {
                    method: 'POST',
                    body: { match, replace, actor: actor.trim() || null, apply: false },
                  }),
                );
              })
            }
          >
            预览影响范围
          </Button>
          {preview && preview.count > 0 && (
            <Button
              variant="danger"
              busy={action.busy}
              onClick={() =>
                void action.act(async () => {
                  if (!window.confirm(`确认批量修改 ${preview.count} 个环境的基础地址？此操作会立即影响真实执行目标。`)) return;
                  const result = await mutate<BulkResult>('/environments/bulk-update', {
                    match,
                    replace,
                    actor: actor.trim() || null,
                    apply: true,
                  });
                  notify(`已批量修改 ${result.applied || 0} 个环境的基础地址`);
                  onClose();
                })
              }
            >
              确认修改 {preview.count} 个环境
            </Button>
          )}
        </div>
        {preview?.warning && <Alert type="warning">{preview.warning}</Alert>}
        {preview && (
          <div className="stack">
            <div className="inline">
              <Badge>{preview.count} 个环境将变更</Badge>
              {preview.invalid.length > 0 && <Badge value="failed">{preview.invalid.length} 个跳过</Badge>}
            </div>
            {preview.items.length ? (
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th>环境</th>
                      <th>当前 baseUrl</th>
                      <th>变更后</th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.items.map((item) => (
                      <tr key={item.id}>
                        <td className="cell-title">{item.name}</td>
                        <td className="mono text-sm">{item.from}</td>
                        <td className="mono text-sm">{item.to}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <Empty title="没有匹配的环境" description="调整匹配文本后重新预览。" />
            )}
            {preview.invalid.length > 0 && (
              <Alert type="warning">{preview.invalid.map((item) => `${item.name}：${item.reason}`).join('；')}</Alert>
            )}
          </div>
        )}
      </div>
    </Modal>
  );
}
/** 同归属 HTTP / 浏览器用例的静态引用检查：列表只给结论，右栏给完整名单。 */
function envReferenceCheck(env: Environment, cases: TestCase[]) {
  const scoped = cases.filter((c) => (!env.systemId || c.systemId === env.systemId) && ['http', 'browser'].includes(c.automation));
  const required = [
    ...new Set(
      scoped.flatMap((c) =>
        referencedVariables({ request: c.request, assertions: c.assertions, browserSteps: c.browserSteps }).filter(
          (name) => !isDynamicVariable(name) && !c.extract.some((x) => x.name === name),
        ),
      ),
    ),
  ];
  const missing = required.filter((name) => !(env.secretKeys || []).includes(name) && !env.variables[name]?.trim());
  return { scoped, required, missing };
}
/** 右栏详情：原卡片里的全部字段与动作都搬到这里，列表只留名称 / 归属 / 变量密钥数 / 引用结论。 */
function EnvironmentSide({
  env,
  check,
  onEdit,
  onClone,
  cloning,
}: {
  env: Environment;
  check: ReturnType<typeof envReferenceCheck>;
  onEdit: () => void;
  onClone: () => void;
  cloning: boolean;
}) {
  const { systems } = useData();
  const { mutate, refresh } = useStore();
  const [probeBusy, setProbeBusy] = useState(false);
  const [probeError, setProbeError] = useState('');
  const [probeResult, setProbeResult] = useState<EnvironmentProbe | null>(null);
  useEffect(() => {
    setProbeResult(null);
    setProbeError('');
  }, [env.id]);
  const probe = probeResult || env.probe;
  async function runProbe() {
    if (probeBusy) return;
    setProbeBusy(true);
    setProbeError('');
    try {
      const result = await mutate<EnvironmentProbe>(`/environments/${encodeURIComponent(env.id)}/probe`, undefined, 'POST');
      setProbeResult(result);
      void refresh();
    } catch (e) {
      setProbeError(errorMessage(e));
    } finally {
      setProbeBusy(false);
    }
  }
  const ownerName = env.systemId ? systems.find((s) => s.id === env.systemId)?.name || env.systemId : '共享（所有系统可用）';
  const latest = env.changeLog?.length ? env.changeLog[env.changeLog.length - 1] : undefined;
  const redacted = Object.values(env.variables).some((v) => v === '[REDACTED]');
  return (
    <>
      <EnvironmentPurpose name={env.name} />
      <Panel title="常用动作">
        <div className="stack">
          <Button variant="primary" onClick={onEdit}>
            <Pencil size={14} />
            编辑环境
          </Button>
          <Button
            busy={probeBusy}
            disabled={!env.baseUrl}
            onClick={() => void runProbe()}
            title={env.baseUrl ? '只读探测基础地址是否可达，不发送密钥与业务数据' : '先配置基础地址再测试连接'}
          >
            <Globe2 size={14} />
            测试连接
          </Button>
          <div className="inline">
            <Button variant="ghost small" busy={cloning} onClick={onClone} title="复制为新环境（名称加「副本」，不复制密钥）">
              <Copy size={13} />
              复制
            </Button>
            <DeleteButton entity="environments" id={env.id} name={env.name} />
          </div>
          <Link className="btn ghost small" to={env.systemId ? `/cases?system=${env.systemId}` : '/cases'}>
            查看{env.systemId ? '归属系统' : '全部'}用例 <span aria-hidden="true">→</span>
          </Link>
        </div>
      </Panel>
      <Panel title="环境概要">
        <div className="stack">
          <RailFacts
            items={[
              ['归属', ownerName],
              ['普通变量', `${Object.keys(env.variables).length} 个`],
              ['已保存密钥', `${env.secretKeys?.length || 0} 项`],
              ['静态引用用例', `${check.scoped.length} 个`],
              ['最近变更', latest ? `${latest.actor} · ${formatDate(latest.at)}` : '暂无记录'],
            ]}
          />
          <div className="inline">
            <Badge value={check.missing.length ? 'blocked' : undefined}>
              {check.missing.length
                ? `待补充变量 / 密钥：${check.missing.length} 项`
                : check.required.length
                  ? '引用名已配置 · 值未校验'
                  : '暂无用例引用待核对'}
            </Badge>
            <Badge>{probeBadge(env.baseUrl, probe)}</Badge>
          </div>
        </div>
      </Panel>
      <Panel title="Base URL">
        <div className="stack">
          <p className="mono text-sm wrap">{env.baseUrl || '未配置基础地址；相对 URL 无法确定目标'}</p>
          {probeError && <Alert>连接测试请求失败：{probeError}</Alert>}
          {probe &&
            (probe.ok ? (
              <p className="text-sm">
                连通性正常：HTTP {probe.status} · {probe.latencyMs} ms ·{' '}
                <span title={formatDate(probe.at)}>{relativeTime(probe.at)}</span>
                。任何 HTTP 响应都说明网络可达；401/404 等属业务状态码。
              </p>
            ) : (
              <Alert type="warning">{probe.message || '无法连通目标地址：请确认目标服务已启动、端口正确。'}</Alert>
            ))}
          {!probe && !probeError && env.baseUrl && (
            <p className="muted text-sm">尚未测试连通性。点「测试连接」只读探测目标是否可达，不发送密钥与业务数据。</p>
          )}
        </div>
      </Panel>
      <Panel title="引用检查">
        <div className="stack">
          {check.missing.length > 0 && (
            <Alert type="warning">
              环境未配置的引用名：{check.missing.join('、')}。也可能由场景上游提取或步骤变量提供，请按实际执行链路核对。
            </Alert>
          )}
          <p className="text-sm wrap">
            用例引用名：{check.required.length ? check.required.join('、') : '暂无（该归属下没有用例引用变量）'}
          </p>
          <p className="muted text-sm">
            按同归属 HTTP / 浏览器用例的静态引用检查，不代表执行一定可用；不校验密钥值、有效期及 Postman 脚本。
          </p>
        </div>
      </Panel>
      <Panel title="环境变量">
        <div className="stack">
          <Code value={env.variables} />
          {redacted && (
            <p className="text-sm muted">[REDACTED] 表示敏感变量的真实值已隐藏，执行时仍使用原值；编辑环境时原样保留即可。</p>
          )}
        </div>
      </Panel>
      <Panel title="已保存密钥">
        <div className="stack">
          <div className="inline">
            <KeyRound size={14} className="muted" />
            {env.secretKeys?.length ? (
              env.secretKeys.map((k) => (
                <span className="tag" key={k}>
                  {k} · 已配置
                </span>
              ))
            ) : (
              <span className="text-sm muted">无</span>
            )}
          </div>
          <p className="muted text-sm">密钥只保存在服务端，页面不回显真实值；编辑时填写新值才会替换。</p>
        </div>
      </Panel>
      <Panel title="变更记录" className="grow">
        <EnvironmentChangeLog entries={env.changeLog} />
      </Panel>
    </>
  );
}
export function EnvironmentsPage() {
  const { environments, systems, cases } = useData();
  const { mutate, notify } = useStore();
  const [editing, setEditing] = useState<Environment | 'new' | null>(null);
  const [bulk, setBulk] = useState(false);
  const [cloning, setCloning] = useState('');
  const [probingIds, setProbingIds] = useState<string[]>([]);
  const [batchBusy, setBatchBusy] = useState(false);
  const [cloneError, setCloneError] = useState<{ item: Environment; message: string } | null>(null);
  const cloneErrorRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!cloneError) return;
    cloneErrorRef.current?.focus();
    cloneErrorRef.current?.scrollIntoView({ block: 'center' });
  }, [cloneError]);
  function cloneEnvironment(item: Environment) {
    if (cloning) return;
    setCloning(item.id);
    setCloneError(null);
    void (async () => {
      try {
        const copy = await mutate<Environment>(`/environments/${encodeURIComponent(item.id)}/clone`);
        notify(`已复制环境「${copy.name}」，密钥未复制`);
      } catch (e) {
        setCloneError({ item, message: errorMessage(e) });
      } finally {
        setCloning('');
      }
    })();
  }
  const [params, setParams] = useSearchParams();
  const owner = params.get('system') || '';
  const setOwner = (value: string) =>
    setParams(
      (previous) => {
        const next = new URLSearchParams(previous);
        if (value) next.set('system', value);
        else next.delete('system');
        return next;
      },
      { replace: true },
    );
  const [selectedId, select] = useSelection();
  const filtered = environments.filter((e) => (owner === '__shared' ? !e.systemId : owner ? e.systemId === owner : true));
  const focus = filtered.find((e) => e.id === selectedId);
  const groups = [{ id: '__shared', name: '共享环境' }, ...systems.map((s) => ({ id: s.id, name: s.name }))]
    .map((g) => ({ ...g, envs: filtered.filter((e) => (g.id === '__shared' ? !e.systemId : e.systemId === g.id)) }))
    .filter((g) => g.envs.length);
  const checks = useMemo(() => new Map(environments.map((e) => [e.id, envReferenceCheck(e, cases)])), [environments, cases]);
  const checkOf = (env: Environment) => checks.get(env.id) || envReferenceCheck(env, cases);
  const hasRedacted = environments.some((e) => Object.values(e.variables).some((v) => v === '[REDACTED]'));
  // 批量连通性测试：只读探测当前筛选内已配置基础地址的环境，并发 3，逐行回显。
  async function probeAll() {
    if (batchBusy) return;
    const targets = filtered.filter((e) => e.baseUrl);
    if (!targets.length) return;
    setBatchBusy(true);
    const queue = [...targets];
    let ok = 0;
    let bad = 0;
    let errs = 0;
    const worker = async () => {
      for (;;) {
        const env = queue.shift();
        if (!env) return;
        setProbingIds((ids) => [...ids, env.id]);
        try {
          const result = await mutate<EnvironmentProbe>(`/environments/${encodeURIComponent(env.id)}/probe`, undefined, 'POST');
          if (result.ok) ok += 1;
          else bad += 1;
        } catch {
          errs += 1;
        } finally {
          setProbingIds((ids) => ids.filter((id) => id !== env.id));
        }
      }
    };
    await Promise.all(Array.from({ length: Math.min(3, queue.length) }, worker));
    setBatchBusy(false);
    notify(`批量连通性测试完成：可达 ${ok} · 不可达 ${bad}${errs ? ` · 请求失败 ${errs}` : ''}（共 ${targets.length} 个环境）`);
  }
  const row = (env: Environment) => {
    const check = checkOf(env);
    return (
      <tr
        key={env.id}
        className={env.id === selectedId ? 'row-selected' : ''}
        onClick={(e) => {
          if ((e.target as HTMLElement).closest('a,button,input,summary,details,label')) return;
          select(env.id === selectedId ? null : env.id);
        }}
      >
        <td>
          <button
            type="button"
            className="cell-title"
            aria-pressed={env.id === selectedId}
            onClick={() => select(env.id === selectedId ? null : env.id)}
          >
            {env.name}
          </button>
          <div className="cell-sub mono wrap">{env.baseUrl || '未配置基础地址'}</div>
        </td>
        <td>
          <Badge>{env.systemId ? systems.find((s) => s.id === env.systemId)?.name || env.systemId : '共享'}</Badge>
        </td>
        <td className="text-sm">
          {Object.keys(env.variables).length} / {env.secretKeys?.length || 0}
        </td>
        <td>
          <Badge value={check.missing.length ? 'blocked' : undefined}>
            {check.missing.length ? `待补充 ${check.missing.length} 项` : check.required.length ? '引用名已配置' : '暂无引用'}
          </Badge>
        </td>
        <td>
          <Badge value={env.probe && !probingIds.includes(env.id) ? (env.probe.ok ? 'passed' : 'failed') : undefined}>
            <span title={env.probe ? `${probeBadge(env.baseUrl, env.probe)} · ${formatDate(env.probe.at)}` : undefined}>
              {probeCellLabel(env.baseUrl, env.probe, probingIds.includes(env.id))}
            </span>
          </Badge>
        </td>
        <td>
          <div className="table-actions">
            <details className="details">
              <summary>更多操作</summary>
              <div className="details-content stack">
                <Button
                  variant="ghost small"
                  busy={cloning === env.id}
                  onClick={() => cloneEnvironment(env)}
                  title="复制为新环境（名称加「副本」，不复制密钥）"
                >
                  <Copy size={13} />
                  复制
                </Button>
                <DeleteButton entity="environments" id={env.id} name={env.name} />
              </div>
            </details>
          </div>
        </td>
      </tr>
    );
  };
  return (
    <>
      <PageHeader
        eyebrow="执行配置"
        title="环境管理"
        description="告诉平台去哪里执行测试：服务地址、普通变量和密钥。环境可归属某个系统，发起回归时候选只含范围系统的环境与共享环境；密钥只保存在服务端，页面不会回显。"
        actions={
          <>
            <Button onClick={() => setBulk(true)} disabled={!environments.length}>
              <ArrowLeftRight size={14} />
              批量改地址
            </Button>
            <Button variant="primary" onClick={() => setEditing('new')}>
              <Plus size={14} />
              新建环境
            </Button>
          </>
        }
      />
      {cloneError && (
        <div className="banner" ref={cloneErrorRef} tabIndex={-1} aria-label="复制环境失败">
          <Alert
            action={
              <Button variant="small" busy={cloning === cloneError.item.id} onClick={() => cloneEnvironment(cloneError.item)}>
                重试复制
              </Button>
            }
          >
            复制环境「{cloneError.item.name}」未确认成功：{cloneError.message} 重试前请先确认是否已生成副本，避免重复环境。
          </Alert>
        </div>
      )}
      <div className="md-columns">
        <div className="md-main">
          {environments.length ? (
            <>
              <div className="toolbar">
                <SelectField
                  label="筛选所属系统"
                  value={owner}
                  onChange={setOwner}
                  options={[{ id: '__shared', name: '共享环境' }, ...systems]}
                  placeholder="全部归属"
                />
                <span className="muted text-sm">筛选内 {filtered.length} 个环境 · 点击行在右侧看完整配置</span>
                <Button
                  variant="small"
                  busy={batchBusy}
                  disabled={!filtered.some((e) => e.baseUrl)}
                  onClick={() => void probeAll()}
                  title="只读探测当前筛选内所有已配置基础地址的环境，不发送密钥与业务数据"
                >
                  <Globe2 size={13} />
                  测试全部连通性
                </Button>
              </div>
              {hasRedacted && (
                <p className="muted text-sm">
                  [REDACTED] 表示敏感变量的真实值已隐藏，执行时仍使用原值；编辑环境时原样保留即可。
                </p>
              )}
              {groups.length ? (
                groups.map((g) => (
                  <section key={g.id} className="stack">
                    <div className="inline">
                      <Globe2 size={15} className="muted" />
                      <strong>{g.name}</strong>
                      <Badge>{g.envs.length} 个环境</Badge>
                      {g.id === '__shared' && <span className="text-sm muted">所有系统可用</span>}
                    </div>
                    <Panel padded={false}>
                      <div className="table-scroll">
                        <table>
                          <thead>
                            <tr>
                              <th>环境 / 基础地址</th>
                              <th>归属</th>
                              <th>变量 / 密钥</th>
                              <th>引用检查</th>
                              <th>连通性</th>
                              <th>操作</th>
                            </tr>
                          </thead>
                          <tbody>{g.envs.map(row)}</tbody>
                        </table>
                      </div>
                    </Panel>
                  </section>
                ))
              ) : (
                <Panel padded={false}>
                  <Empty
                    title="该归属下还没有环境"
                    description="调整筛选条件，或新建环境时选择所属系统。"
                    action={<Button onClick={() => setEditing('new')}>新建环境</Button>}
                  />
                </Panel>
              )}
            </>
          ) : (
            <Panel padded={false}>
              <Empty
                title="还没有执行环境"
                description="创建一个环境，配置 API 地址与变量，然后发起真实回归。"
                action={<Button onClick={() => setEditing('new')}>创建执行环境</Button>}
              />
            </Panel>
          )}
        </div>
        <DetailSide
          open={!!focus}
          onClose={() => select(null)}
          title={focus?.name || ''}
          idle={
            <>
              <Panel title="环境概览">
                <RailFacts
                  items={[
                    ['环境总数', environments.length],
                    ['共享环境', environments.filter((e) => !e.systemId).length],
                    ['已配置地址', environments.filter((e) => e.baseUrl).length],
                    ['待补充引用', environments.filter((e) => checkOf(e).missing.length).length],
                  ]}
                />
              </Panel>
              <Panel title="选中一条看详情" className="grow">
                <div className="stack">
                  <p className="muted text-sm">点击环境行：右侧给出 Base URL、变量、密钥名、引用检查与变更记录，不再展开在卡片里。</p>
                  <p className="muted text-sm">窄屏（≤1100）时详情改为侧滑抽屉。</p>
                  <p className="muted text-sm">新建环境用右上角的主按钮；复制与删除在每行的「更多操作」里。</p>
                </div>
              </Panel>
            </>
          }
        >
          {focus && (
            <EnvironmentSide
              env={focus}
              check={checkOf(focus)}
              onEdit={() => setEditing(focus)}
              onClone={() => cloneEnvironment(focus)}
              cloning={cloning === focus.id}
            />
          )}
        </DetailSide>
      </div>
      {editing && <EnvironmentEditor item={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} />}
      {bulk && <BulkBaseUrlEditor onClose={() => setBulk(false)} />}
    </>
  );
}
