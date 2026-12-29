export type Priority = 'P0' | 'P1' | 'P2';
export type StringMap = Record<string, string>;
export interface System {
  id: string;
  name: string;
  code: string;
  owner: string;
  description: string;
  dependencies: string[];
  archived?: boolean;
}
export interface Domain {
  id: string;
  name: string;
  systemId: string;
  description: string;
}
export interface Module {
  id: string;
  name: string;
  systemId: string;
  domainId?: string;
  paths: string[];
  dependencies: string[];
}
export interface ChangeLogEntry {
  at: string;
  actor: string;
  action: string;
  fields: string[];
}
export interface Environment {
  id: string;
  name: string;
  systemId?: string | null;
  baseUrl: string;
  variables: StringMap;
  secretKeys: string[];
  changeLog?: ChangeLogEntry[];
  probe?: EnvironmentProbe;
}
// 环境连通性探测摘要：任何 HTTP 响应都算可达；message 仅即时返回，持久化只留前四项。
export interface EnvironmentProbe {
  ok: boolean;
  status: number | null;
  latencyMs: number | null;
  at: string;
  message?: string;
}
export interface Assertion {
  type: 'status' | 'json' | 'contains' | 'duration';
  path?: string;
  expected: unknown;
  op?: 'eq' | 'ne';
  // 来源标记（如 run:<runId>）：按最近执行响应生成的建议断言保留出处，供人工确认契约时追溯。
  source?: string;
}
export interface AssertionSuggestionPayload {
  caseId: string;
  runId: string;
  runName: string;
  executedAt: string;
  responseStatus: number;
  businessCode: unknown;
  suggestions: Assertion[];
  note: string;
}
// 批量校准记录：before/after 快照落库持久化，刷新后仍可一键撤销最近一次。
export interface CalibrationBatchSnapshot {
  assertions: Assertion[];
  tags: string[];
}
export interface CalibrationBatchItem {
  caseId: string;
  title: string;
  runId?: string;
  before: CalibrationBatchSnapshot;
  after: CalibrationBatchSnapshot;
}
export interface CalibrationBatch {
  id: string;
  createdAt: string;
  operator: string;
  status: 'active' | 'undone';
  items: CalibrationBatchItem[];
  undoneAt?: string;
  undoSummary?: { restored: number; skipped: { caseId: string; title: string; reason: string }[] };
}
export interface CalibrationUndoResult {
  id: string;
  restored: number;
  skipped: { caseId: string; title: string; reason: string }[];
  undoneAt: string;
}
export interface Extract {
  name: string;
  path: string;
}
export interface BrowserStep {
  action: 'goto' | 'click' | 'fill' | 'expect_text' | 'expect_url';
  selector?: string;
  value?: string;
  sensitive?: boolean;
}
export interface TestCase {
  id: string;
  title: string;
  systemId: string;
  moduleId?: string;
  type: 'API' | 'UI' | 'UNIT' | 'E2E' | 'MANUAL';
  priority: Priority;
  tags: string[];
  steps: string;
  expected: string;
  automation: 'http' | 'postman' | 'browser' | 'manual';
  request: { method: string; url: string; headers: StringMap; body: string; timeout: number };
  assertions: Assertion[];
  extract: Extract[];
  browserSteps: BrowserStep[];
  collectionId?: string;
  itemId?: string;
}
export interface ScenarioStep {
  caseId: string;
  variables: StringMap;
  extract: Extract[];
}
export interface Scenario {
  id: string;
  name: string;
  description: string;
  systemId?: string;
  priority: Priority;
  steps: ScenarioStep[];
}
export interface ChangeValidation {
  status: 'unanalysed' | 'stale' | 'unrun' | 'running' | 'failed' | 'passed';
  lastRunId?: string;
}
export interface Change {
  id: string;
  title: string;
  description: string;
  diff: string;
  modules: string[];
  prUrl?: string;
  repoPath?: string;
  baseRef?: string;
  headRef?: string;
  validation?: ChangeValidation;
}
export interface Analysis {
  provider: 'rules' | 'llm';
  recommendations: { caseId: string; score: number; reason: string }[];
  scenarioIds: string[];
  impactedModuleIds: string[];
  risks: string[];
  summary: string;
  analyzedAt?: string;
  sourceFingerprint?: string | null;
  stale?: boolean;
  fileMatches?: { path: string; moduleIds: string[] }[];
}
export type RunStatus = 'queued' | 'running' | 'passed' | 'failed' | 'cancelled' | 'error';
export interface ResultAssertion {
  name: string;
  passed: boolean;
  error?: string;
  expected?: unknown;
  actual?: unknown;
  message?: string;
}
export interface Result {
  id: string;
  caseId?: string;
  scenarioId?: string;
  name: string;
  status: RunStatus | 'blocked' | 'skipped';
  durationMs: number;
  assertions: ResultAssertion[];
  error?: string;
  skipReason?: string;
  contractHint?: string;
  logs: string[];
  request?: { method: string; url: string; headers: Record<string, string>; body: string };
  response?: { status: number; headers?: Record<string, string>; body: unknown };
  steps?: Result[];
}
export interface CapabilitySummaryItem {
  resultId?: string;
  stepId?: string | null;
  name: string;
  status: string;
  source: string | null;
  error: string;
  skeleton?: boolean;
}
export interface CapabilitySummaryGroup {
  moduleId: string | null;
  capability: string;
  system: string | null;
  status: 'failed' | 'blocked' | 'pending' | 'passed';
  total: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped?: number;
  items: CapabilitySummaryItem[];
}
export interface RunStats {
  total: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped?: number;
}
export interface RunDiffAssertionChange {
  kind: 'flipped' | 'added' | 'removed';
  name?: string | null;
  expected?: unknown;
  basePassed: boolean | null;
  targetPassed: boolean | null;
  message?: string | null;
}
export interface RunDiffEntry {
  caseId: string;
  name: string;
  baseStatus: string | null;
  targetStatus: string | null;
  error?: string | null;
  contractHint?: string | null;
  assertionChanges?: RunDiffAssertionChange[];
}
export interface RunDiffMeta {
  id: string;
  name: string;
  status: string;
  finishedAt?: string | null;
}
export interface RunDiff {
  target: RunDiffMeta;
  base: RunDiffMeta | null;
  newlyFailed: RunDiffEntry[];
  newlyPassed: RunDiffEntry[];
  stillFailed: RunDiffEntry[];
  added: RunDiffEntry[];
  removed: RunDiffEntry[];
  comparedCases: number;
  note?: string | null;
}
// 用例稳定性：最近 N 次已完成执行的通过率与通过/失败翻转；flips>=2 记为 flaky。
export interface CaseStability {
  executions: number;
  passed: number;
  failed: number;
  passRate: number;
  flips: number;
  flaky: boolean;
  /** 契约漂移降权翻转次数：环境契约切换解释的通过/失败切换，不计入 flips/flaky；无降权时后端不下发。 */
  contractFlips?: number;
  recent: string[];
  lastStatus: string;
  lastRunId: string;
}
// 稳定性聚合口径回显：默认 limit 模式；days 时间窗模式带 windowDays（忽略 limit）。
export interface CaseStabilityMeta {
  runsConsidered: number;
  limit?: number;
  windowDays?: number;
}
export interface AcceptanceStats extends RunStats {
  excluded: number;
  skeletonTotal: number;
  skeletonCaseIds?: string[];
  passRate: number | null;
  rawTotal: number;
  rawPassRate: number | null;
}
export interface Run {
  id: string;
  name: string;
  status: RunStatus;
  batchNo?: string;
  caseIds: string[];
  scenarioIds: string[];
  environmentId: string;
  changeId?: string;
  createdAt: string;
  startedAt?: string;
  finishedAt?: string;
  results: Result[];
  logs: string[];
  stats: RunStats;
  acceptanceStats?: AcceptanceStats;
  capabilitySummary?: CapabilitySummaryGroup[];
  configurationChanges?: string[];
  // 重试继承的原快照环境地址最小投影（快照子树本身不对外）；重试预检据此对准原地址。
  retryEnvironment?: { baseUrl?: string };
}
export type RunSummary = Pick<
  Run,
  | 'id'
  | 'name'
  | 'status'
  | 'batchNo'
  | 'environmentId'
  | 'changeId'
  | 'createdAt'
  | 'startedAt'
  | 'finishedAt'
  | 'stats'
  | 'acceptanceStats'
