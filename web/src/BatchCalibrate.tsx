import { useEffect, useState } from 'react';
import { api } from './api';
import { assertionBrief, calibrationBatchPayload, calibrationPayload, errorMessage, suggestionBrief, suggestionReason, withoutSkeletonTags } from './domain';
import { useStore } from './store';
import { Alert, Badge, Button, Modal } from './ui';
import type { Assertion, AssertionSuggestionPayload, TestCase } from './types';

// 撤销快照：应用前的断言与标签原样保留，一键恢复即回滚本次批量校准。
export interface CalibrationUndo {
  id: string;
  title: string;
  assertions: Assertion[];
  tags: string[];
}
// 落库记录条目：在撤销快照基础上补 after 快照与来源 run，供持久化撤销与冲突检测。
export interface CalibrationApplied extends CalibrationUndo {
  afterAssertions: Assertion[];
  afterTags: string[];
  runId?: string;
}
export interface CalibrationFailure {
  title: string;
  reason: string;
}
interface Row {
  item: TestCase;
  state: 'loading' | 'ready' | 'empty' | 'error';
  payload?: AssertionSuggestionPayload;
  message?: string;
  checked: boolean;
}

// 骨架用例批量校准：按最近一次带响应的执行逐条取断言建议（只读），勾选确认后逐条写回，
// 替换断言为带 run 来源标记的建议并摘掉骨架标签；失败逐条常驻可读。
// 应用成功后把 before/after 快照落库为校准记录：刷新后仍可一键撤销最近一次（保留最近 20 条）。
export function BatchCalibrate({
  items,
  onClose,
  onApplied,
}: {
  items: TestCase[];
  onClose: () => void;
  onApplied: (applied: CalibrationApplied[], failed: CalibrationFailure[], recordError?: string) => void;
}) {
  const { mutate } = useStore();
  // 打开时固定目标清单：写回触发的全局刷新不重新拉建议，避免应用过程中行态抖动。
  const [targets] = useState(items);
  const [rows, setRows] = useState<Row[]>(targets.map((item) => ({ item, state: 'loading', checked: false })));
  const [applying, setApplying] = useState(false);
  const [progress, setProgress] = useState('');
  useEffect(() => {
    let cancelled = false;
    const queue = [...targets];
    async function worker() {
      while (queue.length) {
        const item = queue.shift();
        if (!item) return;
        try {
          const payload = await api<AssertionSuggestionPayload>(`/cases/${encodeURIComponent(item.id)}/assertion-suggestions`);
          if (cancelled) return;
          setRows((rs) => rs.map((r) => (r.item.id === item.id ? { ...r, state: 'ready', payload, checked: true } : r)));
        } catch (e) {
          if (cancelled) return;
          const message = errorMessage(e);
          const empty = message.includes('尚无带响应');
          setRows((rs) =>
            rs.map((r) => (r.item.id === item.id ? { ...r, state: empty ? 'empty' : 'error', message, checked: false } : r)),
          );
        }
      }
    }
    // 与「测试全部连通性」同口径：并发 3 逐条取建议，避免一次打满后端。
    void Promise.all([worker(), worker(), worker()]);
    return () => {
      cancelled = true;
    };
  }, [targets]);
  const chosen = rows.filter((r) => r.state === 'ready' && r.checked);
  const loading = rows.some((r) => r.state === 'loading');
  async function apply() {
    if (!chosen.length || applying) return;
    setApplying(true);
    const applied: CalibrationApplied[] = [];
    const failed: CalibrationFailure[] = [];
    for (let index = 0; index < chosen.length; index++) {
      const row = chosen[index];
      setProgress(`正在应用 ${index + 1}/${chosen.length}：${row.item.title}`);
      try {
        // 逐条写回不再各发一条 toast：结果统一在页面常驻汇总，并保留撤销快照。
        await mutate(`/cases/${encodeURIComponent(row.item.id)}`, calibrationPayload(row.item, row.payload!.suggestions), 'PUT');
        applied.push({
          id: row.item.id,
          title: row.item.title,
          assertions: row.item.assertions,
          tags: row.item.tags,
          afterAssertions: row.payload!.suggestions,
          afterTags: withoutSkeletonTags(row.item.tags),
          runId: row.payload!.runId,
        });
      } catch (e) {
        failed.push({ title: row.item.title, reason: errorMessage(e) });
      }
    }
    // 落库校准记录：刷新后仍可一键撤销。记录失败不否定已应用的校准，但必须常驻告知。
    let recordError: string | undefined;
    if (applied.length) {
      try {
        await mutate('/calibration-batches', calibrationBatchPayload(applied));
      } catch (e) {
        recordError = errorMessage(e);
      }
    }
    setApplying(false);
    setProgress('');
    onApplied(applied, failed, recordError);
  }
  return (
    <Modal title="批量校准骨架用例" onClose={onClose} busy={applying}>
      <Alert type="warning">
        建议取自每条用例最近一次执行的实际响应与响应 schema（状态码、业务码、必填字段、字段类型、枚举取值、边界约束），代表当前行为而非确认契约。
        勾选即确认：断言替换为建议（带 run
        来源标记），并移除「断言待校验」等骨架标签、其余标签保留；应用后可在页面一键撤销本次校准（记录落库，刷新后仍可用；仅最近一次可撤销，保留最近 20 条）。
      </Alert>
      <div className="stack" aria-label="批量校准清单">
        {rows.map((row) => (
          <div className="inline" key={row.item.id} style={{ alignItems: 'flex-start', gap: 8 }}>
            <input
              type="checkbox"
              aria-label={`选择校准 ${row.item.title}`}
              checked={row.checked}
              disabled={row.state !== 'ready' || applying}
              onChange={() =>
                setRows((rs) => rs.map((r) => (r.item.id === row.item.id ? { ...r, checked: !r.checked } : r)))
              }
            />
            <div className="stack" style={{ gap: 2 }}>
              <span className="text-sm">{row.item.title}</span>
              {row.state === 'loading' && <span className="muted text-sm">正在读取最近执行建议…</span>}
              {row.state === 'ready' && row.payload && (
                <>
                  <span className="muted text-sm">{suggestionBrief(row.payload)}</span>
                  <span className="inline" style={{ gap: 4, flexWrap: 'wrap' }}>
                    {row.payload.suggestions.map((assertion, index) => {
                      const reason = suggestionReason(row.payload!, index);
                      return (
                        <span key={index} title={reason || undefined}>
                          <Badge>{assertionBrief(assertion)}</Badge>
                        </span>
                      );
                    })}
                  </span>
                </>
              )}
              {row.state === 'empty' && <span className="muted text-sm">暂无带响应的执行 · 先跑一轮再来校准</span>}
              {row.state === 'error' && <span className="text-sm">建议读取失败：{row.message}</span>}
            </div>
          </div>
        ))}
      </div>
      {progress && <p className="muted text-sm">{progress}</p>}
      <div className="modal-footer">
        <Button onClick={onClose} disabled={applying}>
          取消
        </Button>
        <Button variant="primary" busy={applying} disabled={!chosen.length || loading} onClick={() => void apply()}>
          应用选中（{chosen.length}）
        </Button>
      </div>
    </Modal>
  );
}