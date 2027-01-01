import { useEffect, useState } from 'react';
import { Building2, DatabaseBackup, KeyRound, Save, ShieldCheck, Trash2, UserRound } from 'lucide-react';
import { api } from './api';
import { DefectChannelSettings } from './DefectChannelSettings';
import { ReportSubscriptionPanel } from './ReportSubscriptions';
import { SelfCheckPanel } from './SelfCheck';
import { editSnapshot } from './editingSafety';
import type { Settings } from './types';
import { useAction, useData, useStore } from './store';
import { Alert, Badge, Button, Code, CopyButton, Modal, PageHeader, Panel, TextField, useUnsavedChanges } from './ui';
import { DemoProjectPanel } from './DemoProject';
interface CleanupItem {
  id: string;
  name: string;
  detail: string;
}
interface CleanupPlan {
  prefix: string;
  counts: Record<string, number>;
  total: number;
  objects: Record<string, CleanupItem[]>;
  blocked: { kind: string; id: string; name: string; reason: string }[];
  remaining: { systems: number; environments: number };
}
interface CleanupResult {
  deleted: Record<string, number>;
  total: number;
  remaining: { systems: number; environments: number };
  blocked: CleanupPlan['blocked'];
}
const KIND_LABELS: Record<string, string> = {
  systems: '系统',
  domains: '域',
  modules: '能力',
  cases: '用例',
  scenarios: '场景',
  environments: '环境',
  collections: 'Postman 集合',
  openapiDocs: 'OpenAPI 文档',
};
export function SettingsPage() {
  const data = useData();
  const { mutate } = useStore();
  const action = useAction();
  const healthAction = useAction();
  const pruneAction = useAction();
  const cleanupAction = useAction();
  const [enabled, setEnabled] = useState(data.settings.ai.enabled);
  const [baseUrl, setBaseUrl] = useState(data.settings.ai.baseUrl);
  const [model, setModel] = useState(data.settings.ai.model);
  const [apiKey, setApiKey] = useState('');
  const [saved, setSaved] = useState(false);
  const [health, setHealth] = useState<unknown>(null);
  const [pruneOpen, setPruneOpen] = useState(false);
  const [pruneResult, setPruneResult] = useState<number | null>(null);
  const [cleanupOpen, setCleanupOpen] = useState(false);
  const [cleanupPrefix, setCleanupPrefix] = useState('radar-verify-');
  const [cleanupPlan, setCleanupPlan] = useState<CleanupPlan | null>(null);
  const [cleanupResult, setCleanupResult] = useState<CleanupResult | null>(null);
  const [baseline, setBaseline] = useState(() => editSnapshot({ enabled, baseUrl, model }));
  const dirty = baseline !== editSnapshot({ enabled, baseUrl, model }) || apiKey !== '';
  const incoming = editSnapshot({ enabled: data.settings.ai.enabled, baseUrl: data.settings.ai.baseUrl, model: data.settings.ai.model });
  const [acknowledgedSettings, setAcknowledgedSettings] = useState(data.settings.ai);
  const hasNewSettings = data.settings.ai !== acknowledgedSettings;
  const conflict = hasNewSettings && incoming !== baseline && dirty && !action.busy;
  useEffect(() => {
    if (action.busy || dirty || !hasNewSettings) return;
    setAcknowledgedSettings(data.settings.ai);
    if (incoming === baseline) return;
    setEnabled(data.settings.ai.enabled);
    setBaseUrl(data.settings.ai.baseUrl);
    setModel(data.settings.ai.model);
    setBaseline(incoming);
    setSaved(false);
  }, [incoming, baseline, dirty, action.busy, hasNewSettings, data.settings.ai]);
  function loadLatest() {
    if (dirty && !window.confirm('载入最新配置将放弃当前未保存的修改与新填写的 API Key，确定继续吗？')) return;
    setEnabled(data.settings.ai.enabled);
    setBaseUrl(data.settings.ai.baseUrl);
    setModel(data.settings.ai.model);
    setApiKey('');
    setBaseline(incoming);
    setSaved(false);
    action.setError('');
  }
  useUnsavedChanges(dirty, { busy: action.busy || pruneAction.busy });
  return (
    <>
      <PageHeader eyebrow="工作区配置" title="工作区设置" description="日常配置模型分析；健康检查、历史清理与企业集成位于运维分组。" />
      <div className="stack">
        <DemoProjectPanel />
        <Panel title="日常 AI 配置" extra={<Badge value={data.settings.ai.enabled ? 'llm' : 'rules'} />}>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void action.act(async () => {
                if (conflict) throw new Error('服务端 AI 配置已更新，请载入最新配置后重新编辑。');
                setSaved(false);
                if (enabled && (!baseUrl.trim() || !model.trim())) throw new Error('启用模型时需要填写服务地址和模型名称。');
                if (baseUrl && !/^https?:\/\//i.test(baseUrl)) throw new Error('模型服务地址必须以 http:// 或 https:// 开头。');
                const { ai } = await mutate<Settings>(
                  '/settings',
                  { ai: { enabled, baseUrl, model, ...(apiKey.trim() ? { apiKey } : {}) } },
                  'PUT',
                );
                setAcknowledgedSettings(data.settings.ai);
                setEnabled(ai.enabled);
                setBaseUrl(ai.baseUrl);
                setModel(ai.model);
                setBaseline(editSnapshot({ enabled: ai.enabled, baseUrl: ai.baseUrl, model: ai.model }));
                setApiKey('');
                setSaved(true);
              });
            }}
          >
            <fieldset className="form-section" disabled={action.busy}>
              <div className="stack">
                <Alert>{action.error}</Alert>
                {conflict && (
                  <Alert type="warning" action={<Button onClick={loadLatest}>载入最新配置</Button>}>
                    服务端 AI 配置已更新，当前修改尚未保存。请载入最新配置后重新编辑。
                  </Alert>
                )}
                {saved && !dirty && <Alert type="success">AI 配置已保存到后端。</Alert>}
                <label className="check">
                  <input
                    type="checkbox"
                    checked={enabled}
                    onChange={(e) => {
                      setEnabled(e.target.checked);
                      setSaved(false);
                    }}
                  />
                  启用模型辅助影响分析
                </label>
                <p className="muted text-sm">
                  关闭时使用「规则分析（未启用模型）」。开启后调用所配置的真实模型服务，结果仍会标注实际来源。
                </p>
                <div className="form-grid">
                  <TextField
                    label="模型服务 Base URL"
                    value={baseUrl}
                    onChange={(v) => {
                      setBaseUrl(v);
                      setSaved(false);
                    }}
                    placeholder="https://api.example.com/v1"
                    required={enabled}
                  />
                  <TextField
                    label="模型名称"
                    value={model}
                    onChange={(v) => {
                      setModel(v);
                      setSaved(false);
                    }}
                    placeholder="服务提供方的模型标识"
                    required={enabled}
                  />
                </div>
                <TextField
                  label="API Key（新增 / 替换）"
                  type="password"
                  value={apiKey}
                  onChange={(v) => {
                    setApiKey(v);
                    setSaved(false);
                  }}
                  hint={
                    data.settings.ai.hasKey
                      ? '服务端已保存密钥。留空保留原值，密钥不会回显；本页不保存浏览器草稿。'
                      : '尚未保存密钥。启用模型分析前请配置 API Key；本页不保存浏览器草稿。'
                  }
                />
                <div className="inline">
                  <KeyRound size={14} className="muted" />
                  <span className="muted text-sm">密钥状态：{data.settings.ai.hasKey ? '已配置' : '未配置'}</span>
                </div>
                <Alert type="warning">启用外部模型后，分析所需的变更内容与用例上下文可能发送到该服务。请确认符合组织的数据处理要求。</Alert>
                <div className="actions">
                  <span className="muted text-sm" role="status">
                    {dirty ? '有未保存的修改' : '无未保存的修改'}
                  </span>
                  <Button type="submit" variant="primary" busy={action.busy} disabled={!dirty || conflict}>
                    <Save size={14} />
                    保存 AI 配置
                  </Button>
                </div>
              </div>
            </fieldset>
          </form>
        </Panel>
        <SelfCheckPanel />
        <ReportSubscriptionPanel />
        <DefectChannelSettings />
        <details className="details">
          <summary>运维与企业集成</summary>
          <div className="details-content stack">
            <section className="stack" aria-label="运行状态">
              <div className="inline">
                <h2>运行状态</h2>
                <Badge>{data.mode === 'local' ? '本地模式' : '独立部署'}</Badge>
              </div>
              <p className="muted text-sm">前后端通过同源 /api 通信。开发模式由 Vite 转发，生产构建由 Python 服务提供。</p>
              <Alert>{healthAction.error}</Alert>
              <div>
                <Button busy={healthAction.busy} onClick={() => void healthAction.act(async () => setHealth(await api('/health')))}>
                  检查后端健康状态
                </Button>
              </div>
              {health !== null && <Code value={health} />}
              <div className="ops-row">
                <DatabaseBackup size={15} className="muted" />
                <div>
                  <h3>备份与恢复</h3>
                  <p className="muted text-sm">
                    {data.mode === 'local'
                      ? '本地模式：用 scripts/backup.py 在线备份 SQLite；恢复前需停止服务。以下命令可直接复制。'
                      : '独立部署：用 pg_dump / pg_restore 备份 compose 的 postgres 数据卷（服务名 db，库与用户均为 radar）。以下命令可直接复制。'}
                  </p>
                  <div className="stack">
                    {(data.mode === 'local'
                      ? [
                          {
                            label: '在线备份',
                            cmd: 'python scripts/backup.py --data-dir .data --output backups/radar.db',
                            note: '在仓库根目录执行；省略 --output 时默认写入 backups/radar-时间戳.db。',
                          },
                          {
                            label: '恢复备份',
                            cmd: 'python scripts/backup.py --data-dir .data --restore backups/radar.db',
                            note: '恢复前先停止服务，避免与正在写入的连接冲突。',
                          },
                        ]
                      : [
                          {
                            label: '备份数据卷',
                            cmd: 'docker compose exec -T db pg_dump -U radar -d radar -Fc > backups/radar.dump',
                            note: '在 compose.yaml 所在目录执行；db / radar 来自 compose 的服务名与 POSTGRES_DB、POSTGRES_USER。',
                          },
                          {
                            label: '恢复备份',
                            cmd: 'docker compose stop api\ndocker compose exec -T db pg_restore -U radar -d radar --clean --if-exists < backups/radar.dump\ndocker compose start api',
                            note: '先停 api 再恢复，避免连接占用；--clean --if-exists 会覆盖库中同名对象。',
                          },
                        ]
                    ).map((entry) => (
                      <div className="stack" key={entry.label}>
                        <div className="copy-row">
                          <span className="compare-label">{entry.label}</span>
                          <CopyButton text={entry.cmd} label={`复制${entry.label}`} />
                        </div>
                        <Code value={entry.cmd} />
                        <p className="field-hint">{entry.note}</p>
                      </div>
                    ))}
                  </div>
                </div>
              </div>
              <div className="ops-row">
                <Trash2 size={15} className="muted" />
                <div className="stack">
                  <div>
                    <h3>历史执行清理</h3>
                    <p className="muted text-sm">删除 90 天前已完成的执行记录与报告，进行中与排队任务不受影响。</p>
                  </div>
                  <div className="inline">
                    <Button
                      variant="small"
                      onClick={() => {
                        pruneAction.setError('');
                        setPruneOpen(true);
                        setPruneResult(null);
                      }}
                    >
                      清理历史执行
                    </Button>
                    {pruneResult !== null && <span className="text-sm text-success">已清理 {pruneResult} 条历史执行记录。</span>}
                  </div>
                </div>
              </div>
              <div className="ops-row">
                <Trash2 size={15} className="muted" />
                <div className="stack">
                  <div>
                    <h3>验收残留清理</h3>
                    <p className="muted text-sm">
                      识别前缀匹配且没有被真实资产、变更或执行记录引用的系统 / 域 / 能力 / 用例 / 场景 / 环境 /
                      集合，先预览清单再删除；执行记录永不删除。
                    </p>
                  </div>
                  <div className="inline">
                    <Button
                      variant="small"
                      onClick={() => {
                        cleanupAction.setError('');
                        setCleanupOpen(true);
                        setCleanupPlan(null);
                        setCleanupResult(null);
                      }}
                    >
                      预览并清理
                    </Button>
                    {cleanupResult && (
                      <span className="text-sm text-success">
                        已删除 {cleanupResult.total} 个对象；剩余系统 {cleanupResult.remaining.systems} / 环境{' '}
                        {cleanupResult.remaining.environments}。
                      </span>
                    )}
                  </div>
                </div>
              </div>
            </section>
            <div className="divider" />
            <section className="stack" aria-label="企业集成">
              <div className="inline">
                <h2>企业集成</h2>
                <Badge>预留 / 未接入</Badge>
              </div>
              {[
                { icon: UserRound, title: '统一身份', description: '公司 SSO / 身份目录待接入。当前不提供虚构登录入口。' },
                { icon: ShieldCheck, title: '角色与权限', description: '角色映射与访问策略待公司授权服务接入。' },
                { icon: Building2, title: '审计留痕', description: '企业操作审计接口预留，尚未接入审计平台。' },
              ].map(({ icon: Icon, title, description }) => (
                <div className="ops-row" key={title}>
                  <Icon size={17} className="muted" />
                  <div>
                    <h3>{title}</h3>
                    <p className="muted text-sm">{description}</p>
                  </div>
                </div>
              ))}
              <Alert type="warning">当前工作区不具备企业身份鉴权与权限隔离，请勿将其当作已启用的安全控制。</Alert>
            </section>
          </div>
        </details>
      </div>
      {pruneOpen && (
        <Modal title="清理历史执行" onClose={() => setPruneOpen(false)} busy={pruneAction.busy}>
          <div className="stack">
            <Alert>{pruneAction.error}</Alert>
            <Alert type="warning">将永久删除 90 天前已完成（通过 / 失败 / 错误 / 取消）的执行记录及其报告，无法撤销。</Alert>
            <div className="actions">
              <Button variant="ghost" disabled={pruneAction.busy} onClick={() => setPruneOpen(false)}>
                取消
              </Button>
              <Button
                variant="danger"
                busy={pruneAction.busy}
                onClick={() =>
                  void pruneAction.act(async () => {
                    const result = await mutate<{ deleted: number }>('/runs/prune', { olderThanDays: 90 });
                    setPruneResult(result.deleted);
                    setPruneOpen(false);
                  })
                }
              >
                确认清理
              </Button>
            </div>
          </div>
        </Modal>
      )}
      {cleanupOpen && (
        <Modal title="验收残留清理" onClose={() => setCleanupOpen(false)} busy={cleanupAction.busy}>
          <div className="stack">
            <Alert>{cleanupAction.error}</Alert>
            <TextField
              label="系统 code 前缀"
              value={cleanupPrefix}
              onChange={(v) => {
                setCleanupPrefix(v);
                setCleanupPlan(null);
                setCleanupResult(null);
              }}
              hint="只处理 code 以此前缀开头的残留系统，以及指向这些系统的域 / 能力 / 用例 / 场景 / 环境 / Postman 集合。"
            />
            <div className="actions">
              <Button
                busy={cleanupAction.busy}
                onClick={() =>
                  void cleanupAction.act(async () =>
                    setCleanupPlan(await mutate<CleanupPlan>('/maintenance/cleanup', { prefix: cleanupPrefix, apply: false })),
                  )
                }
              >
                预览将删除的对象
              </Button>
              {cleanupPlan && cleanupPlan.total > 0 && (
                <Button
                  variant="danger"
                  busy={cleanupAction.busy}
                  onClick={() =>
                    void cleanupAction.act(async () => {
                      if (!window.confirm(`确认删除 ${cleanupPlan.total} 个验收残留对象？执行记录与真实资产会保留。`)) return;
                      const result = await mutate<CleanupResult>('/maintenance/cleanup', { prefix: cleanupPrefix, apply: true });
                      setCleanupResult(result);
                      setCleanupPlan(null);
                    })
                  }
                >
                  确认清理 {cleanupPlan.total} 个对象
                </Button>
              )}
            </div>
            {cleanupResult && (
              <Alert type="success">
                清理完成：共删除 {cleanupResult.total} 个对象。剩余系统 {cleanupResult.remaining.systems} 个、环境{' '}
                {cleanupResult.remaining.environments} 个。
              </Alert>
            )}
            {cleanupPlan && (
              <div className="stack">
                <div className="inline">
                  <Badge>{cleanupPlan.total} 个对象将删除</Badge>
                  <span className="text-sm muted">
                    剩余系统 {cleanupPlan.remaining.systems} / 环境 {cleanupPlan.remaining.environments}
                  </span>
                </div>
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>类型</th>
                        <th>数量</th>
                        <th>对象</th>
                      </tr>
                    </thead>
                    <tbody>
                      {Object.entries(cleanupPlan.counts)
                        .filter(([, count]) => count > 0)
                        .map(([kind, count]) => (
                          <tr key={kind}>
                            <td>{KIND_LABELS[kind] || kind}</td>
                            <td>{count}</td>
                            <td className="text-sm">
                              {cleanupPlan.objects[kind]
                                .slice(0, 6)
                                .map((item) => item.name)
                                .join('、')}
                              {count > 6 ? ` 等 ${count} 个` : ''}
                            </td>
                          </tr>
                        ))}
                    </tbody>
                  </table>
                </div>
                {cleanupPlan.blocked.length > 0 && (
                  <Alert type="warning">
                    以下对象被真实资产或执行记录引用，本次保留：
                    {cleanupPlan.blocked
                      .slice(0, 8)
                      .map((item) => `${item.name}（${item.reason}）`)
                      .join('；')}
                    {cleanupPlan.blocked.length > 8 ? ` 等 ${cleanupPlan.blocked.length} 项` : ''}
                  </Alert>
                )}
              </div>
            )}
          </div>
        </Modal>
      )}
    </>
  );
}
