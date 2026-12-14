import type { Navigator } from 'react-router-dom';
import type { Assertion, TestCase } from './types';

export interface EditState {
  dirty: boolean;
  busy: boolean;
}
export const UNSAVED_MESSAGE = '有未保存的修改。离开后这些修改将丢失，确定离开吗？';
export function allowLeave(state: EditState, confirm: () => boolean): boolean {
  return !state.busy && (!state.dirty || confirm());
}

type GuardedNavigator = Pick<Navigator, 'push' | 'replace' | 'go'>;
type Guard = { state: () => EditState; confirm: () => boolean };
const navigators = new WeakMap<GuardedNavigator, { guards: Set<Guard>; restore: () => void }>();
const popGuards = new Set<Guard>();
let lastHistoryIndex: number | null = null;
let restoringHistory = false;
let bypassPopCount = 0;

function historyIndex(): number | null {
  if (typeof window === 'undefined') return null;
  const idx = (window.history.state as { idx?: unknown } | null)?.idx;
  return typeof idx === 'number' && Number.isFinite(idx) ? idx : null;
}
function syncHistoryIndex() {
  const idx = historyIndex();
  if (idx !== null) lastHistoryIndex = idx;
}
function blockPopState(event: PopStateEvent) {
  // Stop BrowserRouter's popstate listener (registered after this module loads) before it updates location.
  event.stopImmediatePropagation();
  const current = historyIndex();
  if (current !== null && lastHistoryIndex !== null && current !== lastHistoryIndex) {
    restoringHistory = true;
    window.history.go(lastHistoryIndex - current);
  }
}
function handlePopState(event: PopStateEvent) {
  if (restoringHistory) {
    restoringHistory = false;
    event.stopImmediatePropagation();
    return;
  }
  if (bypassPopCount > 0) {
    bypassPopCount -= 1;
    syncHistoryIndex();
    return;
  }
  if (!popGuards.size) {
    syncHistoryIndex();
    return;
  }
  const active = [...popGuards].map((guard) => ({ guard, state: guard.state() }));
  if (active.some((item) => item.state.busy)) {
    blockPopState(event);
    return;
  }
  const dirty = active.find((item) => item.state.dirty);
  if (!dirty) {
    syncHistoryIndex();
    return;
  }
  if (dirty.guard.confirm()) {
    syncHistoryIndex();
    return;
  }
  blockPopState(event);
}
if (typeof window !== 'undefined') {
  // Registered at module evaluation, before BrowserRouter mounts its own popstate listener.
  window.addEventListener('popstate', handlePopState);
  syncHistoryIndex();
}

// BrowserRouter has no supported blocker API. Intercept its navigator methods and browser
// history traversal (popstate) before location changes; canceling restores the prior entry.
export function guardNavigator(navigator: GuardedNavigator, state: () => EditState, confirm: () => boolean): () => void {
  let entry = navigators.get(navigator);
  if (!entry) {
    const guards = new Set<Guard>();
    const originals = { push: navigator.push, replace: navigator.replace, go: navigator.go };
    const allowed = () => {
      const active = [...guards].map((guard) => ({ guard, state: guard.state() }));
      if (active.some((g) => g.state.busy)) return false;
      return active.find((g) => g.state.dirty)?.guard.confirm() ?? true;
    };
    const push: Navigator['push'] = (...args) => {
      if (allowed()) {
        originals.push.apply(navigator, args);
        syncHistoryIndex();
      }
    };
    const replace: Navigator['replace'] = (...args) => {
      if (allowed()) {
        originals.replace.apply(navigator, args);
        syncHistoryIndex();
      }
    };
    const go: Navigator['go'] = (...args) => {
      if (!allowed()) return;
      const delta = typeof args[0] === 'number' ? args[0] : 0;
      // Programmatic navigation already confirmed above; let this traversal through popstate.
      if (typeof window !== 'undefined' && delta !== 0) bypassPopCount += 1;
      originals.go.apply(navigator, args);
    };
    navigator.push = push;
    navigator.replace = replace;
    navigator.go = go;
    entry = {
      guards,
      restore: () => {
        if (navigator.push === push) navigator.push = originals.push;
        if (navigator.replace === replace) navigator.replace = originals.replace;
        if (navigator.go === go) navigator.go = originals.go;
      },
    };
    navigators.set(navigator, entry);
  }
  const guard = { state, confirm };
  entry.guards.add(guard);
  popGuards.add(guard);
  syncHistoryIndex();
  return () => {
    entry.guards.delete(guard);
    popGuards.delete(guard);
    if (!entry.guards.size) {
      entry.restore();
      navigators.delete(navigator);
    }
  };
}

// Memory only: form values can contain secrets and must never be persisted.
export function formSnapshot(root: HTMLElement): string {
  return JSON.stringify(
    Array.from(root.querySelectorAll<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>('form input, form textarea, form select, input[data-snapshot]'))
      .filter((el) => !['submit', 'button', 'reset'].includes(el.type) && (root.tagName !== 'DIALOG' || el.closest('dialog') === root))
      .map((el) => [
        el.tagName,
        el.type,
        el.name,
        el.tagName === 'SELECT' && (el as HTMLSelectElement).multiple
          ? Array.from((el as HTMLSelectElement).selectedOptions, (option) => option.value)
          : ['checkbox', 'radio'].includes(el.type)
            ? (el as HTMLInputElement).checked
            : el.value,
      ]),
  );
}
export function editSnapshot(value: unknown): string {
  return JSON.stringify(value, (_, item) =>
    item && typeof item === 'object' && !Array.isArray(item)
      ? Object.fromEntries(Object.entries(item).sort(([a], [b]) => a.localeCompare(b)))
      : item,
  );
}
export function jsonEditorValue(value: string): unknown {
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

export function parseAssertionExpected(type: Assertion['type'], text: string): unknown {
  if (type === 'status') return Number(text);
  if (type === 'contains') return text;
  return JSON.parse(text, (_, value: unknown) => {
    if (typeof value === 'number' && !Number.isFinite(value)) throw new Error('JSON 数字超出支持范围。');
    return value;
  });
}

export const CASE_DRAFT_KEY = 'radar-case-basic-draft-v1';
export type CaseDraft = Pick<TestCase, 'title' | 'systemId' | 'moduleId' | 'type' | 'priority'>;
function metadata(value: unknown): CaseDraft | null {
  if (!value || typeof value !== 'object') return null;
  const v = value as Record<string, unknown>;
  if (
    typeof v.title !== 'string' ||
    typeof v.systemId !== 'string' ||
    (v.moduleId !== undefined && typeof v.moduleId !== 'string') ||
    typeof v.type !== 'string' ||
    !['API', 'UI', 'UNIT', 'E2E', 'MANUAL'].includes(v.type) ||
    typeof v.priority !== 'string' ||
    !['P0', 'P1', 'P2'].includes(v.priority)
  )
    return null;
  return {
    title: v.title,
    systemId: v.systemId,
    moduleId: v.moduleId as string | undefined,
    type: v.type as TestCase['type'],
    priority: v.priority as TestCase['priority'],
  };
}
// Pick on both write and read. Never spread persisted JSON back into an editor.
export function encodeCaseDraft(value: unknown): string {
  const safe = metadata(value);
  if (!safe) throw new Error('基础信息无效，无法保存草稿。');
  return JSON.stringify({ version: 1, metadata: safe });
}
export function decodeCaseDraft(text: string | null): CaseDraft | null {
  try {
    const parsed = JSON.parse(text || 'null');
    return parsed?.version === 1 ? metadata(parsed.metadata) : null;
  } catch {
    return null;
  }
}
