/**
 * 三平台（Mock / RegressRadar / 对账 Check）跨平台深链的统一约定。
 *
 * - 参数名固定为 batch、traceId、runId，按该顺序输出到根路径 query。
 * - 对端基址集中在这里读取，可通过 VITE_MOCK_BASE_URL / VITE_RADAR_BASE_URL /
 *   VITE_CHECK_BASE_URL 覆盖，不在页面中散落硬编码。
 * - query 解析、链接生成、上下文存储与筛选回填均为纯函数，便于前端单测。
 */
export const CROSS_PLATFORM_FIELDS = ['batch', 'traceId', 'runId'] as const;
export type CrossPlatformField = (typeof CROSS_PLATFORM_FIELDS)[number];

export interface CrossPlatformContext {
  batch: string;
  traceId: string;
  runId: string;
}

export const EMPTY_CROSS_PLATFORM_CONTEXT: CrossPlatformContext = { batch: '', traceId: '', runId: '' };

export type CrossPlatformPlatform = 'mock' | 'radar' | 'check';
export type CrossPlatformBaseUrls = Record<CrossPlatformPlatform, string>;

const PLATFORM_ENV_KEYS: Record<CrossPlatformPlatform, string> = {
  mock: 'VITE_MOCK_BASE_URL',
  radar: 'VITE_RADAR_BASE_URL',
  check: 'VITE_CHECK_BASE_URL',
};

export const DEFAULT_CROSS_PLATFORM_BASE_URLS: CrossPlatformBaseUrls = {
  mock: 'http://localhost:5173/',
  radar: 'http://127.0.0.1:8767/',
  check: 'http://127.0.0.1:8000/',
};

export const CROSS_PLATFORM_STORAGE_KEY = 'radar-cross-platform-context';

type EnvRecord = Record<string, string | undefined>;

function readViteEnv(): EnvRecord {
  const env = (import.meta as ImportMeta & { env?: EnvRecord }).env;
  return env || {};
}

function normalizeBaseUrl(value: unknown, fallback: string): string {
  const text = typeof value === 'string' ? value.trim() : '';
  const base = text || fallback;
  return base.endsWith('/') ? base : `${base}/`;
}

export function readCrossPlatformBaseUrls(env: EnvRecord = readViteEnv()): CrossPlatformBaseUrls {
  return {
    mock: normalizeBaseUrl(env[PLATFORM_ENV_KEYS.mock], DEFAULT_CROSS_PLATFORM_BASE_URLS.mock),
    radar: normalizeBaseUrl(env[PLATFORM_ENV_KEYS.radar], DEFAULT_CROSS_PLATFORM_BASE_URLS.radar),
    check: normalizeBaseUrl(env[PLATFORM_ENV_KEYS.check], DEFAULT_CROSS_PLATFORM_BASE_URLS.check),
  };
}

export function getCrossPlatformBaseUrls(): CrossPlatformBaseUrls {
  return readCrossPlatformBaseUrls();
}

const clean = (value: unknown): string => (typeof value === 'string' ? value.trim() : '');

export function normalizeCrossPlatformContext(value: unknown): CrossPlatformContext {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return { ...EMPTY_CROSS_PLATFORM_CONTEXT };
  const input = value as Record<string, unknown>;
  return {
    batch: clean(input.batch),
    traceId: clean(input.traceId),
    runId: clean(input.runId),
  };
}

/** 读取 URL query 中的 batch / traceId / runId；缺失或空白字段按空值忽略，未知参数忽略。 */
export function readCrossPlatformQuery(params: URLSearchParams | string): CrossPlatformContext {
  const search = typeof params === 'string' ? new URLSearchParams(params) : params;
  return normalizeCrossPlatformContext({
    batch: search.get('batch'),
    traceId: search.get('traceId'),
    runId: search.get('runId'),
  });
}

export function hasCrossPlatformContext(context: Partial<CrossPlatformContext> | null | undefined): boolean {
  const normalized = normalizeCrossPlatformContext(context);
  return Boolean(normalized.batch || normalized.traceId || normalized.runId);
}

