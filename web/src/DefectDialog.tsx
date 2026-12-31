import { useEffect, useState } from 'react';
import { api } from './api';
import { errorMessage } from './domain';
import type { FailureTriageItem } from './domain';
import type { DefectChannel, DefectRecord } from './types';
import { Alert, Button, Modal, SelectField, TextArea, TextField } from './ui';

/** 失败一键建缺陷单：预填人话失败摘要与复现命令，按推送通道回显外部单号与 HTTP 回执。 */
export function DefectDialog({
  runId,
  runName,
  batchNo,
  environmentId,
  environmentName,
  item,
  onClose,
  onCreated,
}: {
  runId: string;
  runName: string;
  batchNo?: string;
  environmentId?: string;
  environmentName?: string;
  item: FailureTriageItem;
  onClose: () => void;
  onCreated: (defect: DefectRecord) => void;
}) {
  const [channel, setChannel] = useState<DefectChannel | null>(null);
  const [channelError, setChannelError] = useState('');
  const [title, setTitle] = useState(`【执行失败】${item.name}`);
  const [severity, setSeverity] = useState('medium');
  const [assignee, setAssignee] = useState('');
  const [description, setDescription] = useState(() =>
    [
      `任务：${runName}（${runId}）`,
      ...(batchNo ? [`批次：${batchNo}`] : []),
      ...(environmentName || environmentId ? [`环境：${environmentName || environmentId}`] : []),
      item.caseId ? `用例：${item.name}（${item.caseId}）` : `用例：${item.name}`,
      `失败原因：${item.plain || item.hint || '执行器未返回具体原因，请查看断言、响应与日志。'}`,
      ...(item.repro ? [`复现命令：${item.repro}`] : []),
    ].join('\n'),
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    api<DefectChannel>('/defects/channel')
      .then((next) => {
        if (active) setChannel(next);
      })
      .catch((err) => {
        if (active) setChannelError(errorMessage(err));
      });
    return () => {
      active = false;
    };
  }, []);
  const willPush = !!(channel && channel.enabled && channel.webhookUrl);
  async function submit() {
    if (busy) return;
    if (!title.trim()) {
      setError('请填写缺陷单标题。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const created = await api<DefectRecord>('/defects', {
        method: 'POST',
        body: {
          runId,
          resultId: item.resultId,
          ...(item.stepId ? { stepId: item.stepId } : {}),
          title: title.trim(),
          description,
          severity,
          assignee: assignee.trim(),
          ...(item.repro ? { repro: item.repro } : {}),
        },
      });
      onCreated(created);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title="建缺陷单" onClose={onClose} busy={busy}>
      <div className="stack">
        {error && <Alert>{error}</Alert>}
        {channelError && (
          <Alert type="warning">推送通道读取失败：{channelError}。仍可保存本地缺陷单。</Alert>
        )}
        {!channel && !channelError && <p className="text-sm muted">正在读取推送通道…</p>}
        {channel &&
          (willPush ? (
            <Alert type="info">
              将推送到 {channel.name || channel.provider}
              {channel.projectKey ? `（项目 ${channel.projectKey}）` : ''}；保存后回显外部单号与 HTTP 回执。
            </Alert>
          ) : (
            <Alert type="info">
              未配置或未启用推送通道：本次只保存本地缺陷单，稍后可在「工作区设置 → 缺陷单推送通道」配置并重推。
            </Alert>
          ))}
        <TextField label="标题" value={title} onChange={setTitle} required />
        <SelectField
          label="严重程度"
          value={severity}
          onChange={setSeverity}
          options={[
            { id: 'high', name: '高' },
            { id: 'medium', name: '中' },
            { id: 'low', name: '低' },
          ]}
        />
        <TextField label="负责人" value={assignee} onChange={setAssignee} hint="选填，传给外部系统的经办人字段" />
        <TextArea label="描述（失败摘要与复现命令，可修改）" value={description} onChange={setDescription} rows={7} />
      </div>
      <div className="modal-footer">
        <Button disabled={busy} onClick={onClose}>
          取消
        </Button>
        <Button variant="primary" busy={busy} onClick={() => void submit()}>
          创建缺陷单
        </Button>
      </div>
    </Modal>
  );
}
