import { useEffect, useRef, useState } from 'react';
import { Plus, Trash2 } from 'lucide-react';
import { parseMapRows, parseRows, pretty } from './domain';
import { Alert, Button } from './ui';
import type { BrowserStep, Extract } from './types';

/** 结构化行编辑与 JSON 原文双向兼容：解析不了就退回 JSON，绝不静默丢数据（解析函数见 domain.ts）。 */
export function ExtractRows({ value, onChange, label = '提取' }: { value: string; onChange: (v: string) => void; label?: string }) {
  const rows = parseRows<Extract>(value);
  if (!rows) return <Alert type="warning">{label} JSON 当前无法解析为结构化行，请直接编辑下方 JSON。</Alert>;
  const commit = (next: Extract[]) => onChange(pretty(next));
  const patchRow = (i: number, next: Extract) => commit(rows.map((r, n) => (n === i ? next : r)));
  return (
    <div className="field">
      <span className="field-label">{label}结构化编辑（与下方 JSON 同步）</span>
      <div className="row-editor" role="group" aria-label={`${label}结构化编辑`}>
        {rows.map((r, i) => (
          <div className="row-editor-line" key={i}>
            <input
              aria-label={`${label} ${i + 1} 变量名`}
              placeholder="变量名，如 orderId"
              value={r.name || ''}
              onChange={(e) => patchRow(i, { ...r, name: e.target.value })}
            />
            <input
              aria-label={`${label} ${i + 1} 路径`}
              placeholder="data.id 或 $.data.id"
              value={r.path || ''}
              onChange={(e) => patchRow(i, { ...r, path: e.target.value })}
            />
            <Button variant="ghost icon" aria-label={`删除${label} ${i + 1}`} onClick={() => commit(rows.filter((_, n) => n !== i))}>
              <Trash2 size={14} />
            </Button>
          </div>
        ))}
        <div>
          <Button variant="small" onClick={() => commit([...rows, { name: '', path: '' }])}>
            <Plus size={13} />
            添加提取
          </Button>
        </div>
      </div>
    </div>
  );
}
interface StringMapRowsProps {
  value: string;
  onChange: (v: string) => void;
  label: string;
  nameLabel?: string;
  valueLabel?: string;
  namePlaceholder?: string;
  valuePlaceholder?: string;
  addLabel?: string;
  disabled?: boolean;
}
/** 名称 / 值表格：请求头、环境变量、密钥、步骤输入变量共用，旧 JSON 原样兼容。 */
export function StringMapRows({
  value,
  onChange,
  label,
  nameLabel = '名称',
  valueLabel = '值',
  namePlaceholder,
  valuePlaceholder,
  addLabel = '添加一行',
  disabled,
}: StringMapRowsProps) {
  const parsed = parseMapRows(value);
  // 名称为空的行先留在表格里继续编辑，不写进 JSON，也不静默消失。
  const [draft, setDraft] = useState<[string, string][] | null>(null);
  const emitted = useRef<string | null>(null);
  useEffect(() => {
    if (value !== emitted.current) setDraft(null);
  }, [value]);
  const rows = draft ?? parsed;
  if (!rows)
    return (
      <Alert type="warning">
        {label} JSON 当前无法解析为{nameLabel} / {valueLabel}表格，请直接编辑下方 JSON 原文。
      </Alert>
    );
  const commit = (next: [string, string][]) => {
    setDraft(next);
    const json = pretty(Object.fromEntries(next.filter(([name]) => name.trim() !== '')));
    emitted.current = json;
    onChange(json);
  };
  const patchRow = (i: number, row: [string, string]) => commit(rows.map((r, n) => (n === i ? row : r)));
  const blank = rows.filter(([name]) => !name.trim()).length;
  const seen = new Set<string>();
  const duplicated = new Set<string>();
  for (const [name] of rows) {
    const key = name.trim();
    if (!key) continue;
    if (seen.has(key)) duplicated.add(key);
    seen.add(key);
  }
  return (
    <div className="field">
      <span className="field-label">
        {label}结构化编辑（与下方 JSON 同步）
      </span>
      <div className="row-editor" role="group" aria-label={`${label}结构化编辑`}>
        {rows.map(([name, val], i) => (
          <div className="row-editor-line" key={i}>
            <input
              aria-label={`${label} ${i + 1} ${nameLabel}`}
              placeholder={namePlaceholder || nameLabel}
              value={name}
              disabled={disabled}
              onChange={(e) => patchRow(i, [e.target.value, val])}
            />
            <input
              aria-label={`${label} ${i + 1} ${valueLabel}`}
              placeholder={valuePlaceholder || valueLabel}
              value={val}
              disabled={disabled}
              onChange={(e) => patchRow(i, [name, e.target.value])}
            />
            <Button
              variant="ghost icon"
              aria-label={`删除${label} ${i + 1}`}
              disabled={disabled}
              onClick={() => commit(rows.filter((_, n) => n !== i))}
            >
              <Trash2 size={14} />
            </Button>
          </div>
        ))}
        <div>
          <Button variant="small" disabled={disabled} onClick={() => commit([...rows, ['', '']])}>
            <Plus size={13} />
            {addLabel}
          </Button>
        </div>
      </div>
      {blank > 0 && (
        <Alert type="warning">
          有 {blank} 行{nameLabel}为空，保存时会被忽略；请填写{nameLabel}或删除该行。
        </Alert>
      )}
      {duplicated.size > 0 && (
        <Alert type="warning">
          {nameLabel}重复：{[...duplicated].join('、')}。同名只会保留最后一行的{valueLabel}，请合并或删除多余行。
        </Alert>
      )}
    </div>
  );
}
const BROWSER_ACTIONS: { id: BrowserStep['action']; name: string }[] = [
  { id: 'goto', name: 'goto · 打开地址' },
  { id: 'fill', name: 'fill · 填写输入' },
  { id: 'click', name: 'click · 点击' },
  { id: 'expect_text', name: 'expect_text · 断言文本' },
  { id: 'expect_url', name: 'expect_url · 断言地址' },
];
/** 浏览器步骤表格：动作下拉 + 选择器 + 值，保留 sensitive 等既有字段。 */
export function BrowserStepRows({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const rows = parseRows<BrowserStep>(value);
  if (!rows) return <Alert type="warning">浏览器步骤 JSON 当前无法解析为结构化行，请直接编辑下方 JSON。</Alert>;
  const commit = (next: BrowserStep[]) => onChange(pretty(next));
  const patchRow = (i: number, patch: Partial<BrowserStep>) =>
    commit(rows.map((r, n) => (n === i ? { ...r, ...patch } : r)));
  const needsSelector = (action: BrowserStep['action']) => action !== 'goto';
  const needsValue = (action: BrowserStep['action']) => action === 'goto' || action === 'fill' || action === 'expect_text' || action === 'expect_url';
  return (
    <div className="field">
      <span className="field-label">浏览器步骤结构化编辑（与下方 JSON 同步）</span>
      <div className="row-editor" role="group" aria-label="浏览器步骤结构化编辑">
        {rows.map((r, i) => (
          <div className="row-editor-line" key={i}>
            <select
              aria-label={`浏览器步骤 ${i + 1} 动作`}
              value={BROWSER_ACTIONS.some((a) => a.id === r.action) ? r.action : 'goto'}
              onChange={(e) => patchRow(i, { action: e.target.value as BrowserStep['action'] })}
            >
              {BROWSER_ACTIONS.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
            <input
              aria-label={`浏览器步骤 ${i + 1} 选择器`}
              placeholder={needsSelector(r.action) ? '选择器，如 #email' : 'goto 不需要选择器'}
              value={r.selector || ''}
              disabled={!needsSelector(r.action)}
              onChange={(e) => patchRow(i, { selector: e.target.value })}
            />
            <input
              aria-label={`浏览器步骤 ${i + 1} 值`}
              placeholder={needsValue(r.action) ? '地址 / 输入值 / 期望文本' : '该动作不需要值'}
              value={r.value || ''}
              disabled={!needsValue(r.action)}
              onChange={(e) => patchRow(i, { value: e.target.value })}
            />
            <label className="check text-sm">
              <input
                type="checkbox"
                aria-label={`浏览器步骤 ${i + 1} 敏感值`}
                checked={!!r.sensitive}
                onChange={(e) => patchRow(i, { sensitive: e.target.checked })}
              />
              敏感值
            </label>
            <Button variant="ghost icon" aria-label={`删除浏览器步骤 ${i + 1}`} onClick={() => commit(rows.filter((_, n) => n !== i))}>
              <Trash2 size={14} />
            </Button>
          </div>
        ))}
        <div>
          <Button variant="small" onClick={() => commit([...rows, { action: 'goto', value: '' }])}>
            <Plus size={13} />
            添加浏览器步骤
          </Button>
        </div>
      </div>
      <p className="field-hint">
        密码请存入环境密钥，value 使用 {'{{password}}'}；其他敏感输入勾选「敏感值」，不要填写明文。click / fill / expect_text 默认作用于第一个匹配元素。
      </p>
    </div>
  );
}