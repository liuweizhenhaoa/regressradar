import { useEffect, useRef, useState } from 'react';
import { editSnapshot, jsonEditorValue } from './editingSafety';
import { Copy, Globe2, KeyRound, Pencil, Plus, ArrowLeftRight } from 'lucide-react';
import { api } from './api';
import { environmentPayload, errorMessage, formatDate, isDynamicVariable, parseStringMap, pretty, referencedVariables } from './domain';
import { StringMapRows } from './rowEditors';
import { useAction, useData, useStore } from './store';
import {
  Alert,
  Badge,
  Button,
  Code,
  DeleteButton,
  EditableTitle,
  Empty,
  FormFooter,
  Modal,
  MultiSelect,
  PageHeader,
  Panel,
  SelectField,
  TextArea,
  TextField,
  useUnsavedChanges,
} from './ui';
import type { ChangeLogEntry, Environment } from './types';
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
export function EnvironmentsPage() {
  const { environments, systems, cases } = useData();
  const { mutate, notify } = useStore();
  const [editing, setEditing] = useState<Environment | 'new' | null>(null);
  const [bulk, setBulk] = useState(false);
  const [cloning, setCloning] = useState('');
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
  const [owner, setOwner] = useState('');
  const filtered = environments.filter((e) => (owner === '__shared' ? !e.systemId : owner ? e.systemId === owner : true));
  const groups = [{ id: '__shared', name: '共享环境' }, ...systems.map((s) => ({ id: s.id, name: s.name }))]
    .map((g) => ({ ...g, envs: filtered.filter((e) => (g.id === '__shared' ? !e.systemId : e.systemId === g.id)) }))
    .filter((g) => g.envs.length);
  const card = (env: Environment) => {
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
    return (
      <Panel
        key={env.id}
        title={
          <span className="inline">
            <Globe2 size={16} />
            {env.name}
          </span>
        }
        extra={
          <span className="inline">
            <Badge>{env.systemId ? systems.find((s) => s.id === env.systemId)?.name || env.systemId : '共享'}</Badge>
            <Badge>{Object.keys(env.variables).length} 个变量</Badge>
          </span>
        }
      >
        <div className="stack">
          <EnvironmentPurpose name={env.name} />
          <div>
            <h3>Base URL</h3>
            <p className="mono text-sm wrap">{env.baseUrl || '未配置基础地址；相对 URL 无法确定目标'}</p>
          </div>
          <div className="inline">
            <Badge value={missing.length ? 'blocked' : undefined}>
              {missing.length
                ? `待补充变量 / 密钥：${missing.length} 项`
                : required.length
                  ? '引用名已配置 · 值未校验'
                  : '暂无用例引用待核对'}
            </Badge>
            <Badge>{env.baseUrl ? '已配置基础地址 · 连通性未验证' : '缺少基础地址'}</Badge>
          </div>
          {missing.length > 0 && (
            <Alert type="warning">
              环境未配置的引用名：{missing.join('、')}。也可能由场景上游提取或步骤变量提供，请按实际执行链路核对。
            </Alert>
          )}
          <p className="muted text-sm">
            按同归属 HTTP / 浏览器用例的静态引用检查，不代表执行一定可用；不校验密钥值、有效期及 Postman 脚本。
          </p>
          <Code value={env.variables} />
          {Object.values(env.variables).some((v) => v === '[REDACTED]') && (
            <p className="text-sm muted">[REDACTED] 表示敏感变量的真实值已隐藏，执行时仍使用原值；编辑环境时原样保留即可。</p>
          )}
          <div className="inline">
            <KeyRound size={14} className="muted" />
            <span className="text-sm muted">已保存密钥</span>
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
          <EnvironmentChangeLog entries={env.changeLog} />
          <div className="actions">
            <Button variant="small" onClick={() => setEditing(env)}>
              <Pencil size={13} />
              编辑环境
            </Button>
            <Button
              variant="small"
              busy={cloning === env.id}
              onClick={() => cloneEnvironment(env)}
              title="复制为新环境（名称加「副本」，不复制密钥）"
            >
              <Copy size={13} />
              复制
            </Button>
            <DeleteButton entity="environments" id={env.id} name={env.name} />
          </div>
        </div>
      </Panel>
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
      {environments.length ? (
        <div className="stack">
          <div className="toolbar">
            <SelectField
              label="筛选所属系统"
              value={owner}
              onChange={setOwner}
              options={[{ id: '__shared', name: '共享环境' }, ...systems]}
              placeholder="全部归属"
            />
          </div>
          {groups.length ? (
            groups.map((g) => (
              <section key={g.id} className="stack">
                <div className="inline">
                  <Globe2 size={15} className="muted" />
                  <strong>{g.name}</strong>
                  <Badge>{g.envs.length} 个环境</Badge>
                  {g.id === '__shared' && <span className="text-sm muted">所有系统可用</span>}
                </div>
                <div className="grid">{g.envs.map(card)}</div>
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
        </div>
      ) : (
        <Panel padded={false}>
          <Empty
            title="还没有执行环境"
            description="创建一个环境，配置 API 地址与变量，然后发起真实回归。"
            action={<Button onClick={() => setEditing('new')}>创建执行环境</Button>}
          />
        </Panel>
      )}
      {editing && <EnvironmentEditor item={editing === 'new' ? undefined : editing} onClose={() => setEditing(null)} />}
      {bulk && <BulkBaseUrlEditor onClose={() => setBulk(false)} />}
    </>
  );
}
