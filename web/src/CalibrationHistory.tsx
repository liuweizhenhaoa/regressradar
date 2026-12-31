import { useState } from 'react';
import { assertionBrief, calibrationItemDiff, calibrationRecordMeta, calibrationStatusLabel, formatDate } from './domain';
import { Badge, Button, Empty, Modal } from './ui';
import type { CalibrationBatch } from './types';

// 校准记录回看：按时间倒序列出历次批量校准（含已撤销），逐条给出前后断言差异与标签变化。
// 只读视图：撤销入口仍收敛在用例页横幅（仅最近一次生效记录可撤销）。
export function CalibrationHistory({
  batches,
  onClose,
}: {
  batches: CalibrationBatch[];
  onClose: () => void;
}) {
  const [openIds, setOpenIds] = useState<Record<string, boolean>>(() =>
    batches.length ? { [batches[0].id]: true } : {},
  );
  const toggle = (id: string) => setOpenIds((ids) => ({ ...ids, [id]: !ids[id] }));
  return (
    <Modal title="校准记录" onClose={onClose}>
      <p className="muted text-sm">
        保留最近 20 条批量校准记录，按时间倒序排列。仅最近一次生效记录可在用例页横幅一键撤销；更早记录仅供回看。
      </p>
      {!batches.length && (
        <Empty title="暂无校准记录" description="批量校准骨架用例后，这里会留存每次的前后断言快照。" />
      )}
      <div className="stack" aria-label="校准记录列表">
        {batches.map((batch) => {
          const open = !!openIds[batch.id];
          return (
            <div key={batch.id} className="stack" style={{ gap: 4 }}>
              <div className="inline" style={{ alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Badge>{calibrationStatusLabel(batch)}</Badge>
                <span className="muted text-sm">{calibrationRecordMeta(batch)}</span>
                <Button variant="ghost small" aria-expanded={open} onClick={() => toggle(batch.id)}>
                  {open ? '收起明细' : `查看明细（${batch.items.length}）`}
                </Button>
              </div>
              {batch.undoSummary && (
                <span className="muted text-sm">
                  撤销结果：恢复 {batch.undoSummary.restored} 条
                  {batch.undoSummary.skipped.length > 0 &&
                    `，跳过 ${batch.undoSummary.skipped.length} 条（${batch.undoSummary.skipped
                      .map((item) => `${item.title}：${item.reason}`)
                      .join('；')}）`}
                </span>
              )}
              {open && (
                <ul className="stack" style={{ gap: 6 }}>
                  {batch.items.map((item) => {
                    const diff = calibrationItemDiff(item);
                    return (
                      <li key={item.caseId} className="stack" style={{ gap: 2 }}>
                        <span className="text-sm">
                          {item.title}
                          {item.runId && <span className="muted text-sm"> · 来源任务 {item.runId}</span>}
                        </span>
                        <span className="muted text-sm">
                          断言：新增 {diff.added.length} 条 · 移除 {diff.removed.length} 条 · 保留 {diff.kept} 条
                          {diff.tagsRemoved.length > 0 && ` · 摘除标签 ${diff.tagsRemoved.join('、')}`}
                          {diff.tagsAdded.length > 0 && ` · 新增标签 ${diff.tagsAdded.join('、')}`}
                        </span>
                        <span className="inline" style={{ gap: 4, flexWrap: 'wrap' }}>
                          {diff.added.map((assertion, index) => (
                            <Badge key={`add-${index}`}>+ {assertionBrief(assertion)}</Badge>
                          ))}
                          {diff.removed.map((assertion, index) => (
                            <Badge key={`del-${index}`}>- {assertionBrief(assertion)}</Badge>
                          ))}
                        </span>
                      </li>
                    );
                  })}
                </ul>
              )}
            </div>
          );
        })}
      </div>
      <div className="modal-footer">
        <span className="muted text-sm">
          {batches.length ? `最早记录 ${formatDate(batches[batches.length - 1].createdAt)}` : ''}
        </span>
        <Button variant="primary" onClick={onClose}>
          关闭
        </Button>
      </div>
    </Modal>
  );
}
