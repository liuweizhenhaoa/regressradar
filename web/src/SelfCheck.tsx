import { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { errorMessage } from './domain';
import { api } from './api';
import { Alert, Button, Panel } from './ui';

interface SelfCheckReport {
  status: string;
  checkedAt: string;
  version: { version: string; release: string };
  mode: string;
  worker: boolean;
  database: { kind: string; ok: boolean };
  queue: { queued: number; running: number; completed: number; total: number };
  patrol: { suites: number; enabled: number; due: number; dueNames: string[] };
  warnings: string[];
}

/** 自监控一屏摘要（只读）：数据库、执行队列、定时巡检到期与服务端中文告警。 */
export function SelfCheckPanel() {
  const [report, setReport] = useState<SelfCheckReport | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const refresh = useCallback(async () => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      setReport(await api<SelfCheckReport>('/selfcheck'));
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }, [busy]);
  useEffect(() => {
    void refresh();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  return (
    <Panel
      title="自监控"
      extra={
        <Button variant="small" busy={busy} onClick={() => void refresh()}>
          <RefreshCw size={13} /> 刷新
        </Button>
      }
    >
      <div className="stack">
        {error && <Alert>{error}</Alert>}
        {!error && !report && <p className="muted text-sm">加载中…</p>}
        {report && (
          <>
            <p className="text-sm">
              服务正常（{report.mode} 模式 · 执行器{report.worker ? '已启用' : '未启用'} · 数据库 {report.database.kind}
              {report.database.ok ? ' 可读写' : ' 异常'}） · 版本 {report.version.version}
            </p>
            <p className="text-sm">
              <strong>执行队列：</strong>
              待执行 {report.queue.queued} · 运行中 {report.queue.running} · 已完成 {report.queue.completed}
              （累计 {report.queue.total}）
            </p>
            <p className="text-sm">
              <strong>定时巡检：</strong>
              套件 {report.patrol.suites} 个 · 开启定时 {report.patrol.enabled} 个
              {report.patrol.due > 0 ? ` · 到期待触发 ${report.patrol.due} 个（${report.patrol.dueNames.join('、')}）` : ' · 无到期'}
            </p>
            {report.warnings.length > 0 && (
              <Alert type="warning">
                {report.warnings.map((warning) => (
                  <div key={warning}>{warning}</div>
                ))}
              </Alert>
            )}
            <p className="muted text-sm">检查时间：{formatStamp(report.checkedAt)}</p>
          </>
        )}
      </div>
    </Panel>
  );
}

function formatStamp(value: string): string {
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? value : new Date(parsed).toLocaleString();
}
