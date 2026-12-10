export interface RunPrefs {
  environmentId: string;
  parallel: number;
  retries: number;
  failFast: boolean;
}
const defaults: RunPrefs = { environmentId: '', parallel: 1, retries: 0, failFast: false };
const bounded = (value: unknown, min: number, max: number, fallback: number) => {
  const n = Number(value);
  return Number.isFinite(n) ? Math.min(max, Math.max(min, Math.round(n))) : fallback;
};
export function readRunPrefs(): RunPrefs {
  try {
    const raw = localStorage.getItem('radar-run-prefs');
    if (!raw) return defaults;
    const p = JSON.parse(raw) as Partial<RunPrefs>;
    return {
      environmentId: typeof p.environmentId === 'string' ? p.environmentId : '',
      parallel: bounded(p.parallel, 1, 8, 1),
      retries: bounded(p.retries, 0, 2, 0),
      failFast: p.failFast === true,
    };
  } catch {
    return defaults;
  }
}
export function writeRunPrefs(prefs: RunPrefs) {
  try {
    localStorage.setItem('radar-run-prefs', JSON.stringify(prefs));
  } catch {}
}