/** 按统一顺序生成 query（不带问号），空字段不输出。 */
export function buildCrossPlatformQuery(context: Partial<CrossPlatformContext> | null | undefined): string {
  const normalized = normalizeCrossPlatformContext(context);
  const params = new URLSearchParams();
  for (const field of CROSS_PLATFORM_FIELDS) {
    if (normalized[field]) params.set(field, normalized[field]);
  }
  return params.toString();
}

/** 生成目标平台根路径 + query 的深链地址。 */
export function buildCrossPlatformUrl(
  platform: CrossPlatformPlatform,
  context: Partial<CrossPlatformContext> | null | undefined,
  baseUrls: Partial<CrossPlatformBaseUrls> = readCrossPlatformBaseUrls(),
): string {
  const base = normalizeBaseUrl(baseUrls[platform], DEFAULT_CROSS_PLATFORM_BASE_URLS[platform]);
  const query = buildCrossPlatformQuery(context);
  return query ? `${base}?${query}` : base;
}

/**
 * 根路由收到深链后的落点：runId 优先进入执行详情；否则有 batch/traceId 时进入执行记录列表
 * （列表会自动回填 batch 筛选，traceId 留作跨平台上下文）；都没有则留在工作台。
 */
export function crossPlatformTargetPath(context: Partial<CrossPlatformContext> | null | undefined): string {
  const normalized = normalizeCrossPlatformContext(context);
  const query = buildCrossPlatformQuery(normalized);
  const suffix = query ? `?${query}` : '';
  if (normalized.runId) return `/runs/${encodeURIComponent(normalized.runId)}${suffix}`;
  if (normalized.batch || normalized.traceId) return `/runs${suffix}`;
  return '/';
}

/** 以单次运行可见的 batch / runId 为主，补上全局上下文里的 traceId；空字段不输出。 */
export function crossPlatformParamsForRun(
  run: { id?: string | null; batchNo?: string | null; traceId?: string | null },
  context?: Partial<CrossPlatformContext> | null,
): CrossPlatformContext {
  const current = normalizeCrossPlatformContext(context);
  return normalizeCrossPlatformContext({
    batch: run.batchNo || current.batch,
    traceId: run.traceId || current.traceId,
    runId: run.id || current.runId,
  });
}

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

function defaultSessionStorage(): StorageLike | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    return null;
  }
}

/** 刷新后仍保留全局深链上下文；仅存储非空字段，空上下文直接清理。 */
export function readStoredCrossPlatformContext(storage: StorageLike | null = defaultSessionStorage()): CrossPlatformContext {
  if (!storage) return { ...EMPTY_CROSS_PLATFORM_CONTEXT };
  try {
    const raw = storage.getItem(CROSS_PLATFORM_STORAGE_KEY);
    if (!raw) return { ...EMPTY_CROSS_PLATFORM_CONTEXT };
    return normalizeCrossPlatformContext(JSON.parse(raw));
  } catch {
    return { ...EMPTY_CROSS_PLATFORM_CONTEXT };
  }
}

export function writeStoredCrossPlatformContext(
  context: Partial<CrossPlatformContext> | null | undefined,
  storage: StorageLike | null = defaultSessionStorage(),
) {
  if (!storage) return;
  const normalized = normalizeCrossPlatformContext(context);
  try {
    if (hasCrossPlatformContext(normalized)) storage.setItem(CROSS_PLATFORM_STORAGE_KEY, JSON.stringify(normalized));
    else storage.removeItem(CROSS_PLATFORM_STORAGE_KEY);
  } catch {}
}

/** 初始化全局上下文：URL 里的深链参数优先，否则恢复本标签页之前保存的上下文。 */
export function resolveInitialCrossPlatformContext(
  search: string,
  storage: StorageLike | null = defaultSessionStorage(),
): CrossPlatformContext {
  const incoming = readCrossPlatformQuery(search);
  if (hasCrossPlatformContext(incoming)) return incoming;
  return readStoredCrossPlatformContext(storage);
}
