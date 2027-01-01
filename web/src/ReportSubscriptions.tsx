import { useEffect, useState } from 'react';
import { api } from './api';
import { errorMessage, formatDate } from './domain';
import { useAction, useData, useStore } from './store';
import type { ReportSubscription, ReportSubscriptionsResponse, SmtpSettings } from './types';
import { Alert, Badge, Button, FormFooter, Loading, Modal, Panel, SelectField, TextField } from './ui';

const KIND_LABELS: Record<string, string> = { webhook: 'Webhook', email: '邮件' };
const ON_RESULT_OPTIONS = [
  { id: 'always', name: '每次执行' },
  { id: 'failed', name: '仅失败时' },
  { id: 'success', name: '仅通过时' },
];

interface FormState {
  name: string;
  kind: 'webhook' | 'email';
  target: string;
  suiteId: string;
  onResult: 'always' | 'failed' | 'success';
  token: string;
  enabled: boolean;
}

const emptyForm = (): FormState => ({
  name: '', kind: 'webhook', target: '', suiteId: '', onResult: 'always', token: '', enabled: true,
});

export function ReportSubscriptionPanel() {
  const data = useData();
  const { notify } = useStore();
  const action = useAction();
  const smtpAction = useAction();
  const [state, setState] = useState<ReportSubscriptionsResponse | null>(null);
  const [loadError, setLoadError] = useState('');
  const [editor, setEditor] = useState<ReportSubscription | 'new' | null>(null);
  const editing = editor && editor !== 'new' ? editor : null;
  const [form, setForm] = useState<FormState>(emptyForm);
  const [smtp, setSmtp] = useState<SmtpSettings>({ host: '', port: 465, user: '', fromAddr: '', useTls: true, enabled: false, hasPassword: false });
  const [smtpPassword, setSmtpPassword] = useState('');
  const [busyId, setBusyId] = useState('');

  async function load() {
    setLoadError('');
    try {
      const next = await api<ReportSubscriptionsResponse>('/report-subscriptions');
      setState(next);
      setSmtp(next.smtp);
    } catch (err) {
      setLoadError(errorMessage(err));
    }
  }
  useEffect(() => { void load(); }, [data.runCounts.total]);

  function openCreate() {
    setEditor('new');
    setForm(emptyForm());
  }
  function openEdit(item: ReportSubscription) {
    setEditor(item);
    setForm({ name: item.name, kind: item.kind, target: item.target, suiteId: item.suiteId,
              onResult: item.onResult, token: '', enabled: item.enabled });
  }

  function validate(): string {
    const target = form.target.trim();
    if (!target) return '请填写推送地址（Webhook URL 或收件人邮箱）。';
    if (form.kind === 'webhook' && !/^https?:\/\//i.test(target)) return 'Webhook 地址必须以 http:// 或 https:// 开头。';
    if (form.kind === 'email' && !/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(target)) return '请填写有效的收件人邮箱。';
    return '';
  }

  async function submit() {
    const problem = validate();
    if (problem) throw new Error(problem);
    const payload = {
      name: form.name.trim(), kind: form.kind, target: form.target.trim(),
      suiteId: form.suiteId || undefined, onResult: form.onResult, enabled: form.enabled,
      ...(form.token.trim() ? { token: form.token.trim() } : {}),
    };
    if (editing) await api(`/report-subscriptions/${editing.id}`, { method: 'PUT', body: payload });
    else await api('/report-subscriptions', { method: 'POST', body: payload });
    setEditor(null);
    notify(editing ? '已保存推送订阅' : '已新增推送订阅');
    await load();
  }

  async function testPush(item: ReportSubscription) {
    setBusyId(item.id);
    try {
      const result = await api<{ delivery: { receipt: { message: string } } }>(`/report-subscriptions/${item.id}/test`, { method: 'POST' });
      notify(result.delivery.receipt.message);
      await load();
    } catch (err) {
      notify(errorMessage(err));
    } finally {
      setBusyId('');
    }
  }

  async function remove(item: ReportSubscription) {
    if (!window.confirm(`删除订阅「${item.name || item.target}」？已产生的投递记录会保留。`)) return;
    setBusyId(item.id);
    try {
      await api(`/report-subscriptions/${item.id}`, { method: 'DELETE' });
      notify('已删除推送订阅');
      await load();
    } catch (err) {
      notify(errorMessage(err));
    } finally {
      setBusyId('');
    }
  }

  async function saveSmtp() {
    if (smtp.enabled && !smtp.host.trim()) throw new Error('启用 SMTP 前请填写服务器地址。');
    await api('/report-subscriptions/smtp', {
      method: 'PUT',
      body: { ...smtp, ...(smtpPassword ? { password: smtpPassword } : {}) },
    });
    setSmtpPassword('');
    notify('SMTP 配置已保存');
    await load();
  }

  const items = state?.items || [];
  const deliveries = state?.deliveries || [];
  return (
    <Panel
      title="报告推送订阅"
      extra={
        <span className="inline">
          <Badge>{items.length} 个订阅</Badge>
          <Button variant="small" onClick={openCreate}>新建订阅</Button>
        </span>
      }
    >
      <div className="stack">
        <p className="muted text-sm">
          套件执行结束后自动推送结论（失败摘要、复现命令、门禁与运行链接）。未配置 SMTP 时邮件报告保存到本地投递记录，
          可查看正文；推送失败只记回执，不影响执行结果。
        </p>
        {loadError && <Alert>推送订阅加载失败：{loadError}</Alert>}
        {!state && !loadError && <Loading text="正在载入推送订阅…" />}
        {state && items.length === 0 && (
          <p className="muted text-sm">暂无订阅。点击「新建订阅」配置 Webhook 或邮件收件人。</p>
        )}
        {items.length > 0 && (
          <div className="table-scroll">
            <table>
              <thead>
                <tr>
                  <th>订阅</th>
                  <th>方式 / 目标</th>
                  <th>绑定套件</th>
                  <th>触发</th>
                  <th>最近回执</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      {item.name}
                      {!item.enabled && <span className="tag">已停用</span>}
                    </td>
                    <td>
                      <Badge>{KIND_LABELS[item.kind] || item.kind}</Badge>
                      <span className="mono text-sm wrap">{item.target}</span>
                    </td>
                    <td>{item.suiteName || '全部套件'}</td>
                    <td>{ON_RESULT_OPTIONS.find((o) => o.id === item.onResult)?.name || item.onResult}</td>
                    <td>
                      {item.lastReceipt ? (
                        <span className={item.lastReceipt.ok ? 'text-sm' : 'text-danger text-sm'}>
                          {item.lastReceipt.message}
                        </span>
                      ) : (
                        <span className="muted text-sm">尚未推送</span>
                      )}
                    </td>
                    <td>
                      <div className="inline">
                        <Button variant="ghost small" busy={busyId === item.id} onClick={() => void testPush(item)}>
                          测试推送
                        </Button>
                        <Button variant="ghost small" onClick={() => openEdit(item)}>编辑</Button>
                        <Button variant="ghost small" busy={busyId === item.id} onClick={() => void remove(item)}>删除</Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {editor && (
          <Modal title={editing ? '编辑推送订阅' : '新建推送订阅'} onClose={() => setEditor(null)} busy={action.busy}>
            <form
              className="stack"
              onSubmit={(e) => {
                e.preventDefault();
                void action.act(submit);
              }}
            >
              <TextField label="订阅名称" value={form.name} onChange={(v) => setForm({ ...form, name: v })} placeholder="如 冒烟结果通知" />
              <SelectField
                label="推送方式"
                value={form.kind}
                onChange={(v) => setForm({ ...form, kind: v as FormState['kind'], target: '' })}
                options={[{ id: 'webhook', name: 'Webhook' }, { id: 'email', name: '邮件' }]}
                required
              />
              {form.kind === 'webhook' ? (
                <>
                  <TextField label="Webhook 地址" value={form.target} onChange={(v) => setForm({ ...form, target: v })}
                             placeholder="https://hooks.example.com/radar" required />
                  <TextField label="Bearer 令牌（选填）" type="password" value={form.token}
                             onChange={(v) => setForm({ ...form, token: v })}
                             hint="留空表示沿用已保存令牌；令牌不会在列表回显。" />
                </>
              ) : (
                <TextField label="收件人邮箱" value={form.target} onChange={(v) => setForm({ ...form, target: v })}
                           placeholder="qa@example.com" required />
              )}
              <SelectField
                label="绑定套件"
                value={form.suiteId}
                onChange={(v) => setForm({ ...form, suiteId: v })}
                options={data.suites.map((s) => ({ id: s.id, name: s.name }))}
                placeholder="全部套件"
              />
              <SelectField label="触发条件" value={form.onResult} onChange={(v) => setForm({ ...form, onResult: v as FormState['onResult'] })}
                           options={ON_RESULT_OPTIONS} />
              <label className="check">
                <input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
                启用该订阅
              </label>
              {action.error && <Alert>{action.error}</Alert>}
              <FormFooter busy={action.busy} onClose={() => setEditor(null)} label={editing ? '保存订阅' : '创建订阅'} />
            </form>
          </Modal>
        )}
        <details className="details">
          <summary>SMTP 邮件配置{smtp.enabled ? ' · 已启用' : ' · 未启用（邮件保存到本地）'}</summary>
          <div className="details-content stack">
            <div className="form-grid">
              <TextField label="SMTP 服务器" value={smtp.host} onChange={(v) => setSmtp({ ...smtp, host: v })} placeholder="smtp.example.com" />
              <TextField label="端口" type="number" value={String(smtp.port)} onChange={(v) => setSmtp({ ...smtp, port: Number(v) || 465 })} />
              <TextField label="登录账号" value={smtp.user} onChange={(v) => setSmtp({ ...smtp, user: v })} />
              <TextField label="发件人地址" value={smtp.fromAddr} onChange={(v) => setSmtp({ ...smtp, fromAddr: v })} />
              <TextField label="SMTP 密码（选填）" type="password" value={smtpPassword} onChange={setSmtpPassword}
                         hint={smtp.hasPassword ? '已保存密码，留空表示沿用。' : '首次启用时填写。'} />
            </div>
            <div className="inline">
              <label className="check">
                <input type="checkbox" checked={smtp.useTls} onChange={(e) => setSmtp({ ...smtp, useTls: e.target.checked })} />
                使用 SSL / TLS 连接
              </label>
              <label className="check">
                <input type="checkbox" checked={smtp.enabled} onChange={(e) => setSmtp({ ...smtp, enabled: e.target.checked })} />
                启用 SMTP 发信
              </label>
            </div>
            {smtpAction.error && <Alert>{smtpAction.error}</Alert>}
            <div>
              <Button variant="small" busy={smtpAction.busy} onClick={() => void smtpAction.act(saveSmtp)}>保存 SMTP 配置</Button>
            </div>
          </div>
        </details>
        <details className="details">
          <summary>投递回执与报告正文 · {deliveries.length} 条</summary>
          <div className="details-content stack">
            {deliveries.length === 0 ? (
              <p className="muted text-sm">尚无投递记录。套件执行完成或点击「测试推送」后会出现在这里。</p>
            ) : (
              deliveries.map((item) => (
                <details className="details" key={item.id}>
                  <summary>
                    {formatDate(item.at)} · {item.subscriptionName} · {KIND_LABELS[item.kind] || item.kind}
                    <span className={item.receipt.ok ? 'muted text-sm' : 'text-danger text-sm'}> · {item.receipt.message}</span>
                  </summary>
                  <div className="details-content stack">
                    <p className="text-sm muted">任务 {item.runId} · {item.subject}</p>
                    <pre className="wrap text-sm">{item.body}</pre>
                  </div>
                </details>
              ))
            )}
          </div>
        </details>
      </div>
    </Panel>
  );
}
