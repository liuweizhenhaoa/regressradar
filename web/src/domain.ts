import type { CrossPlatformContext } from './crossPlatform.ts';
import type { Assertion, AssertionSuggestionPayload, CalibrationBatch, CaseStability, EnvironmentProbe, Result, RunDiff, RunDiffAssertionChange, RunInput, StringMap, TestCase } from './types.ts';
export const pretty = (value: unknown) => JSON.stringify(value, null, 2);
export const splitList = (value: string) => [
  ...new Set(
    value
      .split(/[,，\n]/)
      .map((s) => s.trim())
      .filter(Boolean),
  ),
];
export function parseJson(text: string, label: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    throw new Error(`${label}：JSON 格式无效，请检查引号、逗号和括号。`);
  }
}
export function isRecord(value: unknown): value is Record<string, unknown> {
  return !!value && typeof value === 'object' && !Array.isArray(value);
}
export function parseStringMap(text: string, label: string): StringMap {
  const value = parseJson(text, label);
  if (!isRecord(value)) throw new Error(`${label}必须是 JSON 对象，例如 {"key":"value"}。`);
  if (Object.values(value).some((v) => typeof v !== 'string')) throw new Error(`${label}的所有值必须是字符串。`);
  return value as StringMap;
}
export function parseArray<T>(text: string, label: string, validate?: (item: unknown) => boolean): T[] {
  const value = parseJson(text, label);
  if (!Array.isArray(value)) throw new Error(`${label}必须是 JSON 数组。`);
  if (validate && value.some((item) => !validate(item))) throw new Error(`${label}项目格式无效，请参照字段提示。`);
  return value as T[];
}
export const validExtract = (v: unknown) =>
  isRecord(v) && typeof v.name === 'string' && !!v.name.trim() && typeof v.path === 'string' && !!v.path.trim();
