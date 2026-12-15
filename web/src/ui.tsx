import { createContext, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import type { ButtonHTMLAttributes, KeyboardEvent as ReactKeyboardEvent, ReactNode } from 'react';
import { UNSAFE_NavigationContext, useNavigate, useSearchParams } from 'react-router-dom';
import { allowLeave, formSnapshot, guardNavigator, UNSAVED_MESSAGE } from './editingSafety';
import {
  AlertCircle,
  AlertTriangle,
  Ban,
  Check,
  CheckCircle2,
  Clock,
  Copy,
  Inbox,
  LoaderCircle,
  MinusCircle,
  Pencil,
  Trash2,
  X,
  XCircle,
} from 'lucide-react';
import { canGoBack, toggleId, isDiff, diffLineKind } from './domain';
import type { VariableSuggestion } from './domain';
import { formatJsonText, looksLikeJson } from './jsonFormat';
import { useAction, useStore } from './store';
import type { EntityName } from './types';
export function Button({
  children,
  variant = '',
  busy,
  className = '',
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: string; busy?: boolean }) {
  return (
    <button
      type="button"
      {...props}
      disabled={props.disabled || busy}
      className={`btn ${variant} ${className}`}
      aria-busy={busy || undefined}
    >
      {busy && <LoaderCircle size={14} className="spin" />}
      {children}
    </button>
  );
}
export function PageHeader({
  title,
  description,
  eyebrow,
  actions,
}: {
  title: string;
  description?: string;
  eyebrow: string;
  actions?: ReactNode;
}) {
  return (
    <header className="page-header">
      <div>
        <div className="eyebrow">{eyebrow}</div>
        <h1>{title}</h1>
        {description && <p>{description}</p>}
      </div>
      {actions && <div className="actions">{actions}</div>}
    </header>
  );
}
export function Panel({
  title,
  extra,
  children,
  className = '',
  padded = true,
}: {
  title?: ReactNode;
  extra?: ReactNode;
  children: ReactNode;
  className?: string;
  padded?: boolean;
}) {
  return (
    <section className={`panel ${className}`}>
      {title && (
        <div className="panel-header">
          <h2 className="panel-title">{title}</h2>
          {extra}
        </div>
      )}
      <div className={padded ? 'panel-body' : ''}>{children}</div>
    </section>
  );
}
export function Empty({ title = '暂无数据', description, action }: { title?: string; description?: string; action?: ReactNode }) {
  return (
    <div className="empty">
      <Inbox size={30} />
      <h3>{title}</h3>
      {description && <p>{description}</p>}
      {action}
    </div>
  );
}
export function Loading({ text = '正在加载真实工作区数据…' }: { text?: string }) {
  return (
    <div className="loading" role="status">
      <LoaderCircle className="spin" size={20} />
      {text}
    </div>
  );
}
export function Alert({ children, type = 'error', action }: { children: ReactNode; type?: string; action?: ReactNode }) {
  if (!children) return null;
  return (
    <div className={`alert ${type}`} role={type === 'error' ? 'alert' : 'status'}>
      {type === 'success' ? <CheckCircle2 size={16} /> : <AlertCircle size={16} />}
      <div>{children}</div>
      {action}
    </div>
  );
}
const statuses: Record<string, string> = {
  queued: '排队中',
  running: '执行中',
  passed: '通过',
  failed: '失败',
  error: '错误',
  cancelled: '已取消',
  blocked: '阻塞',
  skipped: '跳过',
  rules: '规则分析（未启用模型）',
  llm: '模型分析',
};
export const statusLabel = (value: string) => statuses[value] || value;
export function useBackToList(fallback: string) {
  const navigate = useNavigate();
  return () => {
    if (canGoBack((window.history.state as { idx?: number } | null)?.idx)) navigate(-1);
    else navigate(fallback);
  };
}
const statusIcons: Record<string, typeof CheckCircle2> = {
  passed: CheckCircle2,
  failed: XCircle,
  error: AlertCircle,
  cancelled: Ban,
  blocked: AlertTriangle,
  skipped: MinusCircle,
  queued: Clock,
  running: LoaderCircle,
};
export function Badge({ value, children }: { value?: string; children?: ReactNode }) {
  const Icon = !children && value ? statusIcons[value] : undefined;
  return (
    <span className={`badge ${value || ''}`}>
      {Icon && <Icon size={12} aria-hidden={true} />}
      {children || statuses[value || ''] || value}
    </span>
  );
}
/** 标题即编辑入口：点击查看态 → 输入框，Enter / 失焦提交，Esc 还原。
 * 隐藏镜像 input 带 data-snapshot，让 Modal 的表单脏检查能感知标题修改。 */
export function EditableTitle({
  value,
  onChange,
  label,
  fallback = '未命名',
  maxLength = 120,
  disabled,
}: {
  value: string;
  onChange: (value: string) => void;
  label: string;
  fallback?: string;
  maxLength?: number;
  disabled?: boolean;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(value);
  const inputRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (editing) {
      inputRef.current?.focus();
      inputRef.current?.select();
    }
  }, [editing]);
  const commit = () => {
    const next = draft.trim() || fallback;
    setEditing(false);
    if (next !== value) onChange(next);
  };
  return (
    <span className="editable-title">
      <input type="hidden" data-snapshot value={value} readOnly />
      {editing ? (
        <input
          ref={inputRef}
          className="editable-title-input"
          value={draft}
          maxLength={maxLength}
          aria-label={label}
          onChange={(e) => setDraft(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault();
              commit();
            } else if (e.key === 'Escape') {
              e.preventDefault();
              e.stopPropagation();
              setDraft(value);
              setEditing(false);
            }
          }}
        />
      ) : (
        <button
          type="button"
          className="editable-title-view"
          disabled={disabled}
          title="点击编辑标题"
          aria-label={`${label}：${value || fallback}，点击编辑`}
          onClick={() => {
            setDraft(value);
            setEditing(true);
          }}
        >
          <span className={value ? '' : 'muted'}>{value || fallback}</span>
          <Pencil size={13} aria-hidden={true} />
        </button>
      )}
    </span>
  );
}
export function CopyButton({ text, label = '复制', small = true }: { text: string; label?: string; small?: boolean }) {
  const [copied, setCopied] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );
  async function copy() {
    try {
      if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text);
      else {
        const area = document.createElement('textarea');
        area.value = text;
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.append(area);
        area.select();
        document.execCommand('copy');
        area.remove();
      }
      setCopied(true);
      if (timer.current) clearTimeout(timer.current);
      timer.current = setTimeout(() => setCopied(false), 1800);
    } catch {
      window.prompt('自动复制失败，请手动复制：', text);
    }
  }
  return (
    <Button variant={`ghost ${small ? 'small' : ''}`} onClick={() => void copy()} aria-live="polite">
      {copied ? <Check size={13} /> : <Copy size={13} />}
      {copied ? '已复制' : label}
    </Button>
  );
}
export function Field({
  label,
  hint,
  error,
  children,
  wide,
}: {
  label: string;
  hint?: ReactNode;
  error?: string;
  children: ReactNode;
  wide?: boolean;
}) {
  return (
    <label className={`field ${wide ? 'wide' : ''}`}>
      <span className="field-label">{label}</span>
      {children}
      {error ? (
        <span className="field-hint field-error" role="alert">
          {error}
        </span>
      ) : (
        hint && <span className="field-hint">{hint}</span>
      )}
    </label>
  );
}
export function TextField({
  label,
  value,
  onChange,
  hint,
  error,
  required,
  placeholder,
  type = 'text',
  wide,
  suggest,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint?: ReactNode;
  error?: string;
  required?: boolean;
  placeholder?: string;
  type?: string;
  wide?: boolean;
  suggest?: VariableSuggestion[];
}) {
  const completion = useVariableCompletion(value, onChange, suggest);
  return (
    <Field label={label} hint={hint} error={error} wide={wide}>
      <span className="suggest-anchor">
        <input
          ref={(el) => {
            completion.ref.current = el;
          }}
          type={type}
          value={value}
          onChange={(e) => completion.handlers.onChange(e.target.value)}
          onSelect={completion.handlers.onSelect}
          onKeyDown={completion.handlers.onKeyDown}
          onBlur={completion.handlers.onBlur}
          required={required}
          placeholder={placeholder}
          aria-invalid={error ? true : undefined}
          aria-autocomplete={suggest ? 'list' : undefined}
          aria-expanded={suggest ? completion.open : undefined}
          aria-controls={completion.open ? completion.popId : undefined}
          aria-activedescendant={completion.activeId}
        />
        {completion.pop}
      </span>
    </Field>
  );
}
export function TextArea({
  label,
  value,
  onChange,
  hint,
  rows = 4,
  mono = false,
  required,
  wide,
  suggest,
  json = false,
  jsonAllowText = false,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  hint?: ReactNode;
  rows?: number;
  mono?: boolean;
  required?: boolean;
  wide?: boolean;
  suggest?: VariableSuggestion[];
  /** 对合法 JSON 对象/数组在失焦、粘贴后按 2 空格缩进格式化；含模板变量时保持原样。 */
  json?: boolean;
  /** 允许纯文本（如请求体）：失焦时仅对看起来像 JSON 的非法内容提示。 */
  jsonAllowText?: boolean;
}) {
  const completion = useVariableCompletion(value, onChange, suggest);
  const [jsonNotice, setJsonNotice] = useState<{ text: string; ok: boolean } | null>(null);
  const manualFormat = () => {
    const result = formatJsonText(value);
    if (result.changed) onChange(result.text);
    setJsonNotice({ text: result.message, ok: result.ok });
  };
  const field = (
    <Field label={label} hint={hint} wide={wide}>
      <span className="suggest-anchor">
        <textarea
          ref={(el) => {
            completion.ref.current = el;
          }}
          className={mono ? 'mono' : ''}
          value={value}
          rows={rows}
          onChange={(e) => {
            if (json) setJsonNotice(null);
            completion.handlers.onChange(e.target.value);
          }}
          onSelect={completion.handlers.onSelect}
          onKeyDown={completion.handlers.onKeyDown}
          onBlur={(e) => {
            completion.handlers.onBlur();
            if (!json) return;
            const text = e.currentTarget.value;
            const result = formatJsonText(text);
            if (result.changed) {
              onChange(result.text);
              setJsonNotice(null);
              return;
            }
            if (result.reason === 'invalid' && (!jsonAllowText || looksLikeJson(text))) {
              setJsonNotice({ text: result.message, ok: false });
              return;
            }
            setJsonNotice(null);
          }}
          onPaste={(e) => {
            if (!json) return;
            const el = e.currentTarget;
            const suffix = el.value.slice(el.selectionEnd ?? el.value.length);
            // Let the native paste and React onChange land first, then format the whole value.
            window.setTimeout(() => {
              const result = formatJsonText(el.value);
              if (!result.changed) {
                if (result.reason === 'invalid' && (!jsonAllowText || looksLikeJson(el.value))) {
                  setJsonNotice({ text: result.message, ok: false });
                } else {
                  setJsonNotice(null);
                }
                return;
              }
              onChange(result.text);
              setJsonNotice({ text: result.message, ok: true });
              requestAnimationFrame(() => {
                const caret = Math.max(0, result.text.length - suffix.length);
                el.setSelectionRange(caret, caret);
              });
            }, 0);
          }}
          required={required}
          spellCheck={!mono}
          aria-autocomplete={suggest ? 'list' : undefined}
          aria-expanded={suggest ? completion.open : undefined}
          aria-controls={completion.open ? completion.popId : undefined}
          aria-activedescendant={completion.activeId}
        />
        {completion.pop}
      </span>
    </Field>
  );
  if (!json) return field;
  return (
    <div className="json-field">
      {field}
      <span className="json-toolbar">
        <Button variant="ghost small" onMouseDown={(e) => e.preventDefault()} onClick={manualFormat}>
          格式化
        </Button>
        {jsonNotice && (
          <span className={`text-sm ${jsonNotice.ok ? 'muted' : 'text-warning'}`} role="status">
            {jsonNotice.text}
          </span>
        )}
      </span>
    </div>
  );
}
function useVariableCompletion(value: string, onChange: (value: string) => void, suggest?: VariableSuggestion[]) {
  const ref = useRef<HTMLInputElement | HTMLTextAreaElement | null>(null);
  const popId = useId();
  const [token, setToken] = useState<{ start: number; query: string } | null>(null);
  const [active, setActive] = useState(0);
  const items = token && suggest ? suggest.filter((s) => s.name.toLowerCase().includes(token.query.toLowerCase())).slice(0, 8) : [];
  const open = items.length > 0;
  const sync = () => {
    const el = ref.current;
    if (!el || !suggest) {
      setToken(null);
      return;
    }
    const caret = el.selectionStart ?? 0;
    const match = /\{\{([^{}]*)$/.exec(el.value.slice(0, caret));
    setToken(match ? { start: caret - match[0].length, query: match[1] } : null);
    setActive(0);
  };
  const insert = (item: VariableSuggestion) => {
    const el = ref.current;
    if (!el || !token) return;
    const caret = el.selectionStart ?? 0;
    onChange(value.slice(0, token.start) + '{{' + item.name + '}}' + value.slice(caret));
    setToken(null);
    const pos = token.start + item.name.length + 4;
    requestAnimationFrame(() => {
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  };
  const onKeyDown = (e: ReactKeyboardEvent) => {
    if (!open) return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((i) => (i + 1) % items.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((i) => (i - 1 + items.length) % items.length);
    } else if (e.key === 'Enter' || e.key === 'Tab') {
      e.preventDefault();
      insert(items[Math.min(active, items.length - 1)]);
    } else if (e.key === 'Escape') {
      e.preventDefault();
      setToken(null);
    }
  };
  const pop = open ? (
    <div className="suggest-pop" role="listbox" id={popId} aria-label="变量补全候选">
      {items.map((s, i) => (
        <div
          key={s.name}
          role="option"
          aria-selected={i === Math.min(active, items.length - 1)}
          id={`${popId}-${i}`}
          className={`suggest-item ${i === Math.min(active, items.length - 1) ? 'active' : ''}`}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => insert(s)}
        >
          <span className="mono">{`{{${s.name}}}`}</span>
          <span className="muted text-sm">{s.hint}</span>
        </div>
      ))}
    </div>
  ) : null;
  return {
    ref,
    pop,
    open,
    popId,
    activeId: open ? `${popId}-${Math.min(active, items.length - 1)}` : undefined,
    handlers: {
      onChange: (v: string) => {
        onChange(v);
        sync();
      },
      onSelect: sync,
      onKeyDown,
      onBlur: () => setToken(null),
    },
  };
}
export function SelectField({
  label,
  value,
  onChange,
  options,
  placeholder = '请选择',
  required,
  wide,
  hint,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: { id: string; name: string }[];
  placeholder?: string;
  required?: boolean;
  wide?: boolean;
  hint?: ReactNode;
}) {
  return (
    <Field label={label} wide={wide} hint={hint}>
      <select value={value} onChange={(e) => onChange(e.target.value)} required={required}>
        <option value="">{placeholder}</option>
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
          </option>
        ))}
      </select>
    </Field>
  );
}
export function MultiSelect({
  label,
  options,
  value,
  onChange,
  empty = '暂无可选项',
  hint,
}: {
  label: string;
  options: { id: string; name: string }[];
  value: string[];
  onChange: (v: string[]) => void;
  empty?: string;
  hint?: string;
}) {
  const id = useId();
  return (
    <div className="field">
      <span id={id} className="field-label">
        {label}
      </span>
      <div className="check-list" role="group" aria-labelledby={id}>
        {options.length ? (
          options.map((o) => (
            <label className="check" key={o.id}>
              <input type="checkbox" checked={value.includes(o.id)} onChange={() => onChange(toggleId(value, o.id))} />
              {o.name}
            </label>
          ))
        ) : (
          <span className="muted text-sm">{empty}</span>
        )}
      </div>
      {hint && <span className="field-hint">{hint}</span>}
    </div>
  );
}
export const options = (values: string[]) => values.map((id) => ({ id, name: id }));
function useUnloadProtection(active: boolean, latest: () => boolean) {
  const read = useRef(latest);
  read.current = latest;
  useEffect(() => {
    if (!active) return;
    const leave = (event: BeforeUnloadEvent) => {
      if (!read.current()) return;
      event.preventDefault();
      event.returnValue = '';
    };
    window.addEventListener('beforeunload', leave);
    return () => window.removeEventListener('beforeunload', leave);
  }, [active]);
}
/** BrowserRouter Link / navigate push, replace, numeric go, plus browser back/forward (popstate).
 * Returns a synchronous release for successful saves, before an onSaved navigation.
 * Canceled history traversals restore the prior entry before BrowserRouter updates location.
 */
export function useUnsavedChanges(dirty: boolean, { busy = false }: { busy?: boolean } = {}) {
  const navigation = useContext(UNSAFE_NavigationContext);
  const state = useRef({ dirty, busy });
  state.current = { dirty, busy };
  useUnloadProtection(dirty || busy, () => state.current.dirty || state.current.busy);
  useLayoutEffect(() => {
    if (!navigation) return;
    return guardNavigator(
      navigation.navigator,
      () => state.current,
      () => window.confirm(UNSAVED_MESSAGE),
    );
  }, [navigation?.navigator]);
  return () => {
    state.current = { dirty: false, busy: false };
  };
}
const ModalCloseContext = createContext<{ close: () => void; busy: boolean } | null>(null);
export function Modal({
  title,
  heading,
  children,
  onClose,
  busy = false,
  dirty,
  onDirtyClose,
}: {
  title: string;
  /** 可选：标题区内联编辑节点；对话框可访问名称仍保持 title 不变。 */
  heading?: ReactNode;
  children: ReactNode;
  onClose: () => void;
  busy?: boolean;
  dirty?: boolean;
  onDirtyClose?: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const baseline = useRef('');
  const [autoDirty, setAutoDirty] = useState(false);
  const isDirty = dirty ?? autoDirty;
  const sync = () => {
    if (ref.current) setAutoDirty(formSnapshot(ref.current) !== baseline.current);
  };
  useLayoutEffect(() => {
    const dialog = ref.current;
    const previous = document.activeElement as HTMLElement | null;
    if (!dialog) return;
    baseline.current = formSnapshot(dialog);
    dialog.showModal();
    const observer = new MutationObserver(sync);
    observer.observe(dialog, { childList: true, subtree: true });
    return () => {
      observer.disconnect();
      dialog.close();
      if (previous?.isConnected) previous.focus();
    };
  }, []);
  // Capture real values after controlled updates, including programmatic row edits.
  useLayoutEffect(sync);
  useUnloadProtection(isDirty || busy, () => (dirty ?? (ref.current ? formSnapshot(ref.current) !== baseline.current : false)) || busy);
  const close = () => {
    const changed = dirty ?? (ref.current ? formSnapshot(ref.current) !== baseline.current : false);
    if (busy) return;
    if (changed && onDirtyClose) {
      onDirtyClose();
      return;
    }
    if (allowLeave({ dirty: changed, busy }, () => window.confirm(UNSAVED_MESSAGE))) onClose();
  };
  const changed = (event: { target: EventTarget }) => {
    if ((event.target as Element).closest('dialog') === ref.current) queueMicrotask(sync);
  };
  return (
    <ModalCloseContext.Provider value={{ close, busy }}>
      <dialog
        ref={ref}
        className="modal"
        aria-labelledby={heading ? undefined : id}
        aria-label={heading ? title : undefined}
        aria-busy={busy || undefined}
        onInputCapture={changed}
        onChangeCapture={changed}
        onCancel={(e) => {
          e.preventDefault();
          e.stopPropagation();
          close();
        }}
        onClick={(e) => {
          if (e.target === e.currentTarget) {
            const rect = e.currentTarget.getBoundingClientRect();
            if (e.clientX < rect.left || e.clientX > rect.right || e.clientY < rect.top || e.clientY > rect.bottom) close();
          }
        }}
      >
        <div className="modal-header">
          <h2 id={id}>{heading ?? title}</h2>
          <Button variant="ghost icon" aria-label="关闭对话框" disabled={busy} onClick={close}>
            <X size={18} />
          </Button>
        </div>
        <div className="modal-content">{children}</div>
      </dialog>
    </ModalCloseContext.Provider>
  );
}
export function FormFooter({ busy, onClose, label = '保存' }: { busy: boolean; onClose: () => void; label?: string }) {
  const modal = useContext(ModalCloseContext);
  return (
    <div className="modal-footer">
      <Button onClick={modal?.close ?? onClose} disabled={busy || modal?.busy}>
        取消
      </Button>
      <Button type="submit" variant="primary" busy={busy}>
        {label}
      </Button>
    </div>
  );
}
export function DeleteButton({ entity, id, name, onDeleted }: { entity: EntityName; id: string; name: string; onDeleted?: () => void }) {
  const [open, setOpen] = useState(false);
  const { remove } = useStore();
  const { busy, error, act } = useAction();
  return (
    <>
      <Button variant="ghost small" aria-label={`删除 ${name}`} onClick={() => setOpen(true)}>
        <Trash2 size={14} />
        <span>删除</span>
      </Button>
      {open && (
        <Modal title="确认删除" onClose={() => setOpen(false)} busy={busy}>
          <Alert type="warning">将永久删除「{name}」。如有依赖引用，后端可能拒绝删除；此操作不可撤销。</Alert>
          <Alert>{error}</Alert>
          <div className="modal-footer">
            <Button onClick={() => setOpen(false)} disabled={busy}>
              保留
            </Button>
            <Button
              variant="danger"
              busy={busy}
              onClick={() =>
                void act(async () => {
                  await remove(entity, id);
                  setOpen(false);
                  onDeleted?.();
                })
              }
            >
              确认删除
            </Button>
          </div>
        </Modal>
      )}
    </>
  );
}
/** 列表选中项走 URL（?sel=id）：刷新可恢复、回退可回到上一次选中；push 保留历史。 */
export function useSelection(key = 'sel'): [string, (id: string | null) => void] {
  const [params, setParams] = useSearchParams();
  const selected = params.get(key) || '';
  const select = (id: string | null) =>
    setParams((previous) => {
      const next = new URLSearchParams(previous);
      if (id) next.set(key, id);
      else next.delete(key);
      return next;
    });
  return [selected, select];
}
export function useNarrow(query = '(max-width: 1100px)') {
  const [narrow, setNarrow] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const media = window.matchMedia(query);
    const update = () => setNarrow(media.matches);
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, [query]);
  return narrow;
}
/** master-detail 右栏：宽屏 sticky 侧栏（未选中展示 idle 概览），≤1100 侧滑抽屉。 */
export function DetailSide({
  open,
  onClose,
  title,
  idle,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  idle?: ReactNode;
  children?: ReactNode;
}) {
  const narrow = useNarrow();
  const closeRef = useRef<HTMLButtonElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const overflow = document.body.style.overflow;
    if (narrow) {
      closeRef.current?.focus();
      document.body.style.overflow = 'hidden';
    }
    const key = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      // 对话框、搜索建议、行内折叠离用户更近时，Esc 先归它们处理。
      if (document.querySelector('dialog[open], .search-pop, tbody details[open]')) return;
      if ((event.target as HTMLElement | null)?.closest?.('.topbar-search')) return;
      close.current();
    };
    window.addEventListener('keydown', key);
    return () => {
      document.body.style.overflow = overflow;
      window.removeEventListener('keydown', key);
      if (previous?.isConnected) previous.focus({ preventScroll: true });
    };
  }, [open, narrow]);
  if (narrow) {
    if (!open) return null;
    return (
      <div className="md-drawer-layer">
        <button type="button" className="md-scrim" aria-label="关闭详情抽屉" tabIndex={-1} onClick={onClose} />
        <aside className="md-drawer" role="dialog" aria-modal="true" aria-label={title}>
          <div className="md-drawer-header">
            <h2 className="md-side-title" title={title}>
              {title}
            </h2>
            <button ref={closeRef} type="button" className="btn ghost icon" aria-label="关闭详情抽屉" onClick={onClose}>
              <X size={18} />
            </button>
          </div>
          <div className="md-drawer-body rail">{children}</div>
        </aside>
      </div>
    );
  }
  return (
    <aside className="md-side" aria-label={open ? title : '列表概览'}>
      {open && (
        <div className="md-side-header">
          <h2 className="md-side-title" title={title}>
            {title}
          </h2>
          <Button variant="ghost icon" aria-label="取消选中" onClick={onClose}>
            <X size={16} />
          </Button>
        </div>
      )}
      <div className="md-side-body rail">{open ? children : idle}</div>
    </aside>
  );
}
export function RailFacts({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="rail-facts">
      {items.map(([term, value], i) => (
        <div key={i}>
          <dt>{term}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}
export function Code({ value }: { value: unknown }) {
  const text = typeof value === 'string' ? value || '（空）' : JSON.stringify(value, null, 2);
  if (typeof value === 'string' && isDiff(value))
    return (
      <pre className="code">
        {value.split('\n').map((line, i) => (
          <span key={i} className={`code-line ${diffLineKind(line)}`}>
            {line || ' '}
            {'\n'}
          </span>
        ))}
      </pre>
    );
  return <pre className="code">{text}</pre>;
}
