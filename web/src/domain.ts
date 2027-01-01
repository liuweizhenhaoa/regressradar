import type { CrossPlatformContext } from './crossPlatform.ts';
import type { DatasetRow } from './types.ts';
import type { Assertion, AssertionSuggestionPayload, CalibrationBatch, CalibrationBatchItem, CaseAttention, CaseStability, CoverageGapSummary, EnvironmentProbe, FlakyProbeReport, MetricsTrendPoint, MetricsTrends, ProbeVerdict, Result, RunDiff, RunDiffAssertionChange, RunInput, ScenarioCoverageStat, ScenarioCoverageStepStat, StringMap, TestCase } from './types.ts';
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
const JSON_ASSERTION_OPS = ['eq', 'ne', 'exists', 'type', 'in', 'gte', 'lte', 'matches'];
const JSON_ASSERTION_TYPES = ['string', 'integer', 'number', 'boolean', 'array', 'object', 'null'];
function validRegexPattern(pattern: string): boolean {
  try {
    new RegExp(pattern);
    return true;
  } catch {
    return false;
  }
}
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
  const groups = (payload.groups || [])
    .filter((group) => group.key !== 'status' && group.key !== 'businessCode')
    .map((group) => `${group.label} ${group.items.length}`);
  const extra = groups.length ? ` · ${groups.join(' / ')}` : '';
  return `状态码 ${payload.responseStatus}${code} · ${payload.suggestions.length} 条断言${extra} · 来自「${payload.runName || payload.runId}」`;
}
// 单条建议的生成理由（来自后端 groups 分组），用于芯片悬停解释「为什么建议这条」。
export function suggestionReason(payload: AssertionSuggestionPayload, index: number): string {
  for (const group of payload.groups || []) {
    const hit = group.items.find((item) => item.index === index);
    if (hit) return hit.reason;
  }
  return '';
}
export function assertionBrief(assertion: Assertion): string {
  const path = assertion.path ? ` ${assertion.path}` : '';
  const op = assertion.op || 'eq';
  if (assertion.type === 'eventually') {
    const poll = assertion.poll || { maxSeconds: 10, intervalSeconds: 1 };
    const sub = (assertion.assertions || []).map((item) => assertionBrief(item)).join(' 且 ');
    return `轮询 ${poll.maxSeconds}s/${poll.intervalSeconds}s ${sub || '（未配置子断言）'}`;
  }
  if (assertion.type === 'schema') return '契约 schema 校验';
  if (assertion.type === 'sql') {
    const query = (assertion.sql || '').replace(/\s+/g, ' ').slice(0, 80);
    const column = assertion.path ? ` 列 ${assertion.path}` : ' 首行首列';
    return `数据库${column} ${query} ${op === 'ne' ? '≠' : '='} ${JSON.stringify(assertion.expected)}`;
  }
  if (assertion.type === 'json') {
    if (op === 'exists') return `json${path} ${assertion.expected ? '存在' : '缺失'}`;
    if (op === 'type') return `json${path} 类型 ${String(assertion.expected)}`;
    if (op === 'in') return `json${path} ∈ ${JSON.stringify(assertion.expected)}`;
    if (op === 'gte') return `json${path} ≥ ${JSON.stringify(assertion.expected)}`;
    if (op === 'lte') return `json${path} ≤ ${JSON.stringify(assertion.expected)}`;
    if (op === 'matches') return `json${path} 匹配 /${String(assertion.expected)}/`;
  }
  const symbol = op === 'ne' ? '≠' : '=';
  return `${assertion.type}${path} ${symbol} ${JSON.stringify(assertion.expected)}`;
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
// 单条用例的校准前后差异：按断言内容配对，拆出新增/移除/保留，并列出标签变化。
export interface CalibrationItemDiff {
  added: Assertion[];
  removed: Assertion[];
  kept: number;
  tagsRemoved: string[];
  tagsAdded: string[];
}
function assertionSignature(assertion: Assertion): string {
  return JSON.stringify([assertion.type, assertion.path || '', assertion.op || 'eq', assertion.expected]);
}
/** 校准差异签名：轮询 / 契约断言把子断言与 schema 纳入签名，避免结构性修改被误判为无变化。 */
function assertionFullSignature(assertion: Assertion): string {
  if (assertion.type === 'eventually' || assertion.type === 'schema') {
    return JSON.stringify([assertion.type, assertion.poll || null, assertion.assertions || null, assertion.schema || null]);
  }
  return assertionSignature(assertion);
}
export function calibrationItemDiff(item: CalibrationBatchItem): CalibrationItemDiff {
  const before = item.before.assertions || [];
  const after = item.after.assertions || [];
  const remaining = new Map<string, number>();
  for (const assertion of before) {
    const key = assertionFullSignature(assertion);
    remaining.set(key, (remaining.get(key) || 0) + 1);
  }
  const added: Assertion[] = [];
  let kept = 0;
  for (const assertion of after) {
    const key = assertionFullSignature(assertion);
    const count = remaining.get(key) || 0;
    if (count > 0) {
      remaining.set(key, count - 1);
      kept += 1;
    } else added.push(assertion);
  }
  const removed: Assertion[] = [];
  for (const assertion of before) {
    const key = assertionSignature(assertion);
    const count = remaining.get(key) || 0;
    if (count > 0) {
      remaining.set(key, count - 1);
      removed.push(assertion);
    }
  }
  const beforeTags = item.before.tags || [];
  const afterTags = item.after.tags || [];
  return {
    added,
    removed,
    kept,
    tagsRemoved: beforeTags.filter((tag) => !afterTags.includes(tag)),
    tagsAdded: afterTags.filter((tag) => !beforeTags.includes(tag)),
  };
}
export function calibrationStatusLabel(batch: CalibrationBatch): string {
  return batch.status === 'active' ? '已生效' : '已撤销';
}
export function calibrationRecordMeta(batch: CalibrationBatch): string {
  const undone = batch.status === 'undone' && batch.undoneAt ? ` · 撤销于 ${formatDate(batch.undoneAt)}` : '';
  return `${batch.items.length} 条用例 · ${batch.operator} · ${formatDate(batch.createdAt)}${undone}`;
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
  if (value.requirementKey !== undefined && String(value.requirementKey).length > 200)
    errors.push('需求 / 单据号不能超过 200 字符。');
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
        // 轮询断言不带 expected：期望写在子断言里；契约断言不带 expected：约束写在 schema 里。
        if (a.type === 'eventually') {
          const poll = isRecord(a.poll) ? a.poll : null;
          const maxSeconds = poll ? Number(poll.maxSeconds) : NaN;
          const intervalSeconds = poll ? Number(poll.intervalSeconds) : NaN;
          if (
            !Number.isFinite(maxSeconds) ||
            maxSeconds < 1 ||
            maxSeconds > 300 ||
            !Number.isFinite(intervalSeconds) ||
            intervalSeconds < 1 ||
            intervalSeconds > 60
          ) {
            errors.push('轮询断言需要 poll（最长等待 1–300 秒、间隔 1–60 秒）。');
          } else if (!Array.isArray(a.assertions) || a.assertions.length === 0 || a.assertions.length > 20) {
            errors.push('轮询断言必须包含 1–20 条子断言，且子断言不能再嵌套轮询断言。');
          }
          continue;
        }
        if (a.type === 'schema') {
          if (!isRecord(a.schema)) errors.push('契约断言需要内嵌 schema（JSON Schema 对象）。');
          continue;
        }
        if (a.type === 'sql') {
          const sql = String(a.sql || '').trim();
          if (!/^(SELECT|WITH)\b/i.test(sql) || /[;]|--|\/\*|\*\//.test(sql))
            errors.push('数据库断言只允许单条只读 SELECT 语句（不带分号或注释）。');
          if (!a.connection || !/^(db\.)?[A-Za-z0-9_-]{1,60}$/.test(String(a.connection)))
            errors.push('数据库断言需要连接名（如 demo，对应环境密钥 db.demo）。');
          if (!('expected' in a)) errors.push('数据库断言需要 expected 期望值。');
          continue;
        }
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
        else if (a.op !== undefined && !JSON_ASSERTION_OPS.includes(String(a.op)))
          errors.push('断言 op 仅支持 eq / ne / exists / type / in / gte / lte / matches。');
        else if (a.op && a.op !== 'eq' && a.type !== 'json' && a.type !== 'sql')
          errors.push('只有 JSON 断言支持 ne（不等于）比较及 exists/type/in/gte/lte/matches 操作符。');
        else if ((a.type === 'json' || a.type === 'sql') && a.op === 'exists' && typeof a.expected !== 'boolean')
          errors.push('exists 断言的 expected 必须是 true 或 false。');
        else if ((a.type === 'json' || a.type === 'sql') && a.op === 'type' && !JSON_ASSERTION_TYPES.includes(String(a.expected)))
          errors.push('type 断言的 expected 必须是 string / integer / number / boolean / array / object / null 之一。');
        else if ((a.type === 'json' || a.type === 'sql') && a.op === 'in' && (!Array.isArray(a.expected) || a.expected.length === 0 || a.expected.length > 50))
          errors.push('in 断言的 expected 必须是 1-50 个取值的数组（枚举集合）。');
        else if ((a.type === 'json' || a.type === 'sql') && (a.op === 'gte' || a.op === 'lte') && (typeof a.expected !== 'number' || !Number.isFinite(a.expected)))
          errors.push(`${a.op} 断言的 expected 必须是数字（边界值）。`);
        else if ((a.type === 'json' || a.type === 'sql') && a.op === 'matches' &&
          (typeof a.expected !== 'string' || !a.expected || a.expected.length > 500 || !validRegexPattern(a.expected)))
          errors.push('matches 断言的 expected 必须是有效的正则表达式字符串（1-500 字符）。');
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
  scenarioId?: string;
  name: string;
  status: string;
  hint: string;
  /** 人话失败摘要：把断言失败翻译成「哪个字段、期望什么、实际什么、属于哪类问题」。 */
  plain?: string;
  /** 一键复现命令（radarctl）：按原用例/场景与环境重跑同一条失败项。 */
  repro?: string;
  contractHint?: string;
}
export interface ReproRunContext {
  id: string;
  environmentId?: string | null;
}
// 复现命令：直接复制到终端即可重跑同一用例（场景步骤按所属场景复跑），带独立复现批次号。
export function reproRunCommand(run: ReproRunContext, target: { caseId?: string; scenarioId?: string }): string {
  const args = ['bin/radarctl run'];
  if (target.scenarioId) args.push(`--scenario ${target.scenarioId}`);
  else if (target.caseId) args.push(`--case ${target.caseId}`);
  else return '';
  if (run.environmentId) args.push(`--env ${run.environmentId}`);
  args.push(`--batch REPRO-${run.id.slice(0, 8)}`);
  return args.join(' ');
}
export interface FailureTriage {
  drift: FailureTriageItem[];
  business: FailureTriageItem[];
  execution: FailureTriageItem[];
  total: number;
}
export function triageFailures(results: Result[], run?: ReproRunContext): FailureTriage {
  const triage: FailureTriage = { drift: [], business: [], execution: [], total: 0 };
  const push = (result: Result, resultId: string, stepId?: string, scenarioId?: string) => {
    if (result.status !== 'failed' && result.status !== 'error' && result.status !== 'blocked') return;
    const plain = plainFailureSummary(result);
    const repro = run ? reproRunCommand(run, { ...(scenarioId ? { scenarioId } : {}), ...(result.caseId ? { caseId: result.caseId } : {}) }) : '';
    const item: FailureTriageItem = {
      resultId,
      ...(stepId ? { stepId } : {}),
      ...(result.caseId ? { caseId: result.caseId } : {}),
      ...(scenarioId ? { scenarioId } : {}),
      name: result.name,
      status: result.status,
      hint: resultHint(result),
      ...(plain ? { plain } : {}),
      ...(repro ? { repro } : {}),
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
      for (const step of steps) push(step, result.id, step.id, result.scenarioId || result.id);
      // 兜底：父行异常但叶子全部正常（如执行器在汇总阶段报错），仍要能被看到。
      if (!steps.some((s) => s.status === 'failed' || s.status === 'error' || s.status === 'blocked')) push(result, result.id);
    } else {
      push(result, result.id, undefined, result.scenarioId);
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
  const retry = item.retryPasses
    ? `另有 ${item.retryPasses} 次执行内重试后才通过（结果带 flaky 标记），与跨执行切换同口径计入不稳定判定。`
    : '';
  const drift = item.contractFlips
    ? `另有 ${item.contractFlips} 次通过/失败切换由环境契约切换解释（结果带契约漂移诊断），已降权不计入切换次数与 flaky 判定。`
    : '';
  if (item.flaky) return `${base}。${retry}${drift}结果反复横跳，疑似不稳定（flaky）用例：失败先复跑确认，再判定是否业务回归。`;
  return `${base}。${retry}${drift}`;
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
// PR 门禁结论：pass/fail/timeout/pending/planned 五态；徽标复用运行状态色系。
const gateDecisionLabels: Record<string, string> = {
  pass: '放行',
  fail: '拦截',
  timeout: '等待超时',
  pending: '未等待结果',
  planned: '演练计划',
};
const gateDecisionBadges: Record<string, string> = {
  pass: 'passed',
  fail: 'failed',
  timeout: 'blocked',
  pending: 'queued',
  planned: 'skipped',
};
export function gateDecisionLabel(decision: string): string {
  return gateDecisionLabels[decision] || decision;
}
export function gateDecisionBadge(decision: string): string {
  return gateDecisionBadges[decision] || '';
}
const gateReasonLabels: Record<string, string> = {
  passed: '受影响用例全部通过',
  failed: '存在失败用例',
  error: '执行异常',
  cancelled: '执行被取消',
  'still-running': '等待结束时仍在执行',
  'not-waited': '创建后未等待结果',
  'dry-run': '演练模式未执行',
  'no-affected-cases': '无可自动执行的受影响用例',
  'no-changes': '范围内没有文件改动',
  'quarantined-only': '受影响用例均已隔离',
  'no-executable-cases': '范围内无可自动执行用例',
};
export function gateReasonLabel(reason: string): string {
  return gateReasonLabels[reason] || reason;
}
// G6-4：门禁类型口径。旧记录没有 scope 字段，一律按 PR 变更门禁展示。
export function gateScope(record: { scope?: 'change' | 'release' }): 'change' | 'release' {
  return record.scope === 'release' ? 'release' : 'change';
}
export function gateScopeLabel(record: { scope?: 'change' | 'release' }): string {
  return gateScope(record) === 'release' ? '发布全量' : 'PR 变更';
}
// 门禁记录里的执行结果摘要：优先执行终态统计；无统计时退回运行状态文案。
export function gateRunSummary(record: { runStatus?: string | null; stats?: { total?: number; passed?: number; failed?: number; blocked?: number } }): string {
  if (!record.runStatus) return '—';
  const stats = record.stats;
  if (!stats || !stats.total) return statusText(record.runStatus);
  return `${statusText(record.runStatus)} · 通过 ${stats.passed ?? 0} / 失败 ${stats.failed ?? 0} / 共 ${stats.total}`;
}
function statusText(status: string): string {
  const labels: Record<string, string> = {
    queued: '排队中', running: '执行中', passed: '通过', failed: '失败',
    error: '错误', cancelled: '已取消',
  };
  return labels[status] || status;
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
const ASSERTION_LABELS: Record<string, string> = { status: '状态码', json: 'JSON 字段', 'json≠': 'JSON 字段≠',
  json存在: 'JSON 字段存在', json类型: 'JSON 字段类型', 'json∈': 'JSON 字段枚举', 'json≥': 'JSON 字段下界',
  'json≤': 'JSON 字段上界', json匹配: 'JSON 字段格式', contains: '内容包含', duration: '耗时' };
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
  const schema =
    payload.samples !== undefined && payload.samples > 0
      ? `（响应 schema：${payload.schemaSource === 'openapi+observed' ? 'OpenAPI 声明 + ' : ''}最近 ${payload.samples} 次响应）`
      : '';
  const groups = (payload.groups || [])
    .map((group) => `${group.label} ${group.items.length}`)
    .join('、');
  const groupText = groups ? `；分组：${groups}` : '';
  return `已按最近执行「${payload.runName || payload.runId}」（${payload.executedAt}）的实际响应填入 ${payload.suggestions.length} 条断言建议${schema}：状态码 ${payload.responseStatus}${code}${groupText}，均带来源标记 run:${payload.runId}。建议代表当前行为而非确认契约，请人工核对后保存，并按需移除「断言待校验」标签。`;
}
// 断言实际值的可读展示：字符串不带引号，其余 JSON 化。
export function formatAssertionValue(value: unknown): string {
  if (typeof value === 'string') return value;
  if (value === null || typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}
const JSON_KIND_NAMES: Record<string, string> = {
  string: '字符串', integer: '整数', number: '数字', boolean: '布尔值', array: '数组', object: '对象', null: 'null',
};
function jsonKindName(value: unknown): string {
  if (value === null) return 'null';
  if (Array.isArray(value)) return '数组';
  if (typeof value === 'number') return Number.isInteger(value) ? '整数' : '数字';
  if (typeof value === 'boolean') return '布尔值';
  if (typeof value === 'string') return '字符串';
  return typeof value === 'object' ? '对象' : typeof value;
}
// 单条断言失败的人话翻译：按执行器断言名（status / json / json≠ / json存在 / json类型 / json∈ /
// json≥ / json≤ / json匹配 / contains / duration）归一成「哪类问题 + 哪个字段 + 期望与实际」。
export function plainAssertionFailure(assertion: {
  name: string;
  passed?: boolean;
  expected?: unknown;
  actual?: unknown;
  message?: string;
  error?: string;
}): string {
  const name = assertion.name || '';
  const raw = assertion.message || assertion.error || '';
  const [head, ...tail] = name.split(': ');
  const path = tail.join(': ');
  const exp = formatAssertionValue(assertion.expected);
  const hasActual = assertion.actual !== undefined;
  const act = hasActual ? formatAssertionValue(assertion.actual) : '无';
  switch (head) {
    case 'status':
      return `HTTP 状态码不符：期望 ${exp}，实际 ${hasActual ? act : '无响应'}`;
    case 'json':
      if (path) return `字段 ${path} 的值不符：期望 ${exp}，实际 ${hasActual ? act : '字段不存在'}`;
      break;
    case 'json≠':
      return `字段 ${path} 不应等于 ${exp}，但响应返回了这个值`;
    case 'json存在':
      return assertion.expected === true
        ? `缺少字段 ${path}：响应里没有该字段或值为 null`
        : `字段 ${path} 不应出现，实际返回了 ${act}`;
    case 'json类型':
      return `字段 ${path} 类型不符：期望${JSON_KIND_NAMES[String(assertion.expected)] || exp}，实际${jsonKindName(assertion.actual)}（${act}）`;
    case 'json∈':
      return `字段 ${path} 取值不在预期集合：期望属于 ${exp}，实际 ${act}`;
    case 'json≥':
      return `字段 ${path} 低于下界：期望 ≥ ${exp}，实际 ${act}`;
    case 'json≤':
      return `字段 ${path} 高于上界：期望 ≤ ${exp}，实际 ${act}`;
    case 'json匹配':
      return `字段 ${path} 格式不符：应匹配 /${exp}/，实际 ${act}`;
    case 'contains':
      return `响应内容缺少关键文本 ${exp}`;
    case 'duration':
      return `耗时超出范围：期望在 ${exp} 毫秒内，实际 ${formatMs(assertion.actual as number)}`;
    default:
      break;
  }
  if (name.startsWith('默认断言')) return `HTTP 状态码 ${act} 不在 2xx 成功范围`;
  return raw ? displayResultError(raw) : '断言未通过';
}
// 失败摘要（人话）：优先逐条翻译未通过断言；没有断言失败时退回执行错误文本。
export function plainFailureSummary(result: {
  status?: string;
  error?: string;
  assertions?: { name: string; passed: boolean; expected?: unknown; actual?: unknown; message?: string; error?: string }[];
}): string {
  const failed = (result.assertions || []).filter((assertion) => !assertion.passed);
  const reasons = failed.map((assertion) => plainAssertionFailure(assertion));
  if (reasons.length) {
    const head = reasons.slice(0, 2).join('；');
    return reasons.length > 2 ? `${head}；等 ${reasons.length} 项断言未通过` : head;
  }
  return result.error ? displayResultError(result.error) : '';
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
  suites: '套件',
  flakyProbes: '复跑探测',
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

// 校准进度文案：已校准 / 总数、百分比与待校准条数一眼可见。
export function calibrationProgressText(calibration: MetricsTrends['calibration']): string {
  if (!calibration.total) return '用例库为空，暂无校准进度';
  const percent = calibration.progress === null ? 0 : Math.round(calibration.progress * 100);
  return `已校准 ${calibration.calibrated} / ${calibration.total} 条用例（${percent}%），待校准 ${calibration.skeleton} 条`;
}
// 趋势窗口汇总：把逐日点折算成窗口总计与整体通过率（无执行项时为 null）。
export function trendWindowStats(points: MetricsTrendPoint[]): {
  activeDays: number;
  total: number;
  passed: number;
  failed: number;
  passRate: number | null;
} {
  const total = points.reduce((sum, p) => sum + p.total, 0);
  const passed = points.reduce((sum, p) => sum + p.passed, 0);
  const failed = points.reduce((sum, p) => sum + p.failed + p.error + p.blocked, 0);
  return {
    activeDays: points.filter((p) => p.total > 0).length,
    total,
    passed,
    failed,
    passRate: total ? Math.round((passed / total) * 1000) / 1000 : null,
  };
}
// 过期待校准提醒文案：说清有多少条、最久多久、多少条没写责任人；无过期时返回空串。
export function overdueCalibrationNotice(attention: CaseAttention): string {
  if (!attention.overdueCount) return '';
  const unowned = attention.overdue.filter((item) => !item.owner).length;
  return `有 ${attention.overdueCount} 条骨架用例超过 ${attention.staleDays} 天未校准（最久 ${attention.maxOverdueDays} 天${
    unowned ? `，其中 ${unowned} 条未指定责任人` : ''
  }）。建议尽快执行并校准断言，校准后才计入验收通过率。`;
}
// 不稳定用例榜：先按 flaky，再按翻转次数与通过率排序；执行不足 2 次的用例不参与排名。
export function flakyLeaderboard(
  items: Record<string, CaseStability>,
  limit = 8,
): { caseId: string; stat: CaseStability }[] {
  return Object.entries(items)
    .filter(([, stat]) => stat.executions >= 2 || (stat.retryPasses ?? 0) > 0)
    .sort(
      (a, b) =>
        Number(b[1].flaky) - Number(a[1].flaky) ||
        b[1].flips + (b[1].retryPasses ?? 0) - (a[1].flips + (a[1].retryPasses ?? 0)) ||
        a[1].passRate - b[1].passRate,
    )
    .slice(0, limit)
    .map(([caseId, stat]) => ({ caseId, stat }));
}

// 场景覆盖（G5-1 / G5-5）：步骤通过摘要与看板行排序。
export function scenarioStepSummary(steps: ScenarioCoverageStepStat[]): string {
  if (!steps.length) return '无步骤';
  const executed = steps.filter((s) => s.executed > 0).length;
  const passed = steps.filter((s) => s.lastStatus === 'passed').length;
  const parts = [`执行 ${executed}/${steps.length}`, `最近通过 ${passed}`];
  const unexecuted = steps.length - executed;
  if (unexecuted) parts.push(`未执行 ${unexecuted}`);
  return parts.join(' · ');
}
// 缺口优先：从未执行 → 最近失败/阻塞 → 有未执行步骤 → 其余；同级按最近执行时间倒序（新在前）。
export function scenarioCoverageRows(stats: Record<string, ScenarioCoverageStat>): { id: string; stat: ScenarioCoverageStat }[] {
  const rank = (stat: ScenarioCoverageStat) => {
    if (stat.neverExecuted) return 0;
    if (stat.lastStatus === 'failed' || stat.lastStatus === 'blocked') return 1;
    if (stat.steps.some((s) => s.executed === 0)) return 2;
    return 3;
  };
  return Object.entries(stats)
    .map(([id, stat]) => ({ id, stat }))
    .sort((a, b) => rank(a.stat) - rank(b.stat) || String(b.stat.lastRunAt || '').localeCompare(String(a.stat.lastRunAt || '')));
}

// 主动复跑探测（G4-1）：结论口径与后端 backend/flaky_probe.py 一致。
export const PROBE_VERDICT_LABELS: Record<ProbeVerdict, string> = {
  flaky: '不稳定 · 建议隔离',
  failing: '稳定失败 · 按回归处理',
  stable: '未见不稳定',
  blocked: '存在阻塞 · 先修环境',
  pending: '执行中',
  inconclusive: '无可用样本',
};
export function probeVerdictLabel(verdict: string): string {
  return PROBE_VERDICT_LABELS[verdict as ProbeVerdict] || verdict || '未知';
}
export function probeVerdictBadge(verdict: string): string | undefined {
  if (verdict === 'flaky' || verdict === 'failing') return 'failed';
  if (verdict === 'stable') return 'passed';
  if (verdict === 'blocked' || verdict === 'inconclusive') return 'blocked';
  if (verdict === 'pending') return 'running';
  return undefined;
}
export function probeSampleSummary(report: FlakyProbeReport): string {
  const parts = [
    `样本 ${report.samples}`,
    `通过 ${report.passed} / 失败 ${report.failed}`,
  ];
  if (report.blocked) parts.push(`阻塞 ${report.blocked}`);
  if (report.skipped) parts.push(`跳过 ${report.skipped}`);
  parts.push(`${report.roundsFinished}/${report.roundsPlanned} 轮完成`);
  if (report.passRate !== null) parts.push(`通过率 ${Math.round(report.passRate * 100)}%`);
  return parts.join(' · ');
}

// 接口覆盖率缺口文案与汇总（与后端 backend/gaps.py 的缺口分级一致）。
export const GAP_LABELS: Record<string, string> = {
  'no-case': '至今无用例',
  'not-executable': '仅手工/不可执行用例',
  'skeleton-only': '仅骨架待校准',
  'not-executed': '从未执行',
  'failing': '最近未通过',
  ok: '已覆盖',
};
export function coverageGapLabel(gap: string): string {
  return GAP_LABELS[gap] || gap || '未知';
}
export function coverageGapBadgeValue(gap: string): string {
  if (gap === 'no-case' || gap === 'failing') return 'failed';
  if (gap === 'skeleton-only' || gap === 'not-executable') return 'blocked';
  return 'queued';
}
export function coverageGapSummary(summary: CoverageGapSummary): string {
  if (!summary.total) return '当前范围还没有可对照的接口：导入 OpenAPI 文档或创建带请求的用例后即可看到缺口。';
  const parts = [`接口 ${summary.total} 个`, `已覆盖 ${summary.covered}`];
  if (summary.noCase) parts.push(`至今无用例 ${summary.noCase}`);
  if (summary.notExecutable) parts.push(`仅手工/不可执行用例 ${summary.notExecutable}`);
  if (summary.skeletonOnly) parts.push(`仅骨架待校准 ${summary.skeletonOnly}`);
  if (summary.notExecuted) parts.push(`从未执行 ${summary.notExecuted}`);
  if (summary.failing) parts.push(`最近未通过 ${summary.failing}`);
  return parts.join(' · ');
}
export function capabilityGapLabel(gap: string): string {
  if (gap === 'no-case') return '至今无用例';
  if (gap === 'no-executable') return '仅手工/待校准用例';
  if (gap === 'skeleton-only') return '仅骨架待校准';
  return gap || '未知';
}
export function capabilityGapSummary(summary: CoverageGapSummary): string {
  const flagged = summary.capabilityNoCase + summary.capabilityNoExecutable + summary.capabilitySkeletonOnly;
  if (!summary.capabilityTotal) return '还没有能力。';
  if (!flagged) return `${summary.capabilityTotal} 个能力都有已校准可执行用例。`;
  const parts = [];
  if (summary.capabilityNoCase) parts.push(`无用例 ${summary.capabilityNoCase}`);
  if (summary.capabilityNoExecutable) parts.push(`仅手工用例 ${summary.capabilityNoExecutable}`);
  if (summary.capabilitySkeletonOnly) parts.push(`仅骨架待校准 ${summary.capabilitySkeletonOnly}`);
  return `${summary.capabilityTotal} 个能力中 ${flagged} 个有缺口：${parts.join(' · ')}。`;
}

// 测试套件：用途标签与定时巡检摘要（纯前端推导，分钟级向上取整）。
export const SUITE_PURPOSE_LABELS: Record<string, string> = {
  smoke: '冒烟集',
  regression: '回归集',
  patrol: '定时巡检',
};
export function suitePurposeLabel(purpose: string): string {
  return SUITE_PURPOSE_LABELS[purpose] || purpose || '套件';
}
export function suitePurposeHint(purpose: string): string {
  if (purpose === 'smoke') return '合并前必跑的少量核心用例，要求分钟级反馈。';
  if (purpose === 'regression') return '发版前的完整回归集合，允许更长执行时间。';
  if (purpose === 'patrol') return '按固定间隔自动触发的巡检集合；关闭定时时等同手动套件。';
  return '';
}
export interface SuitePatrolLike {
  schedule?: { enabled?: boolean; intervalMinutes?: number } | null;
  patrol?: { lastTriggeredAt?: string | null; lastRunId?: string | null; lastError?: string | null } | null;
}
export function patrolSummary(suite: SuitePatrolLike, now: number = Date.now()): string {
  const schedule = suite.schedule || {};
  if (!schedule.enabled) return '未开启定时';
  const interval = Math.max(5, Math.min(1440, Number(schedule.intervalMinutes) || 60));
  const patrol = suite.patrol || {};
  if (patrol.lastError) return `上次巡检触发失败：${patrol.lastError}`;
  if (!patrol.lastTriggeredAt) return `待首次巡检 · 每 ${interval} 分钟`;
  const last = Date.parse(patrol.lastTriggeredAt);
  if (Number.isNaN(last)) return `每 ${interval} 分钟`;
  const remaining = last + interval * 60000 - now;
  if (remaining <= 0) return '巡检已到期，等待触发';
  const minutes = Math.ceil(remaining / 60000);
  if (minutes >= 60) {
    const hours = Math.floor(minutes / 60);
    const rest = minutes % 60;
    return rest ? `约 ${hours} 小时 ${rest} 分钟后巡检` : `约 ${hours} 小时后巡检`;
  }
  return `约 ${minutes} 分钟后巡检`;
}
export function suiteRunSummary(runs: Array<{ id: string; name: string; status: string; suiteId?: string; finishedAt?: string; createdAt?: string }>, suiteId: string) {
  let latest: (typeof runs)[number] | undefined;
  for (const run of runs) {
    if (run.suiteId !== suiteId) continue;
    if (!latest || (run.createdAt || '') > (latest.createdAt || '')) latest = run;
  }
  return latest;
}

// 动态筛选集（G3-1）：与后端 backend/suites.py 同一口径的纯前端镜像，
// 用于编辑器实时预览命中数与列表摘要；执行仍由服务端在快照时解析。
export interface SuiteSelectionLike {
  enabled?: boolean;
  tags?: string[];
  owner?: string;
  priorities?: string[];
  moduleIds?: string[];
}
export interface SelectionCaseLike {
  id: string;
  systemId?: string;
  moduleId?: string;
  tags?: string[];
  owner?: string;
  priority?: string;
}
export function selectionActive(selection?: SuiteSelectionLike | null): boolean {
  if (!selection?.enabled) return false;
  return Boolean(selection.tags?.length || (selection.owner || '').trim() || selection.priorities?.length || selection.moduleIds?.length);
}
export function matchSelection(item: SelectionCaseLike, selection: SuiteSelectionLike, systemId?: string | null): boolean {
  if (systemId && item.systemId !== systemId) return false;
  const tags = selection.tags || [];
  if (tags.length && !tags.some((tag) => (item.tags || []).includes(tag))) return false;
  const owner = (selection.owner || '').trim();
  if (owner && (item.owner || '').trim() !== owner) return false;
  const priorities = selection.priorities || [];
  if (priorities.length && !priorities.includes(item.priority || '')) return false;
  const moduleIds = selection.moduleIds || [];
  if (moduleIds.length && !moduleIds.includes(item.moduleId || '')) return false;
  return true;
}
export function resolveSelection(cases: SelectionCaseLike[], selection?: SuiteSelectionLike | null, systemId?: string | null): SelectionCaseLike[] {
  if (!selectionActive(selection)) return [];
  return cases.filter((item) => matchSelection(item, selection as SuiteSelectionLike, systemId));
}
/** 规则的一句话中文描述（各维度交集；标签 OR）。未开启或空条件返回空串。 */
export function selectionRuleText(selection?: SuiteSelectionLike | null): string {
  if (!selectionActive(selection)) return '';
  const parts: string[] = [];
  if (selection?.tags?.length) parts.push(`标签含 ${selection.tags.join(' / ')}`);
  const owner = (selection?.owner || '').trim();
  if (owner) parts.push(`责任人 ${owner}`);
  if (selection?.priorities?.length) parts.push(`优先级 ${selection.priorities.join('/')}`);
  if (selection?.moduleIds?.length) parts.push(`能力模块 ${selection.moduleIds.length} 个`);
  return parts.join(' · ');
}

// 数据驱动入参表：每行一组，格式「标签 | 变量=值; 变量2=值2」，标签与分号列均可省略。
export const DATASET_COLUMN_PATTERN = /^[A-Za-z_][A-Za-z0-9_]*$/;
export function formatDatasetRows(rows: DatasetRow[] | undefined): string {
  return (rows || [])
    .map((row) => {
      const pairs = Object.entries(row.values || {})
        .map(([key, value]) => `${key}=${value}`)
        .join('; ');
      const label = (row.label || '').trim();
      return label ? `${label} | ${pairs}` : pairs;
    })
    .join('\n');
}
export function parseDatasetRows(text: string): { rows: DatasetRow[]; error: string } {
  const rows: DatasetRow[] = [];
  const seen = new Map<string, number>();
  const lines = (text || '').split(/\r?\n/);
  for (let index = 0; index < lines.length; index += 1) {
    const line = lines[index].trim();
    if (!line || line.startsWith('#')) continue;
    const number = index + 1;
    const segments = line.split('|');
    if (segments.length > 2) {
      return { rows: [], error: `第 ${number} 行只能有一个「标签 | 入参」分隔符 |。` };
    }
    const hasLabel = segments.length === 2;
    const label = hasLabel ? segments[0].trim() : '';
    const pairText = (hasLabel ? segments[1] : segments[0]).trim();
    if (!pairText) {
      return { rows: [], error: `第 ${number} 行缺少入参，请写成 变量名=值（多列用分号分隔）。` };
    }
    const values: Record<string, string> = {};
    for (const part of pairText.split(';')) {
      const pair = part.trim();
      if (!pair) continue;
      const eq = pair.indexOf('=');
      if (eq <= 0) {
        return { rows: [], error: `第 ${number} 行「${pair}」缺少等号，请写成 变量名=值。` };
      }
      const key = pair.slice(0, eq).trim();
      const value = pair.slice(eq + 1).trim();
      if (!DATASET_COLUMN_PATTERN.test(key)) {
        return { rows: [], error: `第 ${number} 行列名「${key}」只能使用字母、数字和下划线，且以字母或下划线开头。` };
      }
      if (key in values) {
        return { rows: [], error: `第 ${number} 行列名「${key}」重复。` };
      }
      values[key] = value;
    }
    if (!Object.keys(values).length) {
      return { rows: [], error: `第 ${number} 行至少需要一列入参。` };
    }
    const signature = JSON.stringify(Object.entries(values).sort(([a], [b]) => a.localeCompare(b)));
    if (seen.has(signature)) {
      return { rows: [], error: `第 ${number} 行与第 ${seen.get(signature)} 行取值完全相同，请删除重复组。` };
    }
    seen.set(signature, number);
    rows.push({ label, values });
  }
  return { rows, error: '' };
}