/** 结构化行编辑的宽松解析：解析不了返回 null，界面退回 JSON 原文继续编辑，绝不静默丢数据。 */
export function parseRows<T>(value: string): T[] | null {
  try {
    const parsed: unknown = JSON.parse(value);
    return Array.isArray(parsed) && parsed.every(isRecord) ? (parsed as T[]) : null;
  } catch {
    return null;
  }
}
/** 名称 / 值表格的宽松解析：非对象或含非字符串值时返回 null，保留旧 JSON 原文可编辑。 */
export function parseMapRows(value: string): [string, string][] | null {
  try {
    const parsed: unknown = JSON.parse(value);
    if (!isRecord(parsed) || Object.values(parsed).some((v) => typeof v !== 'string')) return null;
    return Object.entries(parsed) as [string, string][];
  } catch {
    return null;
  }
}
export function moveItem<T>(items: T[], from: number, to: number): T[] {
  if (from < 0 || to < 0 || from >= items.length || to >= items.length) return items;
  const next = [...items];
  const [item] = next.splice(from, 1);
  next.splice(to, 0, item);
  return next;
}
export function toggleId(ids: string[], id: string) {
  return ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id];
}
export const isActive = (status: string) => status === 'queued' || status === 'running';
export function canRetry(run: { status: string; results: { status: string }[] }) {
  return !isActive(run.status) && (run.status === 'error' || run.results.some((r) => r.status === 'failed' || r.status === 'error'));
}
export function recommendedSelection(caseIds: string[], scenarioIds: string[], scenarios: { id: string; steps: { caseId: string }[] }[]) {
  const covered = new Set(scenarios.filter((s) => scenarioIds.includes(s.id)).flatMap((s) => s.steps.map((step) => step.caseId)));
  return { caseIds: caseIds.filter((id) => !covered.has(id)), scenarioIds };
}
export function canExecuteCase(value: { type: string; automation: string }): boolean {
  return !['MANUAL', 'UNIT'].includes(value.type.toUpperCase()) && ['http', 'postman', 'browser'].includes(value.automation.toLowerCase());
}
export function validateScope(caseIds: string[], scenarioIds: string[]): string[] {
  const errors: string[] = [];
  if (!caseIds.length && !scenarioIds.length) errors.push('请至少选择一个用例或场景。');
  if (caseIds.length > 1000) errors.push('独立用例最多 1000 个，请按系统或优先级分批执行。');
  if (scenarioIds.length > 200) errors.push('场景最多 200 个，请分批执行。');
  return errors;
}
export function validateRun(input: RunInput): string[] {
  const errors: string[] = [];
  if (!input.name.trim()) errors.push('请输入任务名称。');
  if (!input.environmentId) errors.push('请选择执行环境。');
  errors.push(...validateScope(input.caseIds, input.scenarioIds));
  if (!Number.isInteger(input.parallel) || input.parallel < 1 || input.parallel > 8) errors.push('并发数必须是 1–8 的整数。');
  if (!Number.isInteger(input.retries) || input.retries < 0 || input.retries > 2) errors.push('重试次数必须是 0–2 的整数。');
  return errors;
}
export function environmentPayload<T extends Record<string, unknown>>(base: T, secretsText: string, deleteSecretKeys: string[]) {
  const secrets = parseStringMap(secretsText, '新增 / 替换密钥');
  if (Object.hasOwn(secrets, 'baseUrl')) throw new Error('baseUrl 是执行地址保留名，不能作为密钥；请使用基础 URL 字段。');
  return { ...base, ...(Object.keys(secrets).length ? { secrets } : {}), ...(deleteSecretKeys.length ? { deleteSecretKeys } : {}) };
}
export interface PostmanPreview {
  name: string;
  method: string;
  url: string;
  scripts: number;
}
export function previewPostman(collection: unknown): PostmanPreview[] {
  if (!isRecord(collection) || !Array.isArray(collection.item)) throw new Error('请选择有效的 Postman Collection（需要 item 数组）。');
  const rows: PostmanPreview[] = [];
  function walk(items: unknown[], prefix: string) {
    for (const item of items) {
      if (!isRecord(item)) continue;
      const name = `${prefix}${String(item.name || '未命名请求')}`;
      if (Array.isArray(item.item)) walk(item.item, `${name} / `);
      else if (item.request) {
        const request = isRecord(item.request) ? item.request : { url: item.request, method: 'GET' };
        const url = typeof request.url === 'string' ? request.url : isRecord(request.url) ? String(request.url.raw || '') : '';
        rows.push({ name, method: String(request.method || 'GET'), url, scripts: Array.isArray(item.event) ? item.event.length : 0 });
      }
    }
  }
  walk(collection.item, '');
  return rows;
}
// 骨架用例判定：Swagger 生成的「断言待校验」用例不计入验收通过率；标签容错首尾空白与大小写。
const SKELETON_MARKERS = new Set(['断言待校验', '骨架用例', 'skeleton', 'assertions-pending']);
function isSkeletonTag(tag: string): boolean {
  return SKELETON_MARKERS.has(tag.trim().toLowerCase()) || SKELETON_MARKERS.has(tag.trim());
}
export function isSkeletonCase(item: { tags: string[] }): boolean {
  return item.tags.some(isSkeletonTag);
}
// 批量校准：只摘掉骨架标记标签，其余标签原样保留（顺序不变）。
export function withoutSkeletonTags(tags: string[]): string[] {
  return tags.filter((tag) => !isSkeletonTag(tag));
}
// 批量校准写回载荷：断言替换为带 run 来源标记的建议，标签摘掉骨架标记；其余字段原样，id 由 URL 承载。
export function calibrationPayload(item: TestCase, suggestions: Assertion[]): Omit<TestCase, 'id'> {
  const payload = { ...item, assertions: suggestions, tags: withoutSkeletonTags(item.tags) } as Partial<TestCase>;
  delete payload.id;
  return payload as Omit<TestCase, 'id'>;
}
// 批量校准行摘要：建议出处与规模一眼可读，明细仍逐条列出供核对。
export function suggestionBrief(payload: AssertionSuggestionPayload): string {
  const code =
    payload.businessCode === null || payload.businessCode === undefined ? '' : ` · 业务码 ${JSON.stringify(payload.businessCode)}`;
  return `状态码 ${payload.responseStatus}${code} · ${payload.suggestions.length} 条断言 · 来自「${payload.runName || payload.runId}」`;
}
export function assertionBrief(assertion: Assertion): string {
  const op = assertion.op === 'ne' ? '≠' : '=';
  const path = assertion.path ? ` ${assertion.path}` : '';
  return `${assertion.type}${path} ${op} ${JSON.stringify(assertion.expected)}`;
}
// 批量校准记录落库载荷：before/after 断言与标签快照 + 来源 run，供刷新后一键回滚最近一次。
export interface CalibrationAppliedEntry {
  id: string;
  title: string;
  assertions: Assertion[];
  tags: string[];
  afterAssertions: Assertion[];
  afterTags: string[];
  runId?: string;
}
export function calibrationBatchPayload(applied: CalibrationAppliedEntry[]) {
  return {
    items: applied.map((entry) => ({
      caseId: entry.id,
      title: entry.title,
      ...(entry.runId ? { runId: entry.runId } : {}),
      before: { assertions: entry.assertions, tags: entry.tags },
      after: { assertions: entry.afterAssertions, tags: entry.afterTags },
    })),
  };
}
export function calibrationBatchBrief(batch: CalibrationBatch, now = Date.now()): string {
  return `最近批量校准：${batch.items.length} 条用例 · ${relativeTime(batch.createdAt, now)} · ${batch.operator}`;
}
export function undoOutcomeText(restored: number, skipped: { title: string }[]): string {
  return skipped.length
    ? `撤销完成：恢复 ${restored} 条，${skipped.length} 条跳过（原因见下）`
    : '已撤销本次批量校准，断言与标签恢复原样';
}
interface FilterableCase {
  id: string;
  title: string;
  tags: string[];
  systemId: string;
  priority: string;
  type: string;
  moduleId?: string;
}
export function filterCases<T extends FilterableCase>(
  cases: T[],
  filter: {
    query: string;
    systemId: string;
    priority: string;
    type: string;
    moduleId?: string;
    domainId?: string;
    /** 校准状态：pending=只看待校准骨架；ready=只看已校准（计入验收）；空/其他值=不筛。 */
    calibration?: string;
  },
  modules: { id: string; domainId?: string }[] = [],
) {
  const q = filter.query.trim().toLowerCase();
  const calibration = filter.calibration === 'pending' || filter.calibration === 'ready' ? filter.calibration : '';
  return cases.filter(
    (c) =>
      (!q || [c.id, c.title, ...c.tags].join(' ').toLowerCase().includes(q)) &&
      (!filter.systemId || c.systemId === filter.systemId) &&
      (!filter.priority || c.priority === filter.priority) &&
      (!filter.type || c.type === filter.type) &&
      (!filter.moduleId || c.moduleId === filter.moduleId) &&
      (!filter.domainId || modules.find((m) => m.id === c.moduleId)?.domainId === filter.domainId) &&
      (!calibration || (calibration === 'pending') === isSkeletonCase(c)),
  );
}
export function capabilityOf<T extends { id: string; domainId?: string }>(modules: T[], caseItem: { moduleId?: string }): T | undefined {
  return modules.find((m) => m.id === caseItem.moduleId);
}
export function domainOf<T extends { id: string }>(domains: T[], capability?: { domainId?: string }): T | undefined {
  return domains.find((d) => d.id === capability?.domainId);
}
export function runSystemIds(
  cases: { id: string; systemId?: string }[],
  scenarios: { id: string; systemId?: string; steps: { caseId: string }[] }[],
  caseIds: string[],
  scenarioIds: string[],
): string[] {
  const picked = scenarios.filter((s) => scenarioIds.includes(s.id));
  const ids = new Set<string>();
  for (const c of cases) if (caseIds.includes(c.id) && c.systemId) ids.add(c.systemId);
  for (const s of picked) {
    if (s.systemId) ids.add(s.systemId);
    for (const step of s.steps) {
      const systemId = cases.find((c) => c.id === step.caseId)?.systemId;
      if (systemId) ids.add(systemId);
    }
  }
  return [...ids].sort();
}
export interface CoverageStat {
  runs: number;
  passed: number;
  failed: number;
  blocked?: number;
  lastRunAt: string | null;
  lastStatus: string | null;
}
export interface CapabilityCoverageRow<T extends { id: string; name: string; systemId: string; domainId?: string }> {
  capability: T;
  caseCount: number;
  executableCount: number;
  scenarioCount: number;
  runs: number;
  passed: number;
  failed: number;
  blocked: number;
  lastRunAt: string | null;
  lastStatus: string | null;
}
export interface CoverageGroup {
  id: string;
  name: string;
  capCount: number;
  assetCovered: number;
  executed: number;
  verified: number;
  runs: number;
  passed: number;
  failed: number;
  blocked: number;
}
export interface SystemCoverageGroup extends CoverageGroup {
  unassignedCases: number;
}
export function coverageRollup<T extends { id: string; name: string; systemId: string; domainId?: string }>(input: {
  systems: { id: string; name: string }[];
  domains: { id: string; name: string; systemId: string }[];
  modules: T[];
  cases: { id: string; systemId?: string; moduleId?: string; type: string; automation: string }[];
  scenarios: { steps: { caseId: string }[] }[];
  stats: Record<string, CoverageStat>;
}): { capabilities: CapabilityCoverageRow<T>[]; domains: CoverageGroup[]; systems: SystemCoverageGroup[] } {
  const caseById = new Map(input.cases.map((c) => [c.id, c]));
  const capabilities = input.modules.map((capability) => {
    const branch = input.cases.filter((c) => c.moduleId === capability.id);
    const stat = input.stats[capability.id];
    return {
      capability,
      caseCount: branch.length,
      executableCount: branch.filter(canExecuteCase).length,
      scenarioCount: input.scenarios.filter((s) => s.steps.some((step) => caseById.get(step.caseId)?.moduleId === capability.id)).length,
      runs: stat?.runs ?? 0,
      passed: stat?.passed ?? 0,
      failed: stat?.failed ?? 0,
      blocked: stat?.blocked ?? 0,
      lastRunAt: stat?.lastRunAt ?? null,
      lastStatus: stat?.lastStatus ?? null,
    };
  });
  const summarize = (id: string, name: string, rows: CapabilityCoverageRow<T>[]): CoverageGroup => ({
    id,
    name,
    capCount: rows.length,
    assetCovered: rows.filter((r) => r.executableCount > 0).length,
    executed: rows.filter((r) => r.runs > 0).length,
    verified: rows.filter((r) => r.lastStatus === 'passed').length,
    runs: rows.reduce((n, r) => n + r.runs, 0),
    passed: rows.reduce((n, r) => n + r.passed, 0),
    failed: rows.reduce((n, r) => n + r.failed, 0),
    blocked: rows.reduce((n, r) => n + r.blocked, 0),
  });
  const domains = input.domains.map((d) =>
    summarize(
      d.id,
      d.name,
      capabilities.filter((r) => r.capability.domainId === d.id),
    ),
  );
  const systems = input.systems.map((s) => ({
    ...summarize(
      s.id,
      s.name,
      capabilities.filter((r) => r.capability.systemId === s.id),
    ),
    unassignedCases: input.cases.filter((c) => c.systemId === s.id && !c.moduleId).length,
  }));
  return { capabilities, domains, systems };
}
export function environmentsForRun<T extends { systemId?: string | null }>(environments: T[], systemIds: string[]): T[] {
  if (!systemIds.length) return environments;
  return environments.filter((e) => !e.systemId || systemIds.includes(e.systemId));
}
export const TIMEOUT_MIN_SECONDS = 1;
export const TIMEOUT_MAX_SECONDS = 60;
export const TIMEOUT_SECONDS_ERROR = '超时时间需在 1–60 秒之间。';
/** Validate a numeric HTTP timeout with the same 1–60 second rule used by quick request and case editor. */
export function timeoutSecondsError(value: unknown): string {
  return typeof value === 'number' && Number.isFinite(value) && value >= TIMEOUT_MIN_SECONDS && value <= TIMEOUT_MAX_SECONDS
    ? ''
    : TIMEOUT_SECONDS_ERROR;
}
/** Parse an HTTP timeout input with the same 1–60 second rule used by send, save-as-case and case editor. */
export function parseTimeoutSeconds(value: string): { seconds: number | null; error: string } {
  const text = value.trim();
  if (!text) return { seconds: null, error: TIMEOUT_SECONDS_ERROR };
  const seconds = Number(text);
  if (timeoutSecondsError(seconds)) return { seconds: null, error: TIMEOUT_SECONDS_ERROR };
  return { seconds, error: '' };
}
export function validateCase(value: unknown): string[] {
  if (!isRecord(value)) return ['用例必须是 JSON 对象。'];
  const errors: string[] = [];
  if (typeof value.title !== 'string' || !value.title.trim()) errors.push('请输入用例标题。');
  if (typeof value.systemId !== 'string' || !value.systemId) errors.push('请选择所属系统。');
  if (!['http', 'postman', 'browser', 'manual'].includes(String(value.automation))) errors.push('执行方式无效。');
  if (['UNIT', 'MANUAL'].includes(String(value.type)) && value.automation !== 'manual')
    errors.push('UNIT / MANUAL 尚不支持自动执行，请选择手动验证。');
  if (value.automation === 'http') {
    const r = isRecord(value.request) ? value.request : {};
    if (typeof r.url !== 'string' || !r.url.trim()) errors.push('HTTP 请求 URL 不能为空。');
    if (timeoutSecondsError(r.timeout)) errors.push(TIMEOUT_SECONDS_ERROR);
    if (r.headers !== undefined && (!isRecord(r.headers) || Object.values(r.headers).some((v) => typeof v !== 'string')))
      errors.push('请求头必须是字符串键值对象。');
  }
  if (value.automation === 'postman' && (!value.collectionId || !value.itemId))
    errors.push('Postman 用例必须通过 Collection 导入，保留 collectionId 与 itemId。');
  if (value.automation === 'browser') {
    if (!Array.isArray(value.browserSteps) || !value.browserSteps.length) errors.push('请添加至少一个浏览器步骤。');
    else
      value.browserSteps.forEach((s, i) => {
        if (!isRecord(s) || !['goto', 'click', 'fill', 'expect_text', 'expect_url'].includes(String(s.action)))
          errors.push(`浏览器步骤 ${i + 1} action 无效。`);
        else {
          if (['click', 'fill', 'expect_text'].includes(String(s.action)) && !s.selector)
            errors.push(`浏览器步骤 ${i + 1} 需要 selector。`);
          if (['goto', 'fill', 'expect_text', 'expect_url'].includes(String(s.action)) && typeof s.value !== 'string')
            errors.push(`浏览器步骤 ${i + 1} 需要字符串 value。`);
        }
      });
  }
  if (value.assertions !== undefined) {
    if (!Array.isArray(value.assertions)) errors.push('断言必须为数组。');
    else
      for (const a of value.assertions) {
        if (!isRecord(a) || !['status', 'json', 'contains', 'duration'].includes(String(a.type)) || !('expected' in a))
          errors.push('每条断言需要 type（status/json/contains/duration）和 expected。');
        else if (a.type === 'json' && !a.path) errors.push('JSON 断言需要 path。');
        else if (
          a.type === 'duration' &&
          (!Array.isArray(a.expected) ||
            a.expected.length !== 2 ||
            a.expected.some((v) => typeof v !== 'number' || !Number.isFinite(v)) ||
            a.expected[0] < 0 ||
            a.expected[0] > a.expected[1])
        )
          errors.push('耗时断言 expected 必须是 [最小毫秒, 最大毫秒] 且最小值不大于最大值。');
        else if (a.op !== undefined && !['eq', 'ne'].includes(String(a.op))) errors.push('断言 op 仅支持 eq / ne。');
        else if (a.op === 'ne' && a.type !== 'json') errors.push('只有 JSON 断言支持 ne（不等于）比较。');
      }
  }
  if (value.extract !== undefined && (!Array.isArray(value.extract) || !value.extract.every(validExtract)))
    errors.push('变量提取需要非空 name 和 path。');
  return errors;
}
// 后端固定英文提示的中文对照：只翻译已知原文，未知消息原样透出，不臆造原因。
const BACKEND_MESSAGE_ZH: Record<string, string> = {
  'Entity is still referenced and cannot be deleted': '仍被其他记录引用，无法删除；请先解除引用（场景步骤、能力归属或环境绑定）。',
  'Entity ID already exists': '记录 ID 已存在，请刷新工作区后重试。',
  'System code must be unique': '系统标识已被占用，请换一个唯一标识。',
  'Domain is referenced by capabilities in its current system': '该域下仍有能力，无法删除；请先移动或删除这些能力。',
  'Module is referenced by cases in its current system': '该能力下仍有分支用例，无法删除；请先调整用例归属。',
  'Wait for the run to finish before retrying': '任务仍在执行，结束后才能重试失败项。',
  'The original run snapshot is unavailable': '原执行快照已不可用，无法按原快照重试；请改用按最新配置重跑。',
};
export const plainBackendMessage = (text: string): string => BACKEND_MESSAGE_ZH[text.trim()] ?? text;
export function errorMessage(error: unknown): string {
  if (error instanceof Error) return plainBackendMessage(error.message);
  if (isRecord(error) && 'detail' in error) {
    if (typeof error.detail === 'string') return plainBackendMessage(error.detail);
    if (Array.isArray(error.detail))
      return error.detail
        .map((d) => {
          if (!isRecord(d)) return String(d);
          const loc = Array.isArray(d.loc) ? d.loc.filter((x) => x !== 'body').join('.') : '';
          if (loc === 'request.timeout' || loc === 'timeout') return `超时（秒）：${TIMEOUT_SECONDS_ERROR}`;
          return `${loc || '字段'}: ${d.msg || '无效值'}`;
        })
        .join('；');
  }
  return '请求失败，请检查后端服务或稍后重试。';
}
export function formatDate(value?: string) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime())
    ? value
    : d.toLocaleString('zh-CN', { hour12: false, timeZone: 'Asia/Shanghai' });
}
export function relativeTime(value?: string, now = Date.now()): string {
  if (!value) return '—';
  const t = new Date(value).getTime();
  if (Number.isNaN(t)) return value;
  const diff = now - t;
  if (diff < 45_000) return '刚刚';
  if (diff < 3_600_000) return `${Math.floor(diff / 60_000)} 分钟前`;
  if (diff < 86_400_000) return `${Math.floor(diff / 3_600_000)} 小时前`;
  if (diff < 7 * 86_400_000) return `${Math.floor(diff / 86_400_000)} 天前`;
  const d = new Date(t);
  const parts = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    month: 'numeric',
    day: 'numeric',
  }).formatToParts(d);
  const month = parts.find((part) => part.type === 'month')?.value;
  const day = parts.find((part) => part.type === 'day')?.value;
  return `${Number(month)}月${Number(day)}日`;
}
export function formatMs(ms?: number | null): string {
  const v = Number(ms ?? 0);
  if (!Number.isFinite(v) || v <= 0) return '0 ms';
  if (v < 1000) return `${Math.round(v)} ms`;
  if (v < 60_000) return `${(v / 1000).toFixed(2).replace(/\.?0+$/, '')} 秒`;
  return `${Math.floor(v / 60_000)} 分 ${Math.floor((v % 60_000) / 1000)} 秒`;
}
export function durationLabel(start?: string, end?: string): string {
  if (!start || !end) return '';
  const a = new Date(start).getTime();
  const b = new Date(end).getTime();
  if (Number.isNaN(a) || Number.isNaN(b) || b < a) return '';
  const ms = b - a;
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} 秒`;
  return `${Math.floor(ms / 60_000)} 分 ${Math.floor((ms % 60_000) / 1000)} 秒`;
}
export function resultHint(result: {
  status: string;
  error?: string;
  contractHint?: string;
  assertions?: { name: string; passed: boolean; error?: string }[];
}): string {
  // 环境契约漂移（如追踪开关切换）优先于原始断言差异：先说明「不是业务回归」，再给恢复路径。
  const failed = result.assertions?.find((a) => !a.passed);
  const hint = result.contractHint
    ? result.contractHint
    : failed
      ? `${assertionLabel(failed.name)}：${displayResultError(failed.error || '未通过')}`
      : displayResultError(result.error || '');
  return hint.length > 80 ? `${hint.slice(0, 80)}…` : hint;
}
// 失败分流：把「契约漂移（疑似上游变更）」与业务断言失败、执行异常分开，避免把环境契约切换误判成业务回归。
// 只读归类，不改执行结果与验收口径；场景按叶子步骤分流（父行只是汇总，不重复计数）。
export interface FailureTriageItem {
  resultId: string;
  stepId?: string;
  caseId?: string;
  name: string;
  status: string;
  hint: string;
  contractHint?: string;
}
export interface FailureTriage {
  drift: FailureTriageItem[];
  business: FailureTriageItem[];
  execution: FailureTriageItem[];
  total: number;
}
export function triageFailures(results: Result[]): FailureTriage {
  const triage: FailureTriage = { drift: [], business: [], execution: [], total: 0 };
  const push = (result: Result, resultId: string, stepId?: string) => {
    if (result.status !== 'failed' && result.status !== 'error' && result.status !== 'blocked') return;
    const item: FailureTriageItem = {
      resultId,
      ...(stepId ? { stepId } : {}),
      ...(result.caseId ? { caseId: result.caseId } : {}),
      name: result.name,
      status: result.status,
      hint: resultHint(result),
      ...(result.contractHint ? { contractHint: result.contractHint } : {}),
    };
    if (result.status === 'failed' && result.contractHint) triage.drift.push(item);
    else if (result.status === 'failed') triage.business.push(item);
    else triage.execution.push(item);
    triage.total += 1;
  };
  for (const result of results) {
    const steps = result.steps || [];
    if (steps.length) {
      for (const step of steps) push(step, result.id, step.id);
      // 兜底：父行异常但叶子全部正常（如执行器在汇总阶段报错），仍要能被看到。
      if (!steps.some((s) => s.status === 'failed' || s.status === 'error' || s.status === 'blocked')) push(result, result.id);
    } else {
      push(result, result.id);
    }
  }
  return triage;
}
export function triageSummary(triage: FailureTriage): string {
  return `契约漂移（疑似上游变更）${triage.drift.length} · 业务断言失败 ${triage.business.length} · 执行异常 ${triage.execution.length}`;
}
// 回归差异摘要：先说清「相对哪次基线」，再给新增失败/恢复/持续失败计数；范围变化只在非零时出现。
// 断言级差异文案：翻转给基线→目标，新增/移除只给存在一侧的状态。
export function assertionChangeLabel(change: RunDiffAssertionChange): string {
  const state = (passed: boolean | null) => (passed === null ? '' : passed ? '通过' : '失败');
  const name = change.name || '断言';
  if (change.kind === 'flipped') return `${name}：${state(change.basePassed)} → ${state(change.targetPassed)}`;
  if (change.kind === 'added') return `${name}：新增断言 · ${state(change.targetPassed)}`;
  return `${name}：移除断言 · 原${state(change.basePassed)}`;
}
export function runDiffSummary(diff: RunDiff): string {
  if (!diff.base) return diff.note || '没有更早的已完成任务可对比。';
  const parts = [
    `新增失败 ${diff.newlyFailed.length}`,
    `恢复通过 ${diff.newlyPassed.length}`,
    `持续失败 ${diff.stillFailed.length}`,
  ];
  if (diff.added.length) parts.push(`新增用例 ${diff.added.length}`);
  if (diff.removed.length) parts.push(`移除用例 ${diff.removed.length}`);
  return `对比「${diff.base.name}」（${diff.comparedCases} 条共同用例）：${parts.join('，')}。`;
}
// 稳定性摘要：通过率与翻转次数说清「这条用例可不可信」；flaky 时提示先复跑再判定回归。
// 契约漂移降权翻转单独说明：环境契约切换不是业务横跳，避免把降权误读成统计出错。
export function stabilitySummary(item: CaseStability): string {
  const rate = Math.round(item.passRate * 100);
  const base = `最近 ${item.executions} 次执行：通过 ${item.passed} 次（${rate}%），通过/失败切换 ${item.flips} 次`;
  const drift = item.contractFlips
    ? `另有 ${item.contractFlips} 次通过/失败切换由环境契约切换解释（结果带契约漂移诊断），已降权不计入切换次数与 flaky 判定。`
    : '';
  if (item.flaky) return `${base}。${drift}结果反复横跳，疑似不稳定（flaky）用例：失败先复跑确认，再判定是否业务回归。`;
  return `${base}。${drift}`;
}
// 稳定性统计窗口：默认按最近 N 次；时间窗把「当下稳不稳」与更早的历史翻转分开。
export const stabilityWindows = [
  { id: 'recent', name: '最近 10 次' },
  { id: '7d', name: '近 7 天' },
  { id: '30d', name: '近 30 天' },
];
export function stabilityQuery(window: string): string {
  if (window === '7d') return '?days=7';
  if (window === '30d') return '?days=30';
  return '?limit=10';
}
export function stabilityWindowNote(window: string, runsConsidered: number): string {
  const label = window === '7d' ? '近 7 天' : '近 30 天';
  if (!runsConsidered) return `${label}内没有已完成执行，换个窗口或先跑一轮回归。`;
  return `${label}窗口 · 覆盖 ${runsConsidered} 次已完成执行。`;
}
// 环境连通性徽标：未配置 / 未验证 / 已验证 / 失败四态，失败原因在详情里给全文。
export function probeBadge(baseUrl: string, probe?: EnvironmentProbe): string {
  if (!baseUrl) return '缺少基础地址';
  if (!probe) return '已配置基础地址 · 连通性未验证';
  return probe.ok ? `连通性已验证 · HTTP ${probe.status}` : '连通性测试失败 · 详见下方原因';
}
// 列表连通性列：探测中 / 无地址 / 未测试 / 可达（带 HTTP 状态）/ 不可达五态短标签。
export function probeCellLabel(baseUrl: string, probe: EnvironmentProbe | undefined, probing: boolean): string {
  if (probing) return '探测中…';
  if (!baseUrl) return '无基础地址';
  if (!probe) return '未测试';
  return probe.ok ? `可达 · HTTP ${probe.status}` : '不可达';
}
// 执行前连通性预检：skip=环境无基础地址（用例用绝对 URL）；checking=探测中；
// ok/unreachable=探测结论；unknown=预检请求本身失败（不阻断执行，只提示）。
export type PreflightStatus = 'skip' | 'checking' | 'ok' | 'unreachable' | 'unknown';
export function preflightStatus(baseUrl: string, busy: boolean, probe: EnvironmentProbe | null, error: string): PreflightStatus {
  if (!baseUrl) return 'skip';
  if (busy) return 'checking';
  if (probe) return probe.ok ? 'ok' : 'unreachable';
  if (error) return 'unknown';
  return 'checking';
}
// 探测中禁止提交（避免抢跑）；不可达必须显式勾选知晓风险后才放行；其余状态不阻断。
export function preflightBlocksSubmit(status: PreflightStatus, acknowledged: boolean): boolean {
  return status === 'checking' || (status === 'unreachable' && !acknowledged);
}
const AUTOMATION_LABELS: Record<string, string> = { http: 'HTTP', browser: '浏览器', postman: 'Postman', manual: '手动' };
export function automationLabel(value: string): string {
  return AUTOMATION_LABELS[value] || value;
}
const ASSERTION_LABELS: Record<string, string> = { status: '状态码', json: 'JSON 字段', 'json≠': 'JSON 字段≠', contains: '内容包含', duration: '耗时' };
export function assertionLabel(value: string): string {
  if (ASSERTION_LABELS[value]) return ASSERTION_LABELS[value];
  const split = value.indexOf(': ');
  if (split > 0 && ASSERTION_LABELS[value.slice(0, split)]) return `${ASSERTION_LABELS[value.slice(0, split)]}: ${value.slice(split + 2)}`;
  return value;
}
// 应用「按最近执行建议断言」后的提示：说明出处与确认义务，避免把当前行为误当确认契约。
export function assertionSuggestionNotice(payload: AssertionSuggestionPayload): string {
  const code =
    payload.businessCode === null || payload.businessCode === undefined
      ? ''
      : `，业务码 ${JSON.stringify(payload.businessCode)}`;
  return `已按最近执行「${payload.runName || payload.runId}」（${payload.executedAt}）的实际响应填入 ${payload.suggestions.length} 条断言建议：状态码 ${payload.responseStatus}${code}，均带来源标记 run:${payload.runId}。建议代表当前行为而非确认契约，请人工核对后保存，并按需移除「断言待校验」标签。`;
}
export function displayResultError(text: string): string {
  if (text === 'Manual, UNIT, or unconfigured automation cannot execute')
    return '手动 / UNIT / 未配置执行方式的用例不参与自动执行，需人工处理。';
  const m = /^Expected (.+); received (.+)$/.exec(text);
  return m ? `期望 ${m[1]}，实际 ${m[2]}` : text;
}
export function isDiff(text: string): boolean {
  return text.startsWith('diff --git') || /^--- [^\n]+\n\+\+\+ /.test(text);
}
export function diffLineKind(line: string): 'file' | 'hunk' | 'add' | 'del' | '' {
  if (line.startsWith('diff --git') || line.startsWith('--- ') || line.startsWith('+++ ')) return 'file';
  if (line.startsWith('@@')) return 'hunk';
  if (line.startsWith('+')) return 'add';
  if (line.startsWith('-')) return 'del';
  return '';
}
export function searchAssets<
  C extends { id: string; title: string; tags: string[] },
  S extends { id: string; name: string },
  M extends { id: string; name: string; systemId: string; domainId?: string },
  H extends { id: string; title: string },
>(
  data: {
    cases: C[];
    scenarios: S[];
    modules: M[];
    changes: H[];
    systems: { id: string; name: string }[];
    domains: { id: string; name: string }[];
  },
  query: string,
) {
  const q = query.trim().toLowerCase();
  const matches = (...values: string[]) => !!q && values.join(' ').toLowerCase().includes(q);
  return {
    capabilities: data.modules
      .filter((m) =>
        matches(
          m.id,
          m.name,
          data.systems.find((s) => s.id === m.systemId)?.name || '',
          data.domains.find((d) => d.id === m.domainId)?.name || '',
        ),
      )
      .slice(0, 4),
    cases: data.cases.filter((c) => matches(c.id, c.title, ...c.tags)).slice(0, 4),
    scenarios: data.scenarios.filter((s) => matches(s.id, s.name)).slice(0, 3),
    changes: data.changes.filter((c) => matches(c.id, c.title)).slice(0, 3),
  };
}
export interface WorkspaceProgress {
  systems: number;
  cases: number;
  environments: number;
  runs: number;
  changes: number;
  pendingChanges: number;
  latestRunId?: string;
  latestFailureId?: string;
}
export interface NextStep {
  label: string;
  title: string;
  text: string;
  to: string;
  cta: string;
  secondary?: { label: string; to: string };
}
export function nextStep(p: WorkspaceProgress): NextStep {
  const setup = [
    {
      done: p.systems > 0,
      title: '建立系统边界',
      text: '先维护系统、域、能力与代码路径，影响分析才有依据。',
      to: '/systems',
      cta: '前往系统 · 域 · 能力',
    },
    {
      done: p.cases > 0,
      title: '准备测试资产',
      text: '创建用例或导入 Postman Collection，回归才有可执行内容。',
      to: '/cases',
      cta: '创建或导入用例',
    },
    {
      done: p.environments > 0,
      title: '配置执行环境',
      text: '设置目标地址、变量与密钥，执行器才能访问真实服务。',
      to: '/environments',
      cta: '配置执行环境',
    },
    {
      done: p.runs > 0,
      title: '启动真实回归',
      text: '选择验证范围并交给真实执行器，产出第一份回归报告。',
      to: '/regression',
      cta: '创建回归任务',
    },
  ];
  const index = setup.findIndex((s) => !s.done);
  if (index >= 0) return { label: `准备 ${index + 1} / 4`, ...setup[index] };
  const secondary = p.latestRunId ? { label: '查看最新报告', to: '/runs/' + p.latestRunId } : undefined;
  if (p.latestFailureId)
    return {
      label: '优先处理',
      title: '查看最近未通过的回归',
      text: '先定位失败原因；修复后按最新配置重跑，或使用原快照复现问题。',
      to: '/runs/' + p.latestFailureId,
      cta: '定位失败',
      secondary,
    };
  if (!p.changes)
    return {
      label: '下一步',
      title: '登记代码变更',
      text: '回归从真实变更开始：粘贴 diff 或说明改动能力，再分析影响范围。',
      to: '/changes',
      cta: '登记变更',
      secondary,
    };
  if (p.pendingChanges > 0)
    return {
      label: '下一步',
      title: '发起回归验证',
      text: `还有 ${p.pendingChanges} 条变更待验证：分析影响、确认范围，再发起执行。`,
      to: '/regression',
      cta: '发起回归',
      secondary,
    };
  return {
    label: '当前状态',
    title: '变更已获得验证依据',
    text: '已验证当前记录的变更；新增改动后重新分析，持续关注环境与覆盖缺口。',
    to: '/coverage',
    cta: '查看覆盖缺口',
    secondary,
  };
}

export interface TrendPoint {
  id: string;
  name: string;
  status: string;
  createdAt: string;
  rate: number;
}
export function runTrend(
  runs: { id: string; name: string; status: string; createdAt: string; stats: { total: number; passed: number } }[],
  limit = 10,
): TrendPoint[] {
  return runs
    .filter((r) => (r.status === 'passed' || r.status === 'failed' || r.status === 'error') && r.stats.total > 0)
    .sort((a, b) => new Date(b.createdAt).getTime() - new Date(a.createdAt).getTime())
    .slice(0, limit)
    .reverse()
    .map((r) => ({ id: r.id, name: r.name, status: r.status, createdAt: r.createdAt, rate: r.stats.passed / r.stats.total }));
}
export function uncoveredModules<T extends { id: string }>(modules: T[], cases: { moduleId?: string | null }[]): T[] {
  const covered = new Set(cases.map((c) => c.moduleId));
  return modules.filter((m) => !covered.has(m.id));
}
export function p0OutsideScenarios<T extends { id: string; priority: string }>(
  cases: T[],
  scenarios: { steps: { caseId: string }[] }[],
): T[] {
  const referenced = new Set(scenarios.flatMap((s) => s.steps.map((step) => step.caseId)));
  return cases.filter((c) => c.priority === 'P0' && !referenced.has(c.id));
}
export function resultCounts(results: { status: string }[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const r of results) counts[r.status] = (counts[r.status] || 0) + 1;
  return counts;
}
const RUN_STATUSES = ['queued', 'running', 'passed', 'failed', 'error', 'cancelled'];
export function makeBatchNo(now: Date = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, '0');
  return `WB-${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
}
export function isValidBatchNo(value: string): boolean {
  const text = value.trim();
  return text.length > 0 && text.length <= 100 && !/[\u0000-\u001f\u007f]/.test(text);
}
export const RUN_PAGE_SIZES = [20, 50, 100];
export function readRunList(
  params: URLSearchParams,
  context?: Partial<CrossPlatformContext> | null,
): { query: string; status: string; batch: string; offset: number; size: number } {
  const status = params.get('status') || '';
  const sizeParam = Number.parseInt(params.get('size') || '20', 10);
  const size = RUN_PAGE_SIZES.includes(sizeParam) ? sizeParam : 20;
  const page = Number.parseInt(params.get('page') || '1', 10);
  return {
    query: params.get('q') || '',
    status: RUN_STATUSES.includes(status) ? status : '',
    // 跨平台深链过来的批次筛选：URL 未显式带 batch 时从全局上下文回填。
    batch: params.get('batch') || context?.batch?.trim() || '',
    offset: Number.isFinite(page) && page > 1 ? (page - 1) * size : 0,
    size,
  };
}
export function runListSearch(state: { query: string; status: string; batch?: string; offset: number; size?: number }): string {
  const size = state.size && RUN_PAGE_SIZES.includes(state.size) ? state.size : 20;
  const params = new URLSearchParams();
  if (state.query) params.set('q', state.query);
  if (state.status) params.set('status', state.status);
  if (state.batch) params.set('batch', state.batch);
  if (state.offset > 0) params.set('page', String(state.offset / size + 1));
  if (size !== 20) params.set('size', String(size));
  const text = params.toString();
  return text ? `?${text}` : '';
}
/** Read systems page filters from URL so refresh and direct links restore the same state. */
export function readSystemListFilters(params: URLSearchParams): {
  query: string;
  systemId: string;
  domainId: string;
  showArchived: boolean;
} {
  const archived = params.get('archived') || params.get('showArchived') || '';
  return {
    query: params.get('q') || '',
    systemId: params.get('system') || '',
    domainId: params.get('domain') || '',
    showArchived: archived === '1' || archived === 'true',
  };
}
/** Keep the last successful run page visible while a new key is loading (stale-while-revalidate). */
export function resolveRunPageDisplay<T>(
  loaded: { key: string; page: T } | null,
  activeKey: string,
  pendingKey: string,
): { page: T | null; stale: boolean; loading: boolean } {
  return {
    page: loaded?.page ?? null,
    stale: !!loaded && loaded.key !== activeKey,
    loading: pendingKey === activeKey,
  };
}
export function parseScopeParams(
  params: URLSearchParams,
  cases: { id: string }[],
  scenarios: { id: string }[],
): { caseIds: string[]; scenarioIds: string[] } {
  const wanted = [...(params.get('cases') || '').split(','), params.get('case') || ''].filter(Boolean);
  const caseIds = [...new Set(wanted)].filter((id) => cases.some((c) => c.id === id));
  const scenarioIds = [...new Set((params.get('scenario') || '').split(',').filter(Boolean))].filter((id) =>
    scenarios.some((s) => s.id === id),
  );
  return { caseIds, scenarioIds };
}
export function nextHitIndex(key: 'ArrowDown' | 'ArrowUp', current: number, total: number): number {
  if (total <= 0) return -1;
  if (key === 'ArrowDown') return (current + 1) % total;
  return current <= 0 ? total - 1 : current - 1;
}
const ENTITY_LABELS: Record<string, string> = {
  cases: '用例',
  scenarios: '场景',
  changes: '变更',
  environments: '环境',
  systems: '系统',
  domains: '域',
  modules: '能力',
};
export function entityLabel(entity: string): string {
  return ENTITY_LABELS[entity] || entity;
}
export function canGoBack(historyIdx: unknown): boolean {
  return typeof historyIdx === 'number' && historyIdx > 0;
}
export function referencedVariables(value: unknown): string[] {
  const names = new Set<string>();
  const walk = (item: unknown) => {
    if (typeof item === 'string') {
      const pattern = /\{\{\s*([^{}]+?)\s*\}\}/g;
      let match: RegExpExecArray | null;
      while ((match = pattern.exec(item))) names.add(match[1].trim());
    } else if (Array.isArray(item)) item.forEach(walk);
    else if (item && typeof item === 'object') Object.values(item).forEach(walk);
  };
  walk(value);
  names.delete('baseUrl');
  return [...names].sort();
}
export function isDynamicVariable(name: string): boolean {
  return name.startsWith('$');
}
export interface VariableSuggestion {
  name: string;
  hint: string;
  kind: 'dynamic' | 'extract' | 'env';
}
export const DYNAMIC_SUGGESTIONS: VariableSuggestion[] = [
  { name: '$timestamp', hint: '当前时间（Unix 秒）', kind: 'dynamic' },
  { name: '$isoTimestamp', hint: '当前 UTC 时间字符串', kind: 'dynamic' },
  { name: '$uuid', hint: '随机 UUID，适合唯一单号/幂等键', kind: 'dynamic' },
  { name: '$randomString(8)', hint: '随机字母数字，默认 8 位', kind: 'dynamic' },
  { name: '$sha256(signSrc)', hint: '对变量解析值做 SHA-256，适合回调签名', kind: 'dynamic' },
];
export function variableSuggestions(
  data: {
    cases: { title: string; extract?: { name: string }[] }[];
    scenarios: { name: string; steps?: { extract?: { name: string }[] }[] }[];
    environments: { name: string; systemId?: string | null; variables?: Record<string, string>; secretKeys?: string[] }[];
  },
  systemId: string,
  selfExtract: string[] = [],
): VariableSuggestion[] {
  const out = [...DYNAMIC_SUGGESTIONS];
  const seen = new Set(out.map((s) => s.name));
  const add = (name: string, hint: string, kind: VariableSuggestion['kind']) => {
    if (seen.has(name) || selfExtract.includes(name)) return;
    seen.add(name);
    out.push({ name, hint, kind });
  };
  for (const c of data.cases) for (const x of c.extract || []) add(x.name, `由用例「${c.title}」提取`, 'extract');
  for (const s of data.scenarios)
    for (const step of s.steps || []) for (const x of step.extract || []) add(x.name, `由场景「${s.name}」的步骤提取`, 'extract');
  for (const env of data.environments) {
    if (env.systemId && env.systemId !== systemId) continue;
    for (const name of Object.keys(env.variables || {})) add(name, `环境「${env.name}」变量`, 'env');
    for (const name of env.secretKeys || []) add(name, `环境「${env.name}」密钥（只引用名）`, 'env');
  }
  return out;
}
export function variableSources(
  name: string,
  cases: { title: string; extract?: { name: string }[] }[],
  scenarios: { name: string; steps?: { extract?: { name: string }[] }[] }[] = [],
): string[] {
  const fromCases = cases.filter((c) => (c.extract || []).some((e) => e.name === name)).map((c) => `用例「${c.title}」`);
  const fromScenarios = scenarios
    .filter((s) => (s.steps || []).some((step) => (step.extract || []).some((e) => e.name === name)))
    .map((s) => `场景「${s.name}」的步骤`);
  return [...fromCases, ...fromScenarios];
}
