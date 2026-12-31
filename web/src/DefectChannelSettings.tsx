import { useEffect, useState } from 'react';
import { Save } from 'lucide-react';
import { api } from './api';
import { errorMessage } from './domain';
import type { DefectChannel } from './types';
import { Alert, Badge, Button, Panel, SelectField, TextField } from './ui';

/** 缺陷单推送通道配置：Jira / 禅道 / 通用 Webhook；未启用时缺陷单只保存在本地。 */
export function DefectChannelSettings() {
  const [channel, setChannel] = useState<DefectChannel | null>(null);
  const [provider, setProvider] = useState('webhook');
  const [name, setName] = useState('');
  const [webhookUrl, setWebhookUrl] = useState('');
  const [projectKey, setProjectKey] = useState('');
  const [issueType, setIssueType] = useState('');
  const [token, setToken] = useState('');
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [saved, setSaved] = useState('');
  useEffect(() => {
    let active = true;
    api<DefectChannel>('/defects/channel')
      .then((next) => {
        if (!active) return;
        setChannel(next);
        setProvider(next.provider || 'webhook');
        setName(next.name || '');
        setWebhookUrl(next.webhookUrl || '');
        setProjectKey(next.projectKey || '');
        setIssueType(next.issueType || '');
        setEnabled(!!next.enabled && !!next.configured);
      })
      .catch((err) => {
        if (active) setError(errorMessage(err));
      });
    return () => {
      active = false;
    };
  }, []);
  async function save() {
    if (busy) return;
    if (enabled && !webhookUrl.trim()) {
      setError('启用推送通道前请填写推送地址。');
      return;
    }
    if (webhookUrl.trim() && !/^https?:\/\//i.test(webhookUrl.trim())) {
      setError('推送地址必须以 http:// 或 https:// 开头。');
      return;
    }
    setBusy(true);
    setError('');
    setSaved('');
    try {
      const next = await api<DefectChannel>('/defects/channel', {
        method: 'PUT',
        body: {
          provider,
          name: name.trim(),
          webhookUrl: webhookUrl.trim(),
          projectKey: projectKey.trim(),
          issueType: issueType.trim(),
          enabled,
          ...(token.trim() ? { token: token.trim() } : {}),
        },
      });
      setChannel(next);
      setProvider(next.provider);
      setName(next.name);
      setWebhookUrl(next.webhookUrl);
      setProjectKey(next.projectKey);
      setIssueType(next.issueType);
      setEnabled(!!next.enabled);
      setToken('');
      setSaved(
        next.configured && next.enabled
          ? `已保存，推送目标：${next.name || next.provider}${next.projectKey ? `（项目 ${next.projectKey}）` : ''}`
          : '已保存（未启用推送：缺陷单只保存在本地）',
      );
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Panel
      title="缺陷单推送通道"
      extra={<Badge>{channel?.configured && channel?.enabled ? '已启用推送' : '仅本地保存'}</Badge>}
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <fieldset className="form-section" disabled={busy}>
          <div className="stack">
            {error && <Alert>{error}</Alert>}
            {saved && <Alert type="success">{saved}</Alert>}
            <p className="muted text-sm">
              失败分流里的「建缺陷单」会生成缺陷单并带上失败摘要与复现命令；启用推送后按下方地址推送到 Jira / 禅道
              Webhook 或公司中转服务，并回显外部单号与 HTTP 回执。未启用时只保存本地缺陷单，可稍后重推。
            </p>
            <div className="form-grid">
              <SelectField
                label="通道类型"
                value={provider}
                onChange={setProvider}
                placeholder="请选择类型"
                options={[
                  { id: 'jira', name: 'Jira' },
                  { id: 'zentao', name: '禅道' },
                  { id: 'webhook', name: '通用 Webhook' },
                ]}
              />
              <TextField label="通道名称" value={name} onChange={setName} placeholder="如：交易团队 Jira" />
              <TextField
                label="推送地址"
                value={webhookUrl}
                onChange={setWebhookUrl}
                placeholder="https://jira.example.com/rest/webhooks/1.0"
                hint="只填到接收推送的接口路径，不能带查询串或账号密码。"
              />
              <TextField
                label={provider === 'zentao' ? '项目 / 产品 ID' : '项目 Key'}
                value={projectKey}
                onChange={setProjectKey}
                placeholder={provider === 'zentao' ? '如：3' : '如：TRADE'}
              />
              <TextField
                label="问题类型"
                value={issueType}
                onChange={setIssueType}
                placeholder={provider === 'jira' ? '默认 Bug' : '按通道要求选填'}
              />
              <TextField
                label="访问令牌（新增 / 替换）"
                type="password"
                value={token}
                onChange={setToken}
                hint={
                  channel?.hasToken
                    ? '服务端已保存令牌，留空保留原值不回显；填写即替换。'
                    : '选填；配置后随请求头发送 Bearer 令牌。'
                }
              />
            </div>
            <label className="check">
              <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
              启用推送（关闭时缺陷单只保存在本地，可稍后在运行详情重推）
            </label>
            <div className="actions">
              <span className="muted text-sm" role="status">
                {channel?.hasToken ? '令牌：已配置' : '令牌：未配置'}
              </span>
              <Button type="submit" variant="primary" busy={busy}>
                <Save size={14} />
                保存推送通道
              </Button>
            </div>
          </div>
        </fieldset>
      </form>
    </Panel>
  );
}
