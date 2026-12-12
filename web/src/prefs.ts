export interface RunPrefs {
  environmentId: string;
  parallel: number;
  retries: number;
  failFast: boolean;
  /** 最近使用的系统筛选；切换平台后回到上次所在平台。 */
  systemId: string;
  /** 每个系统记住最近使用的执行环境，切换系统时自动恢复，避免重记环境 ID。 */
  environmentBySystem: Record<string, string>;
}
const defaults: RunPrefs = {
  environmentId: '',
  parallel: 1,
  retries: 0,
  failFast: false,
  systemId: '',
  environmentBySystem: {},
};
const bounded = (value: unknown, min: number, max: number, fallback: number) => {
  const n = Number(value);
  return Number.isFinite(n) ? Math.min(max, Math.max(min, Math.round(n))) : fallback;
};
/** 只接受 id → id 的字符串映射，避免把任意本地数据写回选择器。 */
const idMap = (value: unknown): Record<string, string> => {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {};
  const result: Record<string, string> = {};
  for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
    if (typeof item === 'string' && item) result[key] = item;
  }
  return result;
};
export function readRunPrefs(): RunPrefs {
  try {
    const raw = localStorage.getItem('radar-run-prefs');
    if (!raw) return { ...defaults, environmentBySystem: {} };
    const p = JSON.parse(raw) as Partial<RunPrefs>;
    return {
      environmentId: typeof p.environmentId === 'string' ? p.environmentId : '',
      parallel: bounded(p.parallel, 1, 8, 1),
      retries: bounded(p.retries, 0, 2, 0),
      failFast: p.failFast === true,
      systemId: typeof p.systemId === 'string' ? p.systemId : '',
      environmentBySystem: idMap(p.environmentBySystem),
    };
  } catch {
    return { ...defaults, environmentBySystem: {} };
  }
}
export function writeRunPrefs(prefs: RunPrefs) {
  try {
    localStorage.setItem('radar-run-prefs', JSON.stringify(prefs));
  } catch {}
}
/** 合并写入：调用方只传自己关心的字段，不会丢掉其他系统的记忆。 */
export function patchRunPrefs(patch: Partial<RunPrefs>) {
  writeRunPrefs({ ...readRunPrefs(), ...patch });
}
export function rememberEnvironment(systemId: string, environmentId: string) {
  if (!systemId || !environmentId) return;
  const prefs = readRunPrefs();
  if (prefs.environmentBySystem[systemId] === environmentId && prefs.environmentId === environmentId) return;
  patchRunPrefs({
    environmentId,
    environmentBySystem: { ...prefs.environmentBySystem, [systemId]: environmentId },
  });
}
