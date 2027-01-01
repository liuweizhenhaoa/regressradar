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
export type AssertionOp = 'eq' | 'ne' | 'exists' | 'type' | 'in' | 'gte' | 'lte' | 'matches';
export interface Assertion {
  type: 'status' | 'json' | 'contains' | 'duration' | 'eventually' | 'schema' | 'sql';
  path?: string;
  /** 轮询断言与契约断言不带 expected：期望值分别写在子断言与 schema 里。 */
  expected?: unknown;
  // eq/ne：等于 / 不等于；exists/type/in/gte/lte/matches：存在、类型、枚举、边界（≥/≤）、正则。
  op?: AssertionOp;
  // 来源标记（如 run:<runId>）：按最近执行响应生成的建议断言保留出处，供人工确认契约时追溯。
  source?: string;
  // 轮询断言（eventually）：时间窗内按间隔重发请求，assertions 是子断言（不可再嵌 eventually）。
  poll?: { maxSeconds: number; intervalSeconds: number };
  // 轮询断言的子断言；契约断言的 schema 是轻量 JSON Schema 子集对象。
  assertions?: Assertion[];
  schema?: Record<string, unknown>;
  // 数据库断言（sql）：只读 SELECT 查询，连接取环境密钥 db.<connection>。
  sql?: string;
  connection?: string;
}
export interface AssertionSuggestionGroupItem {
  index: number;
  reason: string;
}
export interface AssertionSuggestionGroup {
  key: 'status' | 'businessCode' | 'required' | 'type' | 'enum' | 'boundary';
  label: string;
  items: AssertionSuggestionGroupItem[];
}
export interface AssertionSuggestionPayload {
  caseId: string;
  runId: string;
  runName: string;
  executedAt: string;
  responseStatus: number;
  businessCode: unknown;
  suggestions: Assertion[];
  // 分组与逐条理由（schema 感知建议新增，可选以兼容旧载荷）。
  groups?: AssertionSuggestionGroup[];
  schemaSource?: 'openapi+observed' | 'observed' | 'none';
  samples?: number;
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
/** 前置造数 / 后置清理步骤：请求 + 可选断言与变量提取。 */
export interface SetupStep {
  request: { method: string; url: string; headers?: StringMap; body?: string; timeout?: number };
  assertions?: Assertion[];
  extract?: Extract[];
}
export interface BrowserStep {
  action: 'goto' | 'click' | 'fill' | 'expect_text' | 'expect_url';
  selector?: string;
  value?: string;
  sensitive?: boolean;
}
export interface DatasetRow {
  label?: string;
  values: Record<string, string>;
}
export interface TestCase {
  id: string;
  title: string;
  systemId: string;
  moduleId?: string;
  type: 'API' | 'UI' | 'UNIT' | 'E2E' | 'MANUAL';
  priority: Priority;
  /** 用例责任人（工号 / 姓名，非鉴权身份）；旧记录可能缺省。 */
  owner?: string;
  /** 需求 / 单据号：覆盖看板按此字段产出需求覆盖矩阵。 */
  requirementKey?: string;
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
  /** 数据驱动：同一用例按数据集展开成多次执行，每组入参覆盖同名环境变量。 */
  datasets?: DatasetRow[];
  /** 前置造数 / 后置清理：用例级 API 步骤，setup 提取的变量注入主请求与 teardown。 */
  setup?: SetupStep[];
  teardown?: SetupStep[];
  /** flaky 隔离：隔离后不再进入 PR 门禁（套件与手动执行不受影响）。 */
  quarantined?: boolean;
  quarantinedAt?: string;
  quarantineNote?: string;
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
export interface TrafficDraftItem {
  id: string;
  title: string;
  method: string;
  url: string;
  assertions: number;
  recordings: number;
}
export interface TrafficDraftResult {
  created: number;
  recordings: number;
  totalRecordings: number;
  skipped: string[];
  items: TrafficDraftItem[];
  message: string;
}
export interface DemoProjectResult {
  message: string;
  systemId: string;
  systemName: string;
  domainId: string;
  moduleIds: string[];
  environmentId: string;
  environmentBaseUrl: string;
  caseIds: string[];
  scenarioId: string;
  suiteId: string;
  counts: { modules: number; cases: number; scenarios: number; suites: number; environments: number };
}
export interface SuiteSchedule {
  enabled: boolean;
  intervalMinutes: number;
}
export interface SuitePatrol {
  lastTriggeredAt?: string | null;
  lastRunId?: string | null;
  lastError?: string | null;
}
/** 动态筛选集规则：按标签 / 责任人 / 优先级 / 能力模块圈定用例，每次执行实时解析。
 * 各维度取交集；tags 任一命中即可（OR），owner 精确匹配；系统范围沿用套件 systemId。 */
export interface SuiteSelection {
  enabled: boolean;
  tags: string[];
  owner: string;
  priorities: Priority[];
  moduleIds: string[];
}
export type SuitePurpose = 'smoke' | 'regression' | 'patrol';
export interface TestSuite {
  id: string;
  name: string;
  systemId?: string | null;
  description: string;
  purpose: SuitePurpose;
  caseIds: string[];
  scenarioIds: string[];
  environmentId?: string | null;
  parallel: number;
  retries: number;
  failFast: boolean;
  schedule: SuiteSchedule;
  /** 动态筛选集（G3-1）：旧记录可能缺省，视为未开启。 */
  selection?: SuiteSelection;
  /** 服务端维护的巡检运行痕迹（只读）。 */
  patrol?: SuitePatrol;
  createdAt?: string;
  updatedAt?: string;
}
// PR 门禁历史记录（GET /api/ci/gates）：范围、结论与执行投影；只读回看。
export interface CiGateModuleHit {
  moduleId: string;
  moduleName: string;
  systemId?: string;
  paths?: string[];
  files: string[];
}
export interface CiGateDependentModule {
  moduleId: string;
  moduleName: string;
  via: string[];
}
export interface CiGateRecord {
  id: string;
  createdAt: string;
  // G6-4：change=PR 变更门禁（旧记录缺省按 change 处理）；release=发布前全量卡点。
  scope?: 'change' | 'release';
  repoPath?: string | null;
  range?: string | null;
  baseRef?: string;
  headRef?: string;
  changedFiles: string[];
  matchedModules: CiGateModuleHit[];
  dependentModules: CiGateDependentModule[];
  caseIds: string[];
  quarantinedCaseIds: string[];
  environmentId?: string | null;
  runId?: string | null;
  batchNo?: string | null;
  decision: 'pass' | 'fail' | 'timeout' | 'pending' | 'planned';
  reason: string;
  message: string;
  runStatus?: string | null;
  finishedAt?: string | null;
  stats?: RunStats;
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
  /** 轮询断言：真实尝试次数与子断言明细。 */
  attempts?: number;
  sub?: ResultAssertion[];
  /** 契约断言：全部违反点（路径 + 原因）。 */
  violations?: string[];
  /** 数据库断言：只读查询的 SQL 模板与执行摘要。 */
  sql?: string;
  query?: { columns: string[]; rowCount: number; elapsedMs: number };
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
  /** 轮询断言汇总：真实发起的请求次数与时间窗。 */
  poll?: { attempts: number; maxSeconds: number; intervalSeconds: number };
  logs: string[];
  request?: { method: string; url: string; headers: Record<string, string>; body: string };
  response?: { status: number; headers?: Record<string, string>; body: unknown };
  steps?: Result[];
}

/** 失败聚类归因：一次执行内的失败按「接口 + 消息特征」收敛为事件。 */
export interface AttributionItem {
  resultId: string;
  stepId?: string | null;
  caseId?: string;
  name: string;
  status: string;
  message: string;
}
export interface AttributionEvent {
  id: string;
  title: string;
  signaturePath: string;
  signatureMessage: string;
  suspectedEnvironment: boolean;
  envRatio: number;
  envReasons: string[];
  count: number;
  items: AttributionItem[];
}
export interface AttributionPayload {
  runId: string;
  runStatus: string;
  summary: { failedCount: number; eventCount: number; environmentEventCount: number };
  events: AttributionEvent[];
  rerunResultIds: string[];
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
// 责任人视角待办：过期待校准骨架用例与校准进度。
export interface OverdueSkeletonCase {
  caseId: string;
  title: string;
  owner: string;
  systemId: string;
  moduleId?: string;
  ageDays: number;
  createdAt: string;
}
export interface WeakAssertionCase {
  caseId: string;
  title: string;
  owner: string;
  systemId: string;
  moduleId?: string;
  priority: Priority;
  score: number;
  summary: string;
  reasons: string[];
}
export interface CaseRevisionChange {
  field: string;
  before: string;
  after: string;
}
export interface CaseRevision {
  id: string;
  caseId: string;
  caseTitle: string;
  action: string;
  actor: string;
  changes: CaseRevisionChange[];
  assertionRelaxed: boolean;
  relaxationReasons: string[];
  createdAt: string;
}
export interface ReportSubscription {
  id: string;
  name: string;
  suiteId: string;
  suiteName: string;
  kind: 'webhook' | 'email';
  target: string;
  onResult: 'always' | 'failed' | 'success';
  enabled: boolean;
  hasToken: boolean;
  configured: boolean;
  lastReceipt?: { ok: boolean; delivered?: string; message: string; at: string; statusCode?: number | null } | null;
  createdAt?: string;
  updatedAt?: string;
}
export interface NotificationDelivery {
  id: string;
  subscriptionId: string;
  subscriptionName: string;
  kind: string;
  target: string;
  suiteId: string;
  runId: string;
  status: string;
  subject: string;
  body: string;
  receipt: { ok: boolean; delivered?: string; message: string; at: string; statusCode?: number | null };
  at: string;
}
export interface SmtpSettings {
  host: string;
  port: number;
  user: string;
  fromAddr: string;
  useTls: boolean;
  enabled: boolean;
  hasPassword: boolean;
}
export interface ReportSubscriptionsResponse {
  items: ReportSubscription[];
  deliveries: NotificationDelivery[];
  smtp: SmtpSettings;
  onResultLabels: Record<string, string>;
}
export interface RequirementCoverageItem {
  requirementKey: string;
  caseCount: number;
  passed: number;
  failed: number;
  blocked: number;
  unexecuted: number;
  coverageRate: number;
  cases: { caseId: string; title: string; priority: Priority; status: string; lastRunAt?: string }[];
}
export interface RequirementCoverage {
  total: number;
  unassignedCount: number;
  items: RequirementCoverageItem[];
  systemId: string | null;
  q: string;
}
// 场景 / 流程覆盖（G5-1，含 G5-5 步骤级汇总）：GET /api/coverage/scenarios。
export interface ScenarioCoverageStepStat {
  caseId: string;
  title: string;
  executed: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped: number;
  lastStatus: string | null;
}
export interface ScenarioCoverageStat {
  runs: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped: number;
  lastRunAt: string | null;
  lastStatus: string | null;
  lastRunId: string | null;
  neverExecuted: boolean;
  steps: ScenarioCoverageStepStat[];
}
export interface ScenarioCoverageSummary {
  total: number;
  executed: number;
  verified: number;
  neverExecuted: number;
  unexecutedSteps: number;
}
export interface ScenarioCoverageResponse {
  days: number;
  systemId?: string | null;
  environmentId?: string | null;
  since: string;
  runCount: number;
  summary: ScenarioCoverageSummary;
  scenarios: Record<string, ScenarioCoverageStat>;
}
// 主动复跑探测（G4-1）：实体 + 报告（GET /api/flakyProbes/{id}/report）。
export interface FlakyProbe {
  id: string;
  name: string;
  caseId: string;
  environmentId: string;
  rounds: number;
  createdAt?: string;
  updatedAt?: string;
}
export type ProbeVerdict = 'flaky' | 'failing' | 'stable' | 'blocked' | 'pending' | 'inconclusive';
export interface FlakyProbeRound {
  runId: string;
  status: string;
  finishedAt: string | null;
  outcome: string;
  samples: number;
}
export interface FlakyProbeReport {
  probeId: string;
  name: string;
  caseId: string;
  environmentId: string;
  roundsPlanned: number;
  roundsFinished: number;
  pendingRounds: number;
  samples: number;
  passed: number;
  failed: number;
  blocked: number;
  skipped: number;
  passRate: number | null;
  verdict: ProbeVerdict;
  message: string;
  rounds: FlakyProbeRound[];
}
export interface FlakyProbeStartResult {
  probeId: string;
  rounds: number;
  runs: { id: string; name: string; status: string }[];
}
export interface CaseAttention {
  staleDays: number;
  total: number;
  skeletonTotal: number;
  calibratedTotal: number;
  calibrationProgress: number | null;
  overdueCount: number;
  overdue: OverdueSkeletonCase[];
  weakCount?: number;
  weakAssertions?: WeakAssertionCase[];
  ownerless: number;
  maxOverdueDays: number;
}
// 按天聚合的通过率趋势与校准进度。
export interface MetricsTrendPoint {
  date: string;
  total: number;
  passed: number;
  failed: number;
  error: number;
  blocked: number;
  passRate: number | null;
  calibratedInWindow: number;
}
export interface MetricsTrends {
  days: number;
  since: string;
  runsConsidered: number;
  points: MetricsTrendPoint[];
  calibration: {
    total: number;
    skeleton: number;
    calibrated: number;
    progress: number | null;
    batches: number;
    batchesInWindow: number;
    calibratedInWindow: number;
  };
}
export interface CaseStability {
  executions: number;
  passed: number;
  failed: number;
  passRate: number;
  flips: number;
  flaky: boolean;
  /** 契约漂移降权翻转次数：环境契约切换解释的通过/失败切换，不计入 flips/flaky；无降权时后端不下发。 */
  contractFlips?: number;
  /** 执行内重试后通过的次数（result.flaky）：与跨执行翻转统一计入 flaky 判定；为 0 时后端不下发。 */
  retryPasses?: number;
  recent: string[];
  lastStatus: string;
  lastRunId: string;
  /** 该用例当前是否处于 flaky 隔离状态（不在榜单也能对照）。 */
  quarantined?: boolean;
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
  suiteId?: string;
  // 主动复跑探测（G4-1）来源标记：由探测发起的执行才带。
  probeId?: string;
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
  | 'suiteId'
  | 'probeId'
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
  suiteId?: string;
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
  suites: TestSuite[];
  flakyProbes?: FlakyProbe[];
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
  suites: TestSuite;
  flakyProbes: FlakyProbe;
}
export type EntityName = keyof EntityMap;
// 接口覆盖率缺口：OpenAPI 声明接口 + 现有用例路径对照（只读聚合）。
export interface CoverageGapItem {
  id: string;
  systemId: string;
  systemName: string;
  method: string;
  path: string;
  summary: string;
  capability: string;
  source: 'openapi' | 'case' | string;
  docName: string;
  caseCount: number;
  skeletonCount: number;
  executableCount: number;
  lastStatus: string | null;
  lastRunAt: string | null;
  gap: 'no-case' | 'not-executable' | 'skeleton-only' | 'not-executed' | 'failing';
  caseIds?: string[];
}
export interface CoverageGapSummary {
  total: number;
  covered: number;
  noCase: number;
  notExecutable: number;
  skeletonOnly: number;
  notExecuted: number;
  failing: number;
  gaps: number;
  truncated: boolean;
  capabilityTotal: number;
  capabilityNoCase: number;
  capabilityNoExecutable: number;
  capabilitySkeletonOnly: number;
}
export interface CoverageGapSystem {
  systemId: string;
  systemName: string;
  total: number;
  covered: number;
  noCase: number;
  notExecutable: number;
  skeletonOnly: number;
  notExecuted: number;
  failing: number;
  docCount: number;
}
export interface CapabilityGap {
  moduleId: string;
  moduleName: string;
  systemId: string;
  systemName: string;
  caseCount: number;
  executableCount: number;
  gap: 'no-case' | 'no-executable' | 'skeleton-only';
}
export interface CoverageGaps {
  generatedAt: string;
  summary: CoverageGapSummary;
  systems: CoverageGapSystem[];
  gaps: CoverageGapItem[];
  capabilityGaps: CapabilityGap[];
}
// 缺陷单：失败一键建单（本地缺陷单 + 可选推送通道回执）。
export interface DefectReceipt {
  ok: boolean;
  statusCode: number | null;
  externalKey: string | null;
  message: string;
  at: string;
  durationMs: number;
}
export interface DefectChannel {
  provider: 'jira' | 'zentao' | 'webhook' | string;
  name: string;
  webhookUrl: string;
  projectKey: string;
  issueType: string;
  enabled: boolean;
  hasToken: boolean;
  configured: boolean;
  updatedAt?: string | null;
}
export interface DefectRecord {
  id: string;
  runId: string;
  resultId: string;
  stepId?: string;
  caseId?: string | null;
  caseTitle?: string;
  title: string;
  description: string;
  severity: 'high' | 'medium' | 'low' | string;
  assignee?: string;
  repro: string;
  batchNo?: string | null;
  environmentId?: string | null;
  status: 'open' | 'pushed' | 'push-failed' | string;
  provider?: string | null;
  projectKey?: string;
  externalKey?: string | null;
  receipt?: DefectReceipt | null;
  operator?: string;
  createdAt?: string;
}