>;
export interface RunPage {
  items: RunSummary[];
  total: number;
  limit: number;
  offset: number;
  activeTotal: number;
}
export interface RunInput {
  name: string;
  changeId?: string;
  batchNo?: string;
  environmentId: string;
  caseIds: string[];
  scenarioIds: string[];
  parallel: number;
  retries: number;
  failFast: boolean;
}
export interface Settings {
  ai: { enabled: boolean; baseUrl: string; model: string; hasKey: boolean };
}
export interface QuickRequestResult {
  executionStatus: 'passed' | 'failed' | 'blocked' | 'error' | 'cancelled';
  httpStatus: number | null;
  durationMs: number;
  request: { method?: string; url?: string };
  response: { status: number; headers: Record<string, string>; body: string } | null;
  assertions: ResultAssertion[];
  logs: string[];
  error?: string;
}
export interface Bootstrap {
  mode: 'local' | 'standalone';
  database: 'sqlite' | 'postgresql';
  version?: { version: string; release: string };
  enterprise: { identity: 'reserved'; authorization: 'reserved'; audit: 'reserved' };
  systems: System[];
  domains: Domain[];
  modules: Module[];
  environments: Environment[];
  cases: TestCase[];
  scenarios: Scenario[];
  changes: Change[];
  runs: RunSummary[];
  runCounts: { total: number; active: number };
  settings: Settings;
}
export interface EntityMap {
  systems: System;
  domains: Domain;
  modules: Module;
  environments: Environment;
  cases: TestCase;
  scenarios: Scenario;
  changes: Change;
}
export type EntityName = keyof EntityMap;
