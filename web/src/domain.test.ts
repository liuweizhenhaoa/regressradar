import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  parseJson,
  parseStringMap,
  moveItem,
  toggleId,
  validateRun,
  isActive,
  canRetry,
  recommendedSelection,
  environmentPayload,
  previewPostman,
  filterCases,
  isSkeletonCase,
  withoutSkeletonTags,
  calibrationPayload,
  calibrationBatchPayload,
  calibrationBatchBrief,
  undoOutcomeText,
  suggestionBrief,
  assertionBrief,
  capabilityOf,
  domainOf,
  validateCase,
  parseTimeoutSeconds,
  timeoutSecondsError,
  TIMEOUT_SECONDS_ERROR,
  errorMessage,
  plainBackendMessage,
  nextStep,
  relativeTime,
  durationLabel,
  formatMs,
  resultHint,
  triageFailures,
  triageSummary,
  runTrend,
  uncoveredModules,
  p0OutsideScenarios,
  resultCounts,
  readRunList,
  runListSearch,
  resolveRunPageDisplay,
  readSystemListFilters,
  parseScopeParams,
  nextHitIndex,
  entityLabel,
  canGoBack,
  automationLabel,
  assertionLabel,
  assertionSuggestionNotice,
  suggestionReason,
  calibrationItemDiff,
  calibrationRecordMeta,
  calibrationStatusLabel,
  runDiffSummary,
  assertionChangeLabel,
  gateDecisionBadge,
  gateDecisionLabel,
  gateReasonLabel,
  gateRunSummary,
  gateScope,
  gateScopeLabel,
  stabilityQuery,
  stabilitySummary,
  stabilityWindowNote,
  stabilityWindows,
  probeBadge,
  probeCellLabel,
  preflightStatus,
  preflightBlocksSubmit,
  displayResultError,
  plainAssertionFailure,
  plainFailureSummary,
  reproRunCommand,
  calibrationProgressText,
  trendWindowStats,
  overdueCalibrationNotice,
  flakyLeaderboard,
  scenarioStepSummary,
  scenarioCoverageRows,
  probeVerdictLabel,
  probeVerdictBadge,
  probeSampleSummary,
  coverageGapLabel,
  coverageGapBadgeValue,
  coverageGapSummary,
  capabilityGapLabel,
  capabilityGapSummary,
  isDiff,
  diffLineKind,
  runSystemIds,
  environmentsForRun,
  parseRows,
  parseMapRows,
  suitePurposeLabel,
  suitePurposeHint,
  patrolSummary,
  suiteRunSummary,
  selectionActive,
  matchSelection,
  resolveSelection,
  selectionRuleText,
  formatDatasetRows,
  parseDatasetRows,
} from './domain.ts';
import type { CalibrationBatch, CaseStability, Result, RunDiff, RunDiffEntry } from './types.ts';

const diffEntry = (caseId: string, baseStatus: string | null, targetStatus: string | null): RunDiffEntry => ({
  caseId,
  name: `用例 ${caseId}`,
  baseStatus,
  targetStatus,
});
const diffFixture = (over: Partial<RunDiff> = {}): RunDiff => ({
  target: { id: 't', name: '本次执行', status: 'failed', finishedAt: null },
  base: { id: 'b', name: '基线任务', status: 'failed', finishedAt: null },
  newlyFailed: [],
  newlyPassed: [],
  stillFailed: [],
  added: [],
  removed: [],
  comparedCases: 3,
  note: null,
  ...over,
});

describe('run diff summary', () => {
  it('names the baseline and counts transitions', () => {
    assert.equal(
      runDiffSummary(
        diffFixture({
          newlyFailed: [diffEntry('a', 'passed', 'failed')],
          newlyPassed: [diffEntry('b', 'failed', 'passed'), diffEntry('c', 'error', 'passed')],
          stillFailed: [diffEntry('d', 'failed', 'failed')],
        }),
      ),
      '对比「基线任务」（3 条共同用例）：新增失败 1，恢复通过 2，持续失败 1。',
    );
  });
  it('mentions scope changes only when non-zero', () => {
    const text = runDiffSummary(diffFixture({ added: [diffEntry('e', null, 'passed')] }));
    assert.ok(text.includes('新增用例 1'));
    assert.ok(!text.includes('移除用例'));
    const both = runDiffSummary(
      diffFixture({ added: [diffEntry('e', null, 'passed')], removed: [diffEntry('f', 'passed', null)] }),
    );
    assert.ok(both.includes('新增用例 1') && both.includes('移除用例 1'));
  });
  it('falls back to the note when there is no baseline', () => {
    assert.equal(runDiffSummary(diffFixture({ base: null, note: '没有更早的已完成任务可对比。' })), '没有更早的已完成任务可对比。');
    assert.equal(runDiffSummary(diffFixture({ base: null, note: null })), '没有更早的已完成任务可对比。');
  });
  it('labels assertion flips, additions and removals', () => {
    assert.equal(
      assertionChangeLabel({ kind: 'flipped', name: 'status', expected: 200, basePassed: true, targetPassed: false }),
      'status：通过 → 失败',
    );
    assert.equal(
      assertionChangeLabel({ kind: 'added', name: 'json: code', expected: 0, basePassed: null, targetPassed: false }),
      'json: code：新增断言 · 失败',
    );
    assert.equal(
      assertionChangeLabel({ kind: 'removed', name: 'contains', expected: 'ok', basePassed: true, targetPassed: null }),
      'contains：移除断言 · 原通过',
    );
    assert.equal(
      assertionChangeLabel({ kind: 'flipped', name: null, basePassed: false, targetPassed: true }),
      '断言：失败 → 通过',
    );
  });
});

const stabilityFixture = (over: Partial<CaseStability> = {}): CaseStability => ({
  executions: 4,
  passed: 3,
  failed: 1,
  passRate: 0.75,
  flips: 1,
  flaky: false,
  recent: ['failed', 'passed', 'passed', 'passed'],
  lastStatus: 'failed',
  lastRunId: 'r4',
  ...over,
});

describe('case stability summary', () => {
  it('reports pass rate and flips for a stable case', () => {
    assert.equal(
      stabilitySummary(stabilityFixture()),
      '最近 4 次执行：通过 3 次（75%），通过/失败切换 1 次。',
    );
  });
  it('flags flaky cases with rerun guidance', () => {
    const text = stabilitySummary(stabilityFixture({ flips: 2, flaky: true }));
    assert.ok(text.includes('通过/失败切换 2 次'));
    assert.ok(text.includes('疑似不稳定（flaky）用例'));
    assert.ok(text.includes('失败先复跑确认'));
  });
  it('rounds the pass rate to whole percent', () => {
    const text = stabilitySummary(stabilityFixture({ executions: 3, passed: 2, failed: 1, passRate: 0.6667 }));
    assert.ok(text.includes('通过 2 次（67%）'));
  });
  it('explains downweighted contract-drift flips separately from business flips', () => {
    const text = stabilitySummary(stabilityFixture({ flips: 0, flaky: false, contractFlips: 4 }));
    assert.ok(text.includes('通过/失败切换 0 次'));
    assert.ok(text.includes('另有 4 次通过/失败切换由环境契约切换解释'));
    assert.ok(text.includes('已降权不计入切换次数与 flaky 判定'));
    assert.ok(!text.includes('疑似不稳定'));
  });
  it('keeps flaky guidance when business flips remain after downweight', () => {
    const text = stabilitySummary(stabilityFixture({ flips: 2, flaky: true, contractFlips: 2 }));
    assert.ok(text.includes('疑似不稳定（flaky）用例'));
    assert.ok(text.includes('另有 2 次通过/失败切换由环境契约切换解释'));
  });
  it('explains in-run retry passes as a unified instability signal', () => {
    const text = stabilitySummary(stabilityFixture({ flips: 0, flaky: true, retryPasses: 1 }));
    assert.ok(text.includes('通过/失败切换 0 次'));
    assert.ok(text.includes('另有 1 次执行内重试后才通过（结果带 flaky 标记）'));
    assert.ok(text.includes('与跨执行切换同口径计入不稳定判定'));
    assert.ok(text.includes('疑似不稳定（flaky）用例'));
  });
  it('omits the retry clause when there are no retry passes', () => {
    assert.ok(!stabilitySummary(stabilityFixture()).includes('重试后才通过'));
    assert.ok(!stabilitySummary(stabilityFixture({ retryPasses: 0 })).includes('重试后才通过'));
  });
  it('combines retry passes with contract-drift explanation', () => {
    const text = stabilitySummary(stabilityFixture({ flips: 0, flaky: true, retryPasses: 2, contractFlips: 3 }));
    assert.ok(text.includes('另有 2 次执行内重试后才通过'));
    assert.ok(text.includes('另有 3 次通过/失败切换由环境契约切换解释'));
    assert.ok(text.indexOf('重试后才通过') < text.indexOf('环境契约切换解释'));
  });
});

describe('case stability window', () => {
  it('maps window choices to query strings, defaulting to recent runs', () => {
    assert.equal(stabilityQuery('recent'), '?limit=10');
    assert.equal(stabilityQuery('7d'), '?days=7');
    assert.equal(stabilityQuery('30d'), '?days=30');
    assert.equal(stabilityQuery('unknown'), '?limit=10');
  });
  it('offers the three window choices in order', () => {
    assert.deepEqual(
      stabilityWindows.map((w) => w.id),
      ['recent', '7d', '30d'],
    );
  });
  it('describes coverage and empty windows in plain language', () => {
    assert.equal(stabilityWindowNote('7d', 12), '近 7 天窗口 · 覆盖 12 次已完成执行。');
    assert.equal(stabilityWindowNote('30d', 0), '近 30 天内没有已完成执行，换个窗口或先跑一轮回归。');
  });
});

describe('ci gate labels', () => {
  it('maps all five decisions to labels and badge tones', () => {
    assert.equal(gateDecisionLabel('pass'), '放行');
    assert.equal(gateDecisionLabel('fail'), '拦截');
    assert.equal(gateDecisionLabel('timeout'), '等待超时');
    assert.equal(gateDecisionLabel('pending'), '未等待结果');
    assert.equal(gateDecisionLabel('planned'), '演练计划');
    assert.equal(gateDecisionLabel('unknown'), 'unknown');
    assert.equal(gateDecisionBadge('pass'), 'passed');
    assert.equal(gateDecisionBadge('fail'), 'failed');
    assert.equal(gateDecisionBadge('timeout'), 'blocked');
    assert.equal(gateDecisionBadge('pending'), 'queued');
    assert.equal(gateDecisionBadge('planned'), 'skipped');
    assert.equal(gateDecisionBadge('unknown'), '');
  });
  it('explains gate reasons in plain Chinese, falling back to raw value', () => {
    assert.equal(gateReasonLabel('no-affected-cases'), '无可自动执行的受影响用例');
    assert.equal(gateReasonLabel('quarantined-only'), '受影响用例均已隔离');
    assert.equal(gateReasonLabel('still-running'), '等待结束时仍在执行');
    assert.equal(gateReasonLabel('no-executable-cases'), '范围内无可自动执行用例');
    assert.equal(gateReasonLabel('mystery'), 'mystery');
  });
  it('treats legacy records without scope as PR change gates (G6-4)', () => {
    assert.equal(gateScope({}), 'change');
    assert.equal(gateScope({ scope: 'change' }), 'change');
    assert.equal(gateScope({ scope: 'release' }), 'release');
    assert.equal(gateScopeLabel({}), 'PR 变更');
    assert.equal(gateScopeLabel({ scope: 'release' }), '发布全量');
  });
  it('summarizes run outcome with stats, status only, or dash', () => {
    assert.equal(
      gateRunSummary({ runStatus: 'failed', stats: { total: 4, passed: 3, failed: 1, blocked: 0 } }),
      '失败 · 通过 3 / 失败 1 / 共 4',
    );
    assert.equal(gateRunSummary({ runStatus: 'running', stats: { total: 0, passed: 0, failed: 0, blocked: 0 } }), '执行中');
    assert.equal(gateRunSummary({ runStatus: 'queued' }), '排队中');
    assert.equal(gateRunSummary({}), '—');
  });
});

describe('environment probe badge', () => {
  const probe = (over: Partial<import('./types.ts').EnvironmentProbe> = {}) => ({
    ok: true,
    status: 200,
    latencyMs: 12,
    at: '2026-12-29T00:00:00Z',
    ...over,
  });
  it('distinguishes missing base url and unverified states', () => {
    assert.equal(probeBadge('', undefined), '缺少基础地址');
    assert.equal(probeBadge('http://target.test', undefined), '已配置基础地址 · 连通性未验证');
  });
  it('shows verified state with the actual HTTP status', () => {
    assert.equal(probeBadge('http://target.test', probe()), '连通性已验证 · HTTP 200');
    assert.equal(probeBadge('http://target.test', probe({ status: 404 })), '连通性已验证 · HTTP 404');
  });
  it('flags failure and points to the detail reason', () => {
    assert.equal(probeBadge('http://target.test', probe({ ok: false, status: null })), '连通性测试失败 · 详见下方原因');
  });
});

describe('environment connectivity column', () => {
  const probe = (over: Partial<import('./types.ts').EnvironmentProbe> = {}) => ({
    ok: true,
    status: 200,
    latencyMs: 12,
    at: '2026-12-29T00:00:00Z',
    ...over,
  });
  it('labels probing / missing address / untested states', () => {
    assert.equal(probeCellLabel('http://t.test', undefined, true), '探测中…');
    assert.equal(probeCellLabel('', undefined, false), '无基础地址');
    assert.equal(probeCellLabel('http://t.test', undefined, false), '未测试');
  });
  it('labels reachable with HTTP status and unreachable plainly', () => {
    assert.equal(probeCellLabel('http://t.test', probe({ status: 404 }), false), '可达 · HTTP 404');
    assert.equal(probeCellLabel('http://t.test', probe({ ok: false, status: null }), false), '不可达');
  });
});

describe('run preflight gate', () => {
  const probe = (over: Partial<import('./types.ts').EnvironmentProbe> = {}) => ({
    ok: true,
    status: 200,
    latencyMs: 12,
    at: '2026-12-29T00:00:00Z',
    ...over,
  });
  it('maps base url / busy / probe / error to the five preflight states', () => {
    assert.equal(preflightStatus('', false, null, ''), 'skip');
    assert.equal(preflightStatus('http://t.test', true, null, ''), 'checking');
    assert.equal(preflightStatus('http://t.test', false, null, ''), 'checking');
    assert.equal(preflightStatus('http://t.test', false, probe(), ''), 'ok');
    assert.equal(preflightStatus('http://t.test', false, probe({ ok: false, status: null }), ''), 'unreachable');
    assert.equal(preflightStatus('http://t.test', false, null, '夹具暂不可用'), 'unknown');
  });
  it('blocks submit while checking and until an unreachable env is acknowledged', () => {
    assert.equal(preflightBlocksSubmit('checking', true), true);
    assert.equal(preflightBlocksSubmit('unreachable', false), true);
    assert.equal(preflightBlocksSubmit('unreachable', true), false);
  });
  it('never blocks on skip / ok / unknown states', () => {
    assert.equal(preflightBlocksSubmit('skip', false), false);
    assert.equal(preflightBlocksSubmit('ok', false), false);
    assert.equal(preflightBlocksSubmit('unknown', false), false);
  });
});

describe('JSON validation', () => {
  it('rejects malformed JSON with its field name', () => assert.throws(() => parseJson('{', '断言'), /断言/));
  it('rejects non-string maps instead of coercing secrets', () => {
    assert.throws(() => parseStringMap('{"token":123}', '变量'), /字符串/);
    assert.throws(() => parseStringMap('[]', '变量'), /对象/);
    assert.deepEqual(parseStringMap('{"token":"abc"}', '变量'), { token: 'abc' });
  });
});
describe('scenario and selection state', () => {
  it('reorders without mutating or losing variables', () => {
    const source = [{ caseId: 'a', variables: { x: '1' } }, { caseId: 'b' }];
    assert.deepEqual(moveItem(source, 0, 1), [source[1], source[0]]);
    assert.equal(source[0].caseId, 'a');
    assert.deepEqual(moveItem(source, 0, -1), source);
  });
  it('toggles selections without duplicates', () => {
    assert.deepEqual(toggleId(['a'], 'a'), []);
    assert.deepEqual(toggleId(['a'], 'b'), ['a', 'b']);
  });
});
describe('execution guards', () => {
  it('counts only executor-supported case types as automatic', async () => {
    const domain = await import('./domain.ts');
    assert.equal(typeof domain.canExecuteCase, 'function');
    for (const type of ['API', 'UI', 'E2E', 'UNIT', 'MANUAL']) {
      for (const automation of ['http', 'postman', 'browser', 'manual', 'unknown']) {
        assert.equal(
          domain.canExecuteCase({ type, automation }),
          !['UNIT', 'MANUAL'].includes(type) && ['http', 'postman', 'browser'].includes(automation),
        );
      }
    }
  });
  const good = { name: '回归', environmentId: 'e1', caseIds: ['c1'], scenarioIds: [], parallel: 1, retries: 0, failFast: false };
  it('requires environment and actual selected work', () => {
    assert.deepEqual(validateRun(good), []);
    assert.match(validateRun({ ...good, environmentId: '', caseIds: [] }).join(' '), /环境/);
    assert.match(validateRun({ ...good, caseIds: [] }).join(' '), /用例|场景/);
  });
  it('enforces the same scope limits as the API', () => {
    assert.deepEqual(validateRun({ ...good, caseIds: Array(1000).fill('c'), scenarioIds: Array(200).fill('s') }), []);
    assert.match(validateRun({ ...good, caseIds: Array(1001).fill('c') }).join(' '), /1000/);
    assert.match(validateRun({ ...good, scenarioIds: Array(201).fill('s') }).join(' '), /200/);
  });
  it('rejects out of range and fractional options', () => {
    assert.equal(validateRun({ ...good, parallel: 9, retries: 3 }).length, 2);
    assert.equal(validateRun({ ...good, parallel: 1.5 }).length, 1);
  });
  it('offers retry only for terminal failed work', () => {
    assert.equal(canRetry({ status: 'passed', results: [] }), false);
    assert.equal(canRetry({ status: 'cancelled', results: [] }), false);
    assert.equal(canRetry({ status: 'running', results: [{ status: 'failed' }] }), false);
    assert.equal(canRetry({ status: 'failed', results: [{ status: 'blocked' }] }), false);
    assert.equal(canRetry({ status: 'failed', results: [{ status: 'failed' }] }), true);
    assert.equal(canRetry({ status: 'error', results: [] }), true);
  });
  it('does not run recommended scenario steps again as standalone cases', () => {
    assert.deepEqual(recommendedSelection(['a', 'b', 'c'], ['s'], [{ id: 's', steps: [{ caseId: 'a' }, { caseId: 'b' }] }]), {
      caseIds: ['c'],
      scenarioIds: ['s'],
    });
  });
  it('only polls queued and running runs', () => {
    assert.equal(isActive('queued'), true);
    assert.equal(isActive('running'), true);
    for (const s of ['passed', 'failed', 'cancelled', 'error']) assert.equal(isActive(s), false);
  });
});
describe('secret editing', () => {
  it('rejects a hidden baseUrl override without echoing its value', () => {
    assert.throws(
      () => environmentPayload({ name: 'dev' }, '{"baseUrl":"http://private-target.test"}', []),
      (error) => {
        assert.match(String(error), /baseUrl/);
        assert.doesNotMatch(String(error), /private-target/);
        return true;
      },
    );
    assert.deepEqual(environmentPayload({ name: 'dev' }, '{}', ['baseUrl']).deleteSecretKeys, ['baseUrl']);
  });
  it('omits untouched secrets and sends explicit deletion keys', () => {
    assert.deepEqual(environmentPayload({ name: 'dev', baseUrl: 'http://localhost', variables: {} }, '{}', ['old']), {
      name: 'dev',
      baseUrl: 'http://localhost',
      variables: {},
      deleteSecretKeys: ['old'],
    });
  });
  it('only sends new values', () => {
    assert.deepEqual(environmentPayload({ name: 'dev' }, '{"token":"new"}', []).secrets, { token: 'new' });
  });
});
describe('Postman preview', () => {
  it('walks folders without changing the original scripts', () => {
    const collection = {
      info: { name: 'Shop' },
      item: [
        {
          name: 'Folder',
          item: [{ name: 'Create', request: { method: 'POST', url: { raw: '{{baseUrl}}/shop' } }, event: [{ listen: 'test' }] }],
        },
      ],
    };
    assert.deepEqual(previewPostman(collection), [{ name: 'Folder / Create', method: 'POST', url: '{{baseUrl}}/shop', scripts: 1 }]);
    assert.equal(collection.item[0].item[0].event.length, 1);
  });
  it('rejects non-collection input', () => assert.throws(() => previewPostman({}), /Collection/));
});
describe('cases and API errors', () => {
  it('filters title, tags, system and priority together', () => {
    const cases = [
      { id: '1', title: '创建订单', tags: ['smoke'], systemId: 's1', priority: 'P0', type: 'API' },
      { id: '2', title: '登录', tags: [], systemId: 's2', priority: 'P1', type: 'UI' },
    ];
    assert.equal(filterCases(cases, { query: 'SMOKE', systemId: 's1', priority: 'P0', type: '' }).length, 1);
    assert.equal(filterCases(cases, { query: '', systemId: 's2', priority: 'P0', type: '' }).length, 0);
  });
  it('filters branch cases by capability and by domain through its capability', () => {
    const modules = [{ id: 'm1', domainId: 'd1' }, { id: 'm2', domainId: 'd2' }, { id: 'm3' }];
    const cases = [
      { id: '1', title: '余额支付成功', tags: [], systemId: 's1', priority: 'P0', type: 'API', moduleId: 'm1' },
      { id: '2', title: '余额不足', tags: [], systemId: 's1', priority: 'P1', type: 'API', moduleId: 'm2' },
      { id: '3', title: '未关联能力', tags: [], systemId: 's1', priority: 'P2', type: 'API' },
    ];
    assert.deepEqual(
      filterCases(cases, { query: '', systemId: '', priority: '', type: '', moduleId: 'm1' }, modules).map((c) => c.id),
      ['1'],
    );
    assert.deepEqual(
      filterCases(cases, { query: '', systemId: '', priority: '', type: '', domainId: 'd2' }, modules).map((c) => c.id),
      ['2'],
    );
    assert.equal(filterCases(cases, { query: '', systemId: '', priority: '', type: '', domainId: 'd1' }, modules).length, 1);
    assert.equal(filterCases(cases, { query: '', systemId: '', priority: '', type: '' }, modules).length, 3);
  });
  it('recognizes skeleton markers with trim and case tolerance', () => {
    assert.equal(isSkeletonCase({ tags: ['断言待校验'] }), true);
    assert.equal(isSkeletonCase({ tags: [' 骨架用例 '] }), true);
    assert.equal(isSkeletonCase({ tags: ['Skeleton'] }), true);
    assert.equal(isSkeletonCase({ tags: ['ASSERTIONS-PENDING'] }), true);
    assert.equal(isSkeletonCase({ tags: ['smoke', 'P0'] }), false);
    assert.equal(isSkeletonCase({ tags: [] }), false);
  });
  it('filters by calibration status and combines with other filters', () => {
    const cases = [
      { id: '1', title: '创建订单', tags: ['断言待校验'], systemId: 's1', priority: 'P0', type: 'API' },
      { id: '2', title: '登录', tags: ['smoke'], systemId: 's1', priority: 'P1', type: 'API' },
      { id: '3', title: '退款', tags: ['skeleton'], systemId: 's2', priority: 'P0', type: 'API' },
    ];
    const base = { query: '', systemId: '', priority: '', type: '' };
    assert.deepEqual(filterCases(cases, { ...base, calibration: 'pending' }).map((c) => c.id), ['1', '3']);
    assert.deepEqual(filterCases(cases, { ...base, calibration: 'ready' }).map((c) => c.id), ['2']);
    assert.deepEqual(filterCases(cases, { ...base, calibration: 'pending', systemId: 's1' }).map((c) => c.id), ['1']);
    assert.deepEqual(filterCases(cases, { ...base, calibration: 'ready', priority: 'P0' }).map((c) => c.id), []);
    // 未带该字段或非法值时保持旧行为：不筛校准状态。
    assert.equal(filterCases(cases, base).length, 3);
    assert.equal(filterCases(cases, { ...base, calibration: '' }).length, 3);
    assert.equal(filterCases(cases, { ...base, calibration: 'bogus' }).length, 3);
  });
  it('resolves capability and domain lookups for branch cases', () => {
    const modules = [{ id: 'm1', domainId: 'd1' }];
    const domains = [{ id: 'd1', name: '支付域' }];
    assert.equal(capabilityOf(modules, { moduleId: 'm1' })?.id, 'm1');
    assert.equal(capabilityOf(modules, {}), undefined);
    assert.equal(domainOf(domains, capabilityOf(modules, { moduleId: 'm1' }))?.name, '支付域');
    assert.equal(domainOf(domains, undefined), undefined);
    assert.equal(domainOf(domains, { domainId: 'missing' }), undefined);
  });
  it('parses quick request timeout with one 1–60 second rule for send and save-as-case', () => {
    for (const value of ['1', '1.5', '30', '60', ' 45 ']) {
      const parsed = parseTimeoutSeconds(value);
      assert.equal(parsed.error, '');
      assert.equal(parsed.seconds, Number(value.trim()));
    }
    for (const value of ['', ' ', '0', '0.5', '0.999', '-1', '60.1', '61', '120', '999', 'abc', 'Infinity', 'NaN']) {
      assert.deepEqual(parseTimeoutSeconds(value), { seconds: null, error: TIMEOUT_SECONDS_ERROR });
    }
    for (const value of [1, 1.5, 30, 60]) assert.equal(timeoutSecondsError(value), '');
    for (const value of [0, 0.5, 61, 121, null, undefined, '30', NaN, Infinity]) assert.equal(timeoutSecondsError(value), TIMEOUT_SECONDS_ERROR);
  });
  it('validates HTTP and browser fields before saving', () => {
    assert.ok(validateCase({ title: '', systemId: '', automation: 'http', request: { url: '', timeout: 0 } }).length > 2);
    assert.deepEqual(
      validateCase({ title: 'API', systemId: 's', automation: 'http', request: { url: '/health', timeout: 10 }, assertions: [] }),
      [],
    );
    for (const timeout of [1, 1.5, 60])
      assert.deepEqual(validateCase({ title: 'API', systemId: 's', automation: 'http', request: { url: '/health', timeout } }), []);
    for (const timeout of [0, 0.5, 61, 121, 900])
      assert.deepEqual(
        validateCase({ title: 'API', systemId: 's', automation: 'http', request: { url: '/health', timeout } }),
        [TIMEOUT_SECONDS_ERROR],
      );
    assert.match(
      validateCase({ title: 'UI', systemId: 's', automation: 'browser', browserSteps: [{ action: 'click' }] }).join(' '),
      /selector/,
    );
  });
  it('rejects unsupported type and executor combinations', () => {
    for (const type of ['UNIT', 'MANUAL']) {
      for (const automation of ['http', 'browser', 'postman']) {
        assert.match(validateCase({ title: 'case', systemId: 's', type, automation }).join(' '), /手动/);
      }
      assert.deepEqual(validateCase({ title: 'case', systemId: 's', type, automation: 'manual' }), []);
    }
  });
  it('formats backend validation arrays', () =>
    assert.match(errorMessage({ detail: [{ loc: ['body', 'name'], msg: 'Field required' }] }), /name: Field required/));
  it('maps timeout validation errors to the shared Chinese range message', () => {
    for (const loc of [['body', 'request', 'timeout'], ['body', 'timeout']]) {
      const message = errorMessage({ detail: [{ loc, msg: 'Input should be less than or equal to 60' }] });
      assert.match(message, /超时（秒）/);
      assert.match(message, /1–60 秒/);
      assert.doesNotMatch(message, /Input should/);
    }
  });
  it('translates known backend conflict messages and keeps unknown ones verbatim', () => {
    assert.match(errorMessage(new Error('Entity is still referenced and cannot be deleted')), /仍被其他记录引用/);
    assert.match(errorMessage({ detail: 'System code must be unique' }), /系统标识已被占用/);
    assert.equal(errorMessage(new Error('后端自定义中文提示')), '后端自定义中文提示');
    assert.equal(plainBackendMessage('  Wait for the run to finish before retrying  '), '任务仍在执行，结束后才能重试失败项。');
    assert.equal(plainBackendMessage('unknown backend text'), 'unknown backend text');
  });
});
describe('workspace next step', () => {
  const base = { systems: 1, cases: 1, environments: 1, runs: 1, changes: 1, pendingChanges: 1, latestRunId: 'r1' };
  it('walks setup in order and names the missing prerequisite', () => {
    assert.match(nextStep({ ...base, systems: 0 }).title, /系统/);
    assert.equal(nextStep({ ...base, systems: 0 }).to, '/systems');
    assert.match(nextStep({ ...base, cases: 0 }).label, /2 \/ 4/);
    assert.equal(nextStep({ ...base, environments: 0 }).to, '/environments');
    assert.match(nextStep({ ...base, runs: 0 }).label, /4 \/ 4/);
    assert.equal(nextStep({ ...base, runs: 0 }).to, '/regression');
  });
  it('points to change registration once execution history exists', () => {
    const step = nextStep({ ...base, changes: 0 });
    assert.equal(step.to, '/changes');
    assert.deepEqual(step.secondary, { label: '查看最新报告', to: '/runs/r1' });
  });
  it('points to regression when changes await verification', () => {
    const step = nextStep(base);
    assert.equal(step.to, '/regression');
    assert.match(step.text, /1 条变更/);
    assert.deepEqual(step.secondary, { label: '查看最新报告', to: '/runs/r1' });
  });
  it('omits the report shortcut without history', () => {
    assert.equal(nextStep({ ...base, changes: 0, latestRunId: undefined }).secondary, undefined);
  });
});

describe('scan-friendly run presentation', () => {
  const now = Date.parse('2026-11-18T10:30:00+08:00');
  it('renders recent timestamps as relative time and falls back to a date', () => {
    assert.equal(relativeTime('2026-11-18T10:29:30+08:00', now), '刚刚');
    assert.equal(relativeTime('2026-11-18T10:12:00+08:00', now), '18 分钟前');
    assert.equal(relativeTime('2026-11-18T07:30:00+08:00', now), '3 小时前');
    assert.equal(relativeTime('2026-11-16T10:30:00+08:00', now), '2 天前');
    assert.equal(relativeTime('2026-11-01T10:30:00+08:00', now), '11月1日');
    assert.equal(relativeTime(undefined, now), '—');
    assert.equal(relativeTime('not-a-date', now), 'not-a-date');
  });
  it('labels durations at ms, second and minute scale', () => {
    assert.equal(durationLabel('2026-11-18T10:30:00Z', '2026-11-18T10:30:00.420Z'), '420 ms');
    assert.equal(durationLabel('2026-11-18T10:30:00Z', '2026-11-18T10:30:04.200Z'), '4.2 秒');
    assert.equal(durationLabel('2026-11-18T10:30:00Z', '2026-11-18T10:31:05Z'), '1 分 5 秒');
    assert.equal(durationLabel(undefined, '2026-11-18T10:30:00Z'), '');
    assert.equal(durationLabel('2026-11-18T10:30:00Z', undefined), '');
  });
  it('formats raw executor milliseconds without float noise', () => {
    assert.equal(formatMs(9659.320000000002), '9.66 秒');
    assert.equal(formatMs(331.69), '332 ms');
    assert.equal(formatMs(2300.8), '2.3 秒');
    assert.equal(formatMs(10000), '10 秒');
    assert.equal(formatMs(65000), '1 分 5 秒');
    assert.equal(formatMs(0), '0 ms');
    assert.equal(formatMs(undefined), '0 ms');
    assert.equal(formatMs(-5), '0 ms');
    assert.equal(formatMs(NaN), '0 ms');
  });
  it('surfaces the first failure reason without opening the result', () => {
    assert.equal(
      resultHint({
        status: 'failed',
        error: '',
        assertions: [
          { name: '状态码', passed: true },
          { name: '订单号', passed: false, error: '期望 200，实际 500' },
        ],
      }),
      '订单号：期望 200，实际 500',
    );
    assert.equal(resultHint({ status: 'error', error: '连接被拒绝', assertions: [] }), '连接被拒绝');
    assert.equal(resultHint({ status: 'passed', assertions: [{ name: '状态码', passed: true }] }), '');
    assert.equal(resultHint({ status: 'blocked', assertions: [] }), '');
  });
  it('prefers the environment contract drift hint over raw assertion diffs', () => {
    const hint = '断言仍期望「链路追踪未启用」的降级契约（503/50301），实际响应为 HTTP 200：追踪似乎已开启，这是环境契约切换而非业务回归。';
    assert.equal(
      resultHint({
        status: 'failed',
        contractHint: hint,
        assertions: [{ name: 'status', passed: false, error: '期望 503，实际 200' }],
      }),
      hint,
    );
    // 超长提示按既有 80 字截断契约收敛，完整内容由详情区 Alert 展示。
    const long = '环'.repeat(120);
    assert.equal(resultHint({ status: 'failed', contractHint: long, assertions: [] }), `${'环'.repeat(80)}…`);
    // 无契约提示时保持原有首个失败断言口径。
    assert.equal(
      resultHint({ status: 'failed', assertions: [{ name: 'status', passed: false, error: '期望 200，实际 500' }] }),
      '状态码：期望 200，实际 500',
    );
  });
});

describe('failure triage', () => {
  const triageResult = (over: Partial<Result> & Pick<Result, 'id' | 'name' | 'status'>): Result => ({
    durationMs: 5,
    assertions: [],
    logs: [],
    ...over,
  });
  it('splits drift, business and execution failures and ignores passed/skipped', () => {
    const triage = triageFailures([
      triageResult({ id: 'r1', caseId: 'c1', name: '追踪查询', status: 'failed', contractHint: '环境契约切换而非业务回归。' }),
      triageResult({
        id: 'r2',
        caseId: 'c2',
        name: '创建订单',
        status: 'failed',
        assertions: [{ name: 'status', passed: false, error: '期望 200，实际 500' }],
      }),
      triageResult({ id: 'r3', caseId: 'c3', name: '支付回调', status: 'error', error: '连接被拒绝' }),
      triageResult({ id: 'r4', caseId: 'c4', name: '退款', status: 'blocked' }),
      triageResult({ id: 'r5', caseId: 'c5', name: '登录', status: 'passed' }),
      triageResult({ id: 'r6', caseId: 'c6', name: '跳过项', status: 'skipped' }),
    ]);
    assert.equal(triage.total, 4);
    assert.deepEqual(triage.drift.map((i) => i.resultId), ['r1']);
    assert.deepEqual(triage.business.map((i) => i.resultId), ['r2']);
    assert.deepEqual(triage.execution.map((i) => i.resultId), ['r3', 'r4']);
    assert.equal(triage.drift[0].caseId, 'c1');
    assert.equal(triage.drift[0].contractHint, '环境契约切换而非业务回归。');
    assert.equal(triage.drift[0].hint, '环境契约切换而非业务回归。');
    assert.equal(triage.business[0].hint, '状态码：期望 200，实际 500');
    assert.equal(triage.business[0].contractHint, undefined);
    assert.equal(triage.execution[0].hint, '连接被拒绝');
    assert.equal(triageSummary(triage), '契约漂移（疑似上游变更）1 · 业务断言失败 1 · 执行异常 2');
  });
  it('flattens scenario steps to leaf items without double counting the parent', () => {
    const triage = triageFailures([
      triageResult({
        id: 'sc1',
        scenarioId: 's1',
        name: '下单场景',
        status: 'failed',
        steps: [
          triageResult({ id: 'st1', caseId: 'c1', name: '步骤一', status: 'failed', contractHint: '追踪开关切换。' }),
          triageResult({ id: 'st2', caseId: 'c2', name: '步骤二', status: 'failed' }),
          triageResult({ id: 'st3', caseId: 'c3', name: '步骤三', status: 'passed' }),
        ],
      }),
    ]);
    assert.equal(triage.total, 2);
    assert.deepEqual(triage.drift, [
      { resultId: 'sc1', stepId: 'st1', caseId: 'c1', scenarioId: 's1', name: '步骤一', status: 'failed', hint: '追踪开关切换。', contractHint: '追踪开关切换。' },
    ]);
    assert.equal(triage.business[0].resultId, 'sc1');
    assert.equal(triage.business[0].stepId, 'st2');
  });
  it('keeps a bad scenario parent visible when all leaves are fine', () => {
    const triage = triageFailures([
      triageResult({
        id: 'sc2',
        name: '汇总报错场景',
        status: 'error',
        error: '执行器汇总阶段报错',
        steps: [triageResult({ id: 'st1', caseId: 'c1', name: '步骤一', status: 'passed' })],
      }),
    ]);
    assert.equal(triage.total, 1);
    assert.equal(triage.execution[0].resultId, 'sc2');
    assert.equal(triage.execution[0].stepId, undefined);
    assert.equal(triage.execution[0].hint, '执行器汇总阶段报错');
  });
  it('reuses the result hint contract: drift priority and 80-char truncation', () => {
    const long = '环'.repeat(120);
    const triage = triageFailures([
      triageResult({
        id: 'r1',
        name: '长提示',
        status: 'failed',
        contractHint: long,
        assertions: [{ name: 'status', passed: false, error: '期望 503，实际 200' }],
      }),
    ]);
    assert.equal(triage.drift[0].hint, `${'环'.repeat(80)}…`);
    assert.equal(triage.drift[0].contractHint, long);
    assert.equal(triageSummary(triageFailures([])), '契约漂移（疑似上游变更）0 · 业务断言失败 0 · 执行异常 0');
  });
});

describe('lead coverage and trend', () => {
  it('runTrend keeps finished runs chronological with pass rate', () => {
    const runs = [
      { id: 'a', name: 'old', status: 'passed', createdAt: '2026-11-18T01:00:00Z', stats: { total: 4, passed: 4 } },
      { id: 'b', name: 'active', status: 'running', createdAt: '2026-11-18T02:00:00Z', stats: { total: 4, passed: 1 } },
      { id: 'c', name: 'new', status: 'failed', createdAt: '2026-11-18T03:00:00Z', stats: { total: 4, passed: 2 } },
      { id: 'd', name: 'empty', status: 'passed', createdAt: '2026-11-18T04:00:00Z', stats: { total: 0, passed: 0 } },
    ];
    const trend = runTrend(runs);
    assert.deepEqual(
      trend.map((t) => t.id),
      ['a', 'c'],
    );
    assert.equal(trend[1].rate, 0.5);
    assert.equal(runTrend(runs, 1)[0].id, 'c');
  });
  it('uncoveredModules lists modules without any case', () => {
    const modules = [{ id: 'm1' }, { id: 'm2' }];
    assert.deepEqual(
      uncoveredModules(modules, [{ moduleId: 'm1' }, {}]).map((m) => m.id),
      ['m2'],
    );
  });
  it('p0OutsideScenarios lists P0 cases no scenario references', () => {
    const cases = [
      { id: 'c1', priority: 'P0' },
      { id: 'c2', priority: 'P0' },
      { id: 'c3', priority: 'P1' },
    ];
    const scenarios = [{ steps: [{ caseId: 'c1' }] }];
    assert.deepEqual(
      p0OutsideScenarios(cases, scenarios).map((c) => c.id),
      ['c2'],
    );
  });
});

describe('interaction convenience helpers', () => {
  it('resultCounts groups results by status for filter chips', () => {
    assert.deepEqual(resultCounts([{ status: 'passed' }, { status: 'failed' }, { status: 'failed' }]), { passed: 1, failed: 2 });
    assert.deepEqual(resultCounts([]), {});
  });
  it('readRunList restores query, status and page offset from the URL', () => {
    assert.deepEqual(readRunList(new URLSearchParams('q=login&status=failed&batch=WB-1&page=3')), {
      query: 'login',
      status: 'failed',
      batch: 'WB-1',
      offset: 40,
      size: 20,
    });
    assert.deepEqual(readRunList(new URLSearchParams('status=bogus&page=0')), { query: '', status: '', batch: '', offset: 0, size: 20 });
    assert.deepEqual(readRunList(new URLSearchParams('page=-2')), { query: '', status: '', batch: '', offset: 0, size: 20 });
    assert.deepEqual(readRunList(new URLSearchParams('page=abc')), { query: '', status: '', batch: '', offset: 0, size: 20 });
    assert.deepEqual(readRunList(new URLSearchParams()), { query: '', status: '', batch: '', offset: 0, size: 20 });
  });
  it('readRunList honours an allowed page size and rejects others', () => {
    assert.deepEqual(readRunList(new URLSearchParams('size=50&page=3')), { query: '', status: '', batch: '', offset: 100, size: 50 });
    assert.deepEqual(readRunList(new URLSearchParams('size=100&page=2')), { query: '', status: '', batch: '', offset: 100, size: 100 });
    assert.deepEqual(readRunList(new URLSearchParams('size=7&page=2')), { query: '', status: '', batch: '', offset: 20, size: 20 });
  });
  it('runListSearch writes shareable list state and omits defaults', () => {
    assert.equal(runListSearch({ query: '登录', status: 'failed', offset: 40 }), '?q=%E7%99%BB%E5%BD%95&status=failed&page=3');
    assert.equal(runListSearch({ query: '', status: '', offset: 0 }), '');
    assert.equal(runListSearch({ query: '', status: '', offset: 20 }), '?page=2');
    assert.equal(runListSearch({ query: '', status: '', batch: 'WB-2026-001', offset: 0 }), '?batch=WB-2026-001');
    assert.equal(runListSearch({ query: '', status: '', offset: 100, size: 50 }), '?page=3&size=50');
    assert.equal(runListSearch({ query: '', status: '', offset: 0, size: 100 }), '?size=100');
  });
  it('readSystemListFilters backfills systems search, system/domain and archived filters from URL', () => {
    assert.deepEqual(readSystemListFilters(new URLSearchParams('q=TradeAgent&system=sys-1&domain=dom-1&archived=1')), {
      query: 'TradeAgent',
      systemId: 'sys-1',
      domainId: 'dom-1',
      showArchived: true,
    });
    assert.deepEqual(readSystemListFilters(new URLSearchParams('showArchived=true')), {
      query: '',
      systemId: '',
      domainId: '',
      showArchived: true,
    });
    assert.deepEqual(readSystemListFilters(new URLSearchParams('archived=0')), {
      query: '',
      systemId: '',
      domainId: '',
      showArchived: false,
    });
    assert.deepEqual(readSystemListFilters(new URLSearchParams()), {
      query: '',
      systemId: '',
      domainId: '',
      showArchived: false,
    });
  });
  it('resolveRunPageDisplay retains stale rows while a new query key loads', () => {
    const loaded = { key: '0|||20', page: { items: [{ id: 'run-1' }], total: 1 } };
    assert.deepEqual(resolveRunPageDisplay(null, '0|SMOKE||20', '0|SMOKE||20'), { page: null, stale: false, loading: true });
    assert.deepEqual(resolveRunPageDisplay(loaded, '0|||20', '0|||20'), {
      page: loaded.page,
      stale: false,
      loading: true,
    });
    assert.deepEqual(resolveRunPageDisplay(loaded, '0|SMOKE||20', '0|SMOKE||20'), {
      page: loaded.page,
      stale: true,
      loading: true,
    });
    assert.deepEqual(resolveRunPageDisplay(loaded, '0|SMOKE||20', ''), {
      page: loaded.page,
      stale: true,
      loading: false,
    });
  });
  it('generates a stable-format batch number and rejects control characters', async () => {
    const { makeBatchNo, isValidBatchNo } = await import('./domain.ts');
    assert.equal(makeBatchNo(new Date(2026, 11, 14, 9, 5, 7)), 'WB-20261214-090507');
    assert.equal(isValidBatchNo('WB-20261214-090507'), true);
    assert.equal(isValidBatchNo('   '), false);
    assert.equal(isValidBatchNo('bad\nbatch'), false);
    assert.equal(isValidBatchNo('x'.repeat(101)), false);
  });
  it('parseScopeParams locks entry scope from case, cases and scenario params', () => {
    const cases = [{ id: 'a' }, { id: 'b' }, { id: 'c' }];
    const scenarios = [{ id: 's1' }, { id: 's2' }];
    assert.deepEqual(parseScopeParams(new URLSearchParams('case=a'), cases, scenarios), { caseIds: ['a'], scenarioIds: [] });
    assert.deepEqual(parseScopeParams(new URLSearchParams('cases=b,a,missing,b'), cases, scenarios), {
      caseIds: ['b', 'a'],
      scenarioIds: [],
    });
    assert.deepEqual(parseScopeParams(new URLSearchParams('scenario=s2&cases=c'), cases, scenarios), {
      caseIds: ['c'],
      scenarioIds: ['s2'],
    });
    assert.deepEqual(parseScopeParams(new URLSearchParams('case=missing&scenario=missing'), cases, scenarios), {
      caseIds: [],
      scenarioIds: [],
    });
    assert.deepEqual(parseScopeParams(new URLSearchParams(), cases, scenarios), { caseIds: [], scenarioIds: [] });
  });
  it('nextHitIndex cycles keyboard selection across search hits', () => {
    assert.equal(nextHitIndex('ArrowDown', -1, 3), 0);
    assert.equal(nextHitIndex('ArrowDown', 2, 3), 0);
    assert.equal(nextHitIndex('ArrowUp', -1, 3), 2);
    assert.equal(nextHitIndex('ArrowUp', 0, 3), 2);
    assert.equal(nextHitIndex('ArrowDown', 0, 0), -1);
    assert.equal(nextHitIndex('ArrowUp', 0, 0), -1);
  });
  it('entityLabel names entities for toast feedback', () => {
    assert.equal(entityLabel('cases'), '用例');
    assert.equal(entityLabel('environments'), '环境');
    assert.equal(entityLabel('widgets'), 'widgets');
  });
  it('canGoBack only trusts router history entries inside the app', () => {
    assert.equal(canGoBack(0), false);
    assert.equal(canGoBack(2), true);
    assert.equal(canGoBack(undefined), false);
    assert.equal(canGoBack('3'), false);
  });
});

describe('presentation labels and diff rendering', () => {
  it('automationLabel names executors consistently in Chinese UI', () => {
    assert.equal(automationLabel('http'), 'HTTP');
    assert.equal(automationLabel('browser'), '浏览器');
    assert.equal(automationLabel('postman'), 'Postman');
    assert.equal(automationLabel('manual'), '手动');
    assert.equal(automationLabel('unknown'), 'unknown');
  });
  it('assertionLabel translates executor assertion names', () => {
    assert.equal(assertionLabel('status'), '状态码');
    assert.equal(assertionLabel('json'), 'JSON 字段');
    assert.equal(assertionLabel('contains'), '内容包含');
    assert.equal(assertionLabel('自定义断言'), '自定义断言');
    assert.equal(assertionLabel('json: code'), 'JSON 字段: code');
    assert.equal(assertionLabel('json≠: code'), 'JSON 字段≠: code');
  });
  it('validateCase accepts json ne and rejects op on other types', () => {
    const base = { title: 'API', systemId: 's', automation: 'http', request: { url: '/health', timeout: 10 } };
    assert.deepEqual(validateCase({ ...base, assertions: [{ type: 'json', path: 'code', expected: 0, op: 'ne' }] }), []);
    assert.ok(validateCase({ ...base, assertions: [{ type: 'status', expected: 200, op: 'ne' }] })
      .some(e => e.includes('只有 JSON 断言支持 ne')));
    assert.ok(validateCase({ ...base, assertions: [{ type: 'json', path: 'code', expected: 0, op: 'gt' }] })
      .some(e => e.includes('op 仅支持 eq / ne')));
    assert.deepEqual(validateCase({ ...base, assertions: [{ type: 'duration', expected: [4500, 15000] }] }), []);
    assert.ok(validateCase({ ...base, assertions: [{ type: 'duration', expected: [2000, 1000] }] })
      .some(e => e.includes('耗时断言')));
  });
  it('displayResultError localizes executor messages without touching user text', () => {
    assert.equal(
      displayResultError('Manual, UNIT, or unconfigured automation cannot execute'),
      '手动 / UNIT / 未配置执行方式的用例不参与自动执行，需人工处理。',
    );
    assert.equal(displayResultError('Expected 503; received 200'), '期望 503，实际 200');
    assert.equal(displayResultError('连接被拒绝'), '连接被拒绝');
    assert.equal(displayResultError(''), '');
  });
  it('resultHint localizes the first failure reason', () => {
    assert.equal(
      resultHint({ status: 'failed', assertions: [{ name: 'status', passed: false, error: 'Expected 503; received 200' }] }),
      '状态码：期望 503，实际 200',
    );
  });
  it('isDiff detects unified diffs only', () => {
    assert.equal(isDiff('diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new'), true);
    assert.equal(isDiff('--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-old\n+new'), true);
    assert.equal(isDiff('{"a":1}'), false);
    assert.equal(isDiff('- just a list item'), false);
  });
  it('diffLineKind classifies each unified diff line', () => {
    assert.equal(diffLineKind('diff --git a/a.py b/a.py'), 'file');
    assert.equal(diffLineKind('--- a/a.py'), 'file');
    assert.equal(diffLineKind('+++ b/a.py'), 'file');
    assert.equal(diffLineKind('@@ -1 +1 @@'), 'hunk');
    assert.equal(diffLineKind('+new'), 'add');
    assert.equal(diffLineKind('-old'), 'del');
    assert.equal(diffLineKind(' context'), '');
  });
});

describe('environment binding to systems', () => {
  const cases = [
    { id: 'c1', systemId: 's1' },
    { id: 'c2', systemId: 's2' },
    { id: 'c3', systemId: 's1' },
  ];
  const scenarios = [
    { id: 'sc1', systemId: undefined, steps: [{ caseId: 'c2' }] },
    { id: 'sc2', systemId: 's3', steps: [{ caseId: 'c1' }] },
  ];
  it('runSystemIds unions selected cases, scenario steps and explicit scenario systems', () => {
    assert.deepEqual(runSystemIds(cases, scenarios, ['c1'], ['sc1']), ['s1', 's2']);
    assert.deepEqual(runSystemIds(cases, scenarios, [], ['sc2']), ['s1', 's3']);
    assert.deepEqual(runSystemIds(cases, scenarios, [], []), []);
  });
  it('environmentsForRun keeps shared environments and scope systems only', () => {
    const environments = [{ id: 'e1', systemId: 's1' }, { id: 'e2', systemId: 's2' }, { id: 'e3' }, { id: 'e4', systemId: null }];
    assert.deepEqual(
      environmentsForRun(environments, ['s1']).map((e) => e.id),
      ['e1', 'e3', 'e4'],
    );
    assert.deepEqual(
      environmentsForRun(environments, []).map((e) => e.id),
      ['e1', 'e2', 'e3', 'e4'],
    );
  });
});

describe('coverage rollup', () => {
  const base = {
    systems: [
      { id: 's1', name: '订单' },
      { id: 's2', name: '支付' },
    ],
    domains: [
      { id: 'd1', name: '核心域', systemId: 's1' },
      { id: 'd2', name: '核心域', systemId: 's2' },
    ],
    modules: [
      { id: 'm1', name: '下单', systemId: 's1', domainId: 'd1', paths: [], dependencies: [] },
      { id: 'm2', name: '取消', systemId: 's1', domainId: 'd1', paths: [], dependencies: [] },
      { id: 'm3', name: '退款', systemId: 's2', domainId: 'd2', paths: [], dependencies: [] },
    ],
    cases: [
      { id: 'c1', systemId: 's1', moduleId: 'm1', type: 'API', automation: 'http' },
      { id: 'c2', systemId: 's1', moduleId: 'm1', type: 'MANUAL', automation: 'manual' },
      { id: 'c3', systemId: 's1', moduleId: 'm2', type: 'API', automation: 'http' },
      { id: 'c4', systemId: 's1', type: 'API', automation: 'http' },
      { id: 'c5', systemId: 's2', moduleId: 'm3', type: 'API', automation: 'http' },
    ],
    scenarios: [{ id: 'sc1', steps: [{ caseId: 'c1' }, { caseId: 'c5' }] }],
    stats: {
      m1: { runs: 3, passed: 2, failed: 1, lastRunAt: '2026-11-18T00:00:00+00:00', lastStatus: 'failed' },
      m3: { runs: 1, passed: 1, failed: 0, lastRunAt: '2026-11-18T00:00:00+00:00', lastStatus: 'passed' },
    } as Record<string, { runs: number; passed: number; failed: number; lastRunAt: string | null; lastStatus: string | null }>,
  };
  it('counts branch cases, executable subset, composing scenarios and merges run stats', async () => {
    const { coverageRollup } = await import('./domain.ts');
    const rows = coverageRollup(base).capabilities;
    const m1 = rows.find((r) => r.capability.id === 'm1')!;
    assert.equal(m1.caseCount, 2);
    assert.equal(m1.executableCount, 1);
    assert.equal(m1.scenarioCount, 1);
    assert.equal(m1.runs, 3);
    assert.equal(m1.passed, 2);
    assert.equal(m1.failed, 1);
    assert.equal(m1.lastStatus, 'failed');
    const m2 = rows.find((r) => r.capability.id === 'm2')!;
    assert.equal(m2.caseCount, 1);
    assert.equal(m2.scenarioCount, 0);
    assert.equal(m2.runs, 0);
    assert.equal(m2.lastStatus, null);
  });
  it('rolls coverage up to domains and systems with unassigned case gaps', async () => {
    const { coverageRollup } = await import('./domain.ts');
    const { domains, systems } = coverageRollup(base);
    const d1 = domains.find((d) => d.id === 'd1')!;
    assert.equal(d1.capCount, 2);
    assert.equal(d1.assetCovered, 2);
    assert.equal(d1.executed, 1);
    assert.equal(d1.verified, 0);
    assert.equal(d1.runs, 3);
    assert.equal(d1.failed, 1);
    const s1 = systems.find((s) => s.id === 's1')!;
    assert.equal(s1.capCount, 2);
    assert.equal(s1.executed, 1);
    assert.equal(s1.verified, 0);
    assert.equal(s1.unassignedCases, 1);
    const s2 = systems.find((s) => s.id === 's2')!;
    assert.equal(s2.verified, 1);
    assert.equal(s2.unassignedCases, 0);
  });
});

describe('referencedVariables', () => {
  it('collects deduped sorted variable names from nested structures and skips baseUrl', async () => {
    const { referencedVariables } = await import('./domain.ts');
    const value = {
      url: '{{baseUrl}}/orders/{{ orderId }}',
      headers: { Authorization: 'Bearer {{token}}' },
      body: '{"id": "{{orderId}}"}',
      steps: [{ selector: '#{{field}}', value: '{{token}}' }],
      assertions: [{ type: 'json', path: 'data.id', expected: '{{orderId}}' }],
    };
    assert.deepEqual(referencedVariables(value), ['field', 'orderId', 'token']);
  });
  it('returns empty for plain values and non-objects', async () => {
    const { referencedVariables } = await import('./domain.ts');
    assert.deepEqual(referencedVariables('no variables here'), []);
    assert.deepEqual(referencedVariables(null), []);
    assert.deepEqual(referencedVariables(undefined), []);
    assert.deepEqual(referencedVariables(42), []);
  });
});

describe('variableSources', () => {
  const cases = [
    { title: '创建订单', extract: [{ name: 'orderId' }] },
    { title: '登录', extract: [{ name: 'token' }] },
    { title: '纯查询' },
  ];
  const scenarios = [{ name: '下单链路', steps: [{ extract: [{ name: 'orderId' }] }, {}] }, { name: '空场景' }];
  it('finds case extracts and scenario step extracts', async () => {
    const { variableSources } = await import('./domain.ts');
    assert.deepEqual(variableSources('orderId', cases, scenarios), ['用例「创建订单」', '场景「下单链路」的步骤']);
    assert.deepEqual(variableSources('token', cases, scenarios), ['用例「登录」']);
  });
  it('returns empty when nothing extracts the variable', async () => {
    const { variableSources } = await import('./domain.ts');
    assert.deepEqual(variableSources('missing', cases, scenarios), []);
    assert.deepEqual(variableSources('orderId', [], []), []);
    assert.deepEqual(variableSources('orderId', cases), ['用例「创建订单」']);
  });
});

describe('isDynamicVariable', () => {
  it('recognizes built-in generators and keeps them in referenced variables', async () => {
    const { isDynamicVariable, referencedVariables } = await import('./domain.ts');
    assert.equal(isDynamicVariable('$timestamp'), true);
    assert.equal(isDynamicVariable('$randomString(16)'), true);
    assert.equal(isDynamicVariable('$sha256(signSrc)'), true);
    assert.equal(isDynamicVariable('token'), false);
    assert.deepEqual(referencedVariables({ url: '/orders?ts={{$timestamp}}', body: '{{ $uuid }}' }), ['$timestamp', '$uuid']);
  });
});

describe('variableSuggestions', () => {
  const data = {
    cases: [
      { title: '创建订单', extract: [{ name: 'orderId' }] },
      { title: '登录', extract: [{ name: 'token' }, { name: 'orderId' }] },
    ],
    scenarios: [{ name: '下单链路', steps: [{ extract: [{ name: 'payId' }] }, {}] }],
    environments: [
      { name: '交易联调', systemId: 'sys-1', variables: { region: 'cn' }, secretKeys: ['token'] },
      { name: '共享', variables: { trace: 'on' } },
      { name: '别的系统', systemId: 'sys-2', variables: { other: 'x' } },
    ] as { name: string; systemId?: string | null; variables?: Record<string, string>; secretKeys?: string[] }[],
  };
  it('lists dynamic built-ins first, then deduped extracts and matching environment keys', async () => {
    const { variableSuggestions } = await import('./domain.ts');
    const list = variableSuggestions(data, 'sys-1');
    assert.deepEqual(
      list.slice(0, 5).map((s) => s.name),
      ['$timestamp', '$isoTimestamp', '$uuid', '$randomString(8)', '$sha256(signSrc)'],
    );
    assert.deepEqual(
      list.slice(5).map((s) => s.name),
      ['orderId', 'token', 'payId', 'region', 'trace'],
    );
    assert.equal(list.find((s) => s.name === 'orderId')?.hint, '由用例「创建订单」提取');
    assert.equal(list.find((s) => s.name === 'token')?.kind, 'extract');
    assert.equal(list.find((s) => s.name === 'region')?.hint, '环境「交易联调」变量');
    assert.equal(list.find((s) => s.name === 'trace')?.hint, '环境「共享」变量');
  });
  it('excludes self-extracted names and keeps secret names without values', async () => {
    const { variableSuggestions } = await import('./domain.ts');
    const list = variableSuggestions(data, 'sys-1', ['orderId']);
    assert.equal(
      list.some((s) => s.name === 'orderId'),
      false,
    );
    const shared = variableSuggestions({ cases: [], scenarios: [], environments: [{ name: '共享', secretKeys: ['apikey'] }] }, '');
    assert.deepEqual(
      shared.slice(5).map((s) => s.name),
      ['apikey'],
    );
    assert.equal(shared.find((s) => s.name === 'apikey')?.hint.includes('密钥'), true);
  });
});

describe('结构化行编辑的宽松解析', () => {
  it('keeps legacy object arrays editable as rows', () => {
    assert.deepEqual(parseRows('[{"name":"orderId","path":"data.id"}]'), [{ name: 'orderId', path: 'data.id' }]);
    assert.deepEqual(parseRows('[]'), []);
  });
  it('returns null for malformed or non-row JSON so the raw editor stays usable', () => {
    assert.equal(parseRows('{'), null);
    assert.equal(parseRows('{"name":"orderId"}'), null);
    assert.equal(parseRows('[1,2]'), null);
    assert.equal(parseRows('["orderId"]'), null);
    assert.equal(parseRows('null'), null);
  });
  it('parses string maps and rejects non-string values without coercing them', () => {
    assert.deepEqual(parseMapRows('{"Authorization":"Bearer t"}'), [['Authorization', 'Bearer t']]);
    assert.deepEqual(parseMapRows('{}'), []);
    assert.equal(parseMapRows('{"token":123}'), null);
    assert.equal(parseMapRows('{"nested":{"a":"b"}}'), null);
    assert.equal(parseMapRows('[]'), null);
    assert.equal(parseMapRows('{'), null);
  });
});

describe('assertion suggestion notice', () => {
  const payload = {
    caseId: 'c1',
    runId: 'run-9',
    runName: '任务 run-9',
    executedAt: '2026-12-20T12:00:00+00:00',
    responseStatus: 200,
    businessCode: 40000 as unknown,
    suggestions: [
      { type: 'status' as const, expected: 200, op: 'eq' as const, source: 'run:run-9' },
      { type: 'json' as const, path: 'code', expected: 40000, op: 'eq' as const, source: 'run:run-9' },
    ],
    note: '',
  };
  it('names the source run, the observed values and the confirmation duty', () => {
    const text = assertionSuggestionNotice(payload);
    assert.match(text, /任务 run-9/);
    assert.match(text, /2 条断言建议/);
    assert.match(text, /状态码 200/);
    assert.match(text, /业务码 40000/);
    assert.match(text, /run:run-9/);
    assert.match(text, /当前行为而非确认契约/);
    assert.match(text, /断言待校验/);
  });
  it('keeps business code 0 and omits the code segment when absent', () => {
    assert.match(assertionSuggestionNotice({ ...payload, businessCode: 0 }), /业务码 0/);
    const plain = assertionSuggestionNotice({ ...payload, businessCode: null, suggestions: payload.suggestions.slice(0, 1) });
    assert.doesNotMatch(plain, /业务码/);
    assert.match(plain, /1 条断言建议/);
  });
  it('validateCase accepts suggested assertions carrying a source marker', () => {
    const errors = validateCase({
      title: '对账',
      systemId: 's1',
      type: 'API',
      automation: 'http',
      request: { method: 'GET', url: '/check', headers: {}, body: '', timeout: 30 },
      assertions: payload.suggestions,
    });
    assert.deepEqual(errors, []);
  });
});

describe('batch calibration helpers', () => {
  const item = {
    id: 'c1',
    title: '创建订单',
    systemId: 's1',
    moduleId: 'm1',
    type: 'API' as const,
    priority: 'P1' as const,
    tags: ['断言待校验', 'smoke', ' Skeleton '],
    steps: '下单',
    expected: '200',
    automation: 'http' as const,
    request: { method: 'POST', url: '/orders', headers: {}, body: '{}', timeout: 30 },
    assertions: [{ type: 'status' as const, expected: 200 }],
    extract: [],
    browserSteps: [],
  };
  const suggestions = [
    { type: 'status' as const, expected: 200, op: 'eq' as const, source: 'run:r1' },
    { type: 'json' as const, path: 'code', expected: 0, op: 'eq' as const, source: 'run:r1' },
  ];
  it('strips every skeleton marker variant but keeps other tags in order', () => {
    assert.deepEqual(withoutSkeletonTags(['断言待校验', 'smoke', ' Skeleton ', 'ASSERTIONS-PENDING', '骨架用例', 'P0']), [
      'smoke',
      'P0',
    ]);
    assert.deepEqual(withoutSkeletonTags(['smoke']), ['smoke']);
    assert.deepEqual(withoutSkeletonTags([]), []);
  });
  it('builds the write-back payload: suggested assertions, cleaned tags, no id, other fields intact', () => {
    const payload = calibrationPayload(item, suggestions);
    assert.deepEqual(payload.assertions, suggestions);
    assert.deepEqual(payload.tags, ['smoke']);
    assert.equal('id' in payload, false);
    assert.equal(payload.title, item.title);
    assert.equal(payload.moduleId, 'm1');
    assert.deepEqual(payload.request, item.request);
    assert.equal(payload.steps, '下单');
    // 原用例对象不被就地修改，撤销快照才可信。
    assert.deepEqual(item.tags, ['断言待校验', 'smoke', ' Skeleton ']);
    assert.equal(item.assertions.length, 1);
  });
  it('summarizes the suggestion source and scale, omitting absent business code', () => {
    const text = suggestionBrief({
      caseId: 'c1',
      runId: 'r1',
      runName: ' nightly ',
      executedAt: '2026-12-30T00:00:00+00:00',
      responseStatus: 200,
      businessCode: 0,
      suggestions,
      note: '',
    });
    assert.match(text, /状态码 200/);
    assert.match(text, /业务码 0/);
    assert.match(text, /2 条断言/);
    assert.match(text, /nightly/);
    const plain = suggestionBrief({
      caseId: 'c1',
      runId: 'r1',
      runName: '',
      executedAt: '',
      responseStatus: 503,
      businessCode: null,
      suggestions: suggestions.slice(0, 1),
      note: '',
    });
    assert.doesNotMatch(plain, /业务码/);
    assert.match(plain, /r1/);
  });
  it('renders assertion chips with path and operator', () => {
    assert.equal(assertionBrief(suggestions[0]), 'status = 200');
    assert.equal(assertionBrief(suggestions[1]), 'json code = 0');
    assert.equal(assertionBrief({ type: 'json', path: 'code', expected: 40000, op: 'ne' }), 'json code ≠ 40000');
  });
});

describe('calibration undo persistence', () => {
  const applied = [
    {
      id: 'c1',
      title: '创建订单',
      assertions: [{ type: 'status' as const, expected: 200 }],
      tags: ['断言待校验', 'smoke'],
      afterAssertions: suggestionsFixture(),
      afterTags: ['smoke'],
      runId: 'r1',
    },
    {
      id: 'c2',
      title: '查询订单',
      assertions: [{ type: 'status' as const, expected: 200 }],
      tags: ['断言待校验'],
      afterAssertions: suggestionsFixture(),
      afterTags: [],
    },
  ];
  function suggestionsFixture() {
    return [
      { type: 'status' as const, expected: 200, op: 'eq' as const, source: 'run:r1' },
      { type: 'json' as const, path: 'code', expected: 0, op: 'eq' as const, source: 'run:r1' },
    ];
  }
  it('maps applied entries to before/after snapshots, keeping runId only when present', () => {
    const payload = calibrationBatchPayload(applied);
    assert.equal(payload.items.length, 2);
    assert.deepEqual(payload.items[0], {
      caseId: 'c1',
      title: '创建订单',
      runId: 'r1',
      before: { assertions: [{ type: 'status', expected: 200 }], tags: ['断言待校验', 'smoke'] },
      after: { assertions: suggestionsFixture(), tags: ['smoke'] },
    });
    assert.equal('runId' in payload.items[1], false);
    assert.deepEqual(payload.items[1].before.tags, ['断言待校验']);
    assert.deepEqual(payload.items[1].after.tags, []);
  });
  it('summarizes the latest batch with scale, relative time and operator', () => {
    const batch: CalibrationBatch = {
      id: 'b1',
      createdAt: '2026-12-30T00:00:00+00:00',
      operator: '测试员',
      status: 'active',
      items: calibrationBatchPayload(applied).items,
    };
    const now = Date.parse('2026-12-30T00:10:00+00:00');
    assert.equal(calibrationBatchBrief(batch, now), '最近批量校准：2 条用例 · 10 分钟前 · 测试员');
    assert.equal(calibrationBatchBrief({ ...batch, createdAt: '' }, now), '最近批量校准：2 条用例 · — · 测试员');
  });
  it('reports undo outcome, naming skipped count only when some were skipped', () => {
    assert.equal(undoOutcomeText(2, []), '已撤销本次批量校准，断言与标签恢复原样');
    assert.equal(
      undoOutcomeText(1, [{ title: '创建订单' }, { title: '查询订单' }]),
      '撤销完成：恢复 1 条，2 条跳过（原因见下）',
    );
  });
});

describe('schema-aware assertion operators', () => {
  const base = { title: 'API', systemId: 's', automation: 'http', request: { url: '/health', timeout: 10 } };
  it('accepts exists / type / in / gte / lte / matches and rejects malformed expectations', () => {
    const ok = [
      { type: 'json', path: 'data.id', op: 'exists', expected: true },
      { type: 'json', path: 'data.amount', op: 'type', expected: 'integer' },
      { type: 'json', path: 'data.status', op: 'in', expected: ['PAID', 'PENDING'] },
      { type: 'json', path: 'data.amount', op: 'gte', expected: 0 },
      { type: 'json', path: 'data.amount', op: 'lte', expected: 100000 },
      { type: 'json', path: 'data.orderId', op: 'matches', expected: '^ord-\\d+$' },
    ];
    assert.deepEqual(validateCase({ ...base, assertions: ok }), []);
    const bad: [unknown, string][] = [
      [{ type: 'json', path: 'a', op: 'exists', expected: 'yes' }, 'exists 断言的 expected 必须是 true 或 false。'],
      [{ type: 'json', path: 'a', op: 'type', expected: 'date' }, 'type 断言的 expected 必须是'],
      [{ type: 'json', path: 'a', op: 'in', expected: [] }, 'in 断言的 expected 必须是 1-50'],
      [{ type: 'json', path: 'a', op: 'gte', expected: '0' }, 'gte 断言的 expected 必须是数字'],
      [{ type: 'json', path: 'a', op: 'lte', expected: null }, 'lte 断言的 expected 必须是数字'],
      [{ type: 'json', path: 'a', op: 'matches', expected: '(' }, 'matches 断言的 expected 必须是有效的正则表达式'],
      [{ type: 'status', expected: 200, op: 'exists' }, '只有 JSON 断言支持 ne'],
    ];
    for (const [assertion, fragment] of bad) {
      // assertion 为非法断言样本，fragment 为期望错误片段。
      const errors = validateCase({ ...base, assertions: [assertion] });
      assert.ok(errors.some((e) => e.includes(fragment)), `${JSON.stringify(assertion)} => ${errors}`);
    }
  });
  it('renders readable assertion briefs for the new operators', () => {
    assert.equal(assertionBrief({ type: 'json', path: 'data.id', op: 'exists', expected: true }), 'json data.id 存在');
    assert.equal(assertionBrief({ type: 'json', path: 'data.id', op: 'exists', expected: false }), 'json data.id 缺失');
    assert.equal(assertionBrief({ type: 'json', path: 'data.amount', op: 'type', expected: 'integer' }), 'json data.amount 类型 integer');
    assert.equal(assertionBrief({ type: 'json', path: 'data.status', op: 'in', expected: ['PAID'] }), 'json data.status ∈ ["PAID"]');
    assert.equal(assertionBrief({ type: 'json', path: 'data.amount', op: 'gte', expected: 0 }), 'json data.amount ≥ 0');
    assert.equal(assertionBrief({ type: 'json', path: 'data.amount', op: 'lte', expected: 9 }), 'json data.amount ≤ 9');
    assert.equal(assertionBrief({ type: 'json', path: 'data.orderId', op: 'matches', expected: '^ord' }), 'json data.orderId 匹配 /^ord/');
    assert.equal(assertionLabel('json存在: data.id'), 'JSON 字段存在: data.id');
    assert.equal(assertionLabel('json类型: data.amount'), 'JSON 字段类型: data.amount');
    assert.equal(assertionLabel('json≥: data.amount'), 'JSON 字段下界: data.amount');
    assert.equal(assertionLabel('json匹配: data.orderId'), 'JSON 字段格式: data.orderId');
  });
  it('explains each suggestion reason through groups and summarizes schema evidence', () => {
    const payload = {
      caseId: 'c1', runId: 'r1', runName: '夜间回归', executedAt: '', responseStatus: 200, businessCode: 0,
      samples: 3, schemaSource: 'observed' as const,
      suggestions: [
        { type: 'status' as const, expected: 200, op: 'eq' as const, source: 'run:r1' },
        { type: 'json' as const, path: 'code', expected: 0, op: 'eq' as const, source: 'run:r1' },
        { type: 'json' as const, path: 'data.id', op: 'exists' as const, expected: true, source: 'run:r1' },
      ],
      groups: [
        { key: 'required' as const, label: '必填字段', items: [{ index: 2, reason: '最近 3 次响应均返回该字段且不为 null' }] },
      ],
      note: '',
    };
    assert.equal(suggestionReason(payload, 2), '最近 3 次响应均返回该字段且不为 null');
    assert.equal(suggestionReason(payload, 0), '');
    assert.match(suggestionBrief(payload), /3 条断言 · 必填字段 1 · 来自「夜间回归」/);
    const notice = assertionSuggestionNotice(payload);
    assert.match(notice, /最近 3 次响应/);
    assert.match(notice, /分组：必填字段 1/);
  });
});

describe('calibration history review', () => {
  const batch: CalibrationBatch = {
    id: 'b1',
    createdAt: '2026-12-30T01:00:00+00:00',
    operator: '本机用户',
    status: 'active',
    items: [
      {
        caseId: 'c1',
        title: '创建订单',
        runId: 'r1',
        before: { assertions: [{ type: 'status', expected: 200 }, { type: 'contains', expected: '"id"' }], tags: ['断言待校验', 'smoke'] },
        after: {
          assertions: [
            { type: 'status', expected: 200, op: 'eq', source: 'run:r1' },
            { type: 'json', path: 'data.id', op: 'exists', expected: true, source: 'run:r1' },
            { type: 'json', path: 'data.id', op: 'type', expected: 'string', source: 'run:r1' },
          ],
          tags: ['smoke'],
        },
      },
    ],
  };
  it('diffs assertions by content and lists skeleton tags that were removed', () => {
    const diff = calibrationItemDiff(batch.items[0]);
    // status 200 与 status 200 op=eq 语义一致（忽略 op 默认值与 source 标记），计为保留。
    assert.equal(diff.kept, 1);
    assert.deepEqual(diff.removed.map((a) => a.type), ['contains']);
    assert.deepEqual(diff.added.map((a) => a.op), ['exists', 'type']);
    assert.deepEqual(diff.tagsRemoved, ['断言待校验']);
    assert.deepEqual(diff.tagsAdded, []);
    // 前后完全一致的断言计为保留，不重复出现在新增/移除里。
    const same = calibrationItemDiff({
      ...batch.items[0],
      after: { assertions: [{ type: 'status', expected: 200 }, { type: 'json', path: 'data.id', op: 'exists', expected: true }], tags: [] },
    });
    assert.equal(same.kept, 1);
    assert.equal(same.added.length, 1);
    assert.equal(same.removed.length, 1);
    assert.equal(same.added[0].op, 'exists');
    assert.equal(same.removed[0].type, 'contains');
  });
  it('labels batch status and metadata including undone time', () => {
    assert.equal(calibrationStatusLabel(batch), '已生效');
    assert.match(calibrationRecordMeta(batch), /1 条用例 · 本机用户/);
    const undone: CalibrationBatch = {
      ...batch,
      status: 'undone',
      undoneAt: '2026-12-30T02:00:00+00:00',
      undoSummary: { restored: 1, skipped: [] },
    };
    assert.equal(calibrationStatusLabel(undone), '已撤销');
    assert.match(calibrationRecordMeta(undone), /撤销于/);
  });
});

describe('plain failure summary and repro command', () => {
  it('translates every assertion operator failure into plain language', () => {
    assert.match(plainAssertionFailure({ name: 'status', passed: false, expected: 200, actual: 500, message: '期望 200，实际 500' }), /HTTP 状态码不符：期望 200，实际 500/);
    assert.match(plainAssertionFailure({ name: 'json: data.status', passed: false, expected: 'PAID', actual: 'FAILED' }), /字段 data\.status 的值不符：期望 PAID，实际 FAILED/);
    assert.match(plainAssertionFailure({ name: 'json≠: code', passed: false, expected: 0, actual: 0 }), /字段 code 不应等于 0/);
    assert.match(plainAssertionFailure({ name: 'json存在: data.payUrl', passed: false, expected: true, actual: null }), /缺少字段 data\.payUrl/);
    assert.match(plainAssertionFailure({ name: 'json存在: data.extra', passed: false, expected: false, actual: 'x' }), /不应出现/);
    assert.match(plainAssertionFailure({ name: 'json类型: data.amount', passed: false, expected: 'integer', actual: '12' }), /类型不符：期望整数，实际字符串（12）/);
    assert.match(plainAssertionFailure({ name: 'json∈: data.status', passed: false, expected: ['PAID', 'PENDING'], actual: 'CLOSED' }), /不在预期集合/);
    assert.match(plainAssertionFailure({ name: 'json≥: data.amount', passed: false, expected: 0, actual: -1 }), /低于下界：期望 ≥ 0，实际 -1/);
    assert.match(plainAssertionFailure({ name: 'json≤: data.amount', passed: false, expected: 100, actual: 120 }), /高于上界：期望 ≤ 100，实际 120/);
    assert.match(plainAssertionFailure({ name: 'json匹配: data.orderId', passed: false, expected: '^ord-\\d+$', actual: 'x1' }), /格式不符/);
    assert.match(plainAssertionFailure({ name: 'contains', passed: false, expected: '"id"', actual: '{}' }), /响应内容缺少关键文本 "id"/);
    assert.match(plainAssertionFailure({ name: 'duration', passed: false, expected: [0, 500], actual: 1200 }), /耗时超出范围/);
    assert.match(plainAssertionFailure({ name: '默认断言：HTTP 状态码为 2xx', passed: false, expected: '2xx', actual: 503 }), /HTTP 状态码 503 不在 2xx 成功范围/);
    assert.equal(plainAssertionFailure({ name: '自定义断言', passed: false, message: 'boom' }), 'boom');
  });
  it('summarizes failed assertions first and falls back to executor errors', () => {
    const result = {
      status: 'failed',
      assertions: [
        { name: 'status', passed: true, expected: 200, actual: 200 },
        { name: 'json存在: data.payUrl', passed: false, expected: true, actual: null },
        { name: 'json类型: data.amount', passed: false, expected: 'integer', actual: '12' },
        { name: 'json≥: data.amount', passed: false, expected: 0, actual: -1 },
      ],
    };
    const text = plainFailureSummary(result);
    assert.match(text, /缺少字段 data\.payUrl.*；.*类型不符/);
    assert.match(text, /等 3 项断言未通过/);
    assert.equal(plainFailureSummary({ status: 'error', error: '连接超时' }), '连接超时');
    assert.equal(plainFailureSummary({ status: 'failed', assertions: [] }), '');
  });
  it('builds reproducible radarctl commands for cases and scenarios', () => {
    const run = { id: 'abcdef1234567890', environmentId: 'env-1' };
    assert.equal(reproRunCommand(run, { caseId: 'c1' }), 'bin/radarctl run --case c1 --env env-1 --batch REPRO-abcdef12');
    assert.equal(reproRunCommand(run, { scenarioId: 's1', caseId: 'c1' }), 'bin/radarctl run --scenario s1 --env env-1 --batch REPRO-abcdef12');
    assert.equal(reproRunCommand({ id: 'r2' }, { caseId: 'c1' }), 'bin/radarctl run --case c1 --batch REPRO-r2');
    assert.equal(reproRunCommand(run, {}), '');
  });
  it('attaches plain summary and repro command to triage items when run context is given', () => {
    const triage = triageFailures(
      [
        {
          id: 'r1', caseId: 'c1', name: '创建订单', status: 'failed', durationMs: 5, logs: [],
          assertions: [{ name: 'json类型: data.amount', passed: false, expected: 'integer', actual: '12' }],
        },
      ],
      { id: 'run-9', environmentId: 'env-7' },
    );
    assert.match(triage.business[0].plain || '', /字段 data\.amount 类型不符/);
    assert.equal(triage.business[0].repro, 'bin/radarctl run --case c1 --env env-7 --batch REPRO-run-9');
  });
});

describe('metrics: trend, calibration progress and flaky leaderboard', () => {
  const point = (date: string, total: number, passed: number) => ({
    date, total, passed, failed: Math.max(0, total - passed), error: 0, blocked: 0,
    passRate: total ? Math.round((passed / total) * 10000) / 10000 : null, calibratedInWindow: 0,
  });
  it('summarizes calibration progress with percent and pending count', () => {
    assert.equal(calibrationProgressText({ total: 10, skeleton: 3, calibrated: 7, progress: 0.7, batches: 1, batchesInWindow: 1, calibratedInWindow: 5 }),
      '已校准 7 / 10 条用例（70%），待校准 3 条');
    assert.equal(calibrationProgressText({ total: 0, skeleton: 0, calibrated: 0, progress: null, batches: 0, batchesInWindow: 0, calibratedInWindow: 0 }),
      '用例库为空，暂无校准进度');
  });
  it('aggregates window pass rate over days with executions only', () => {
    const stats = trendWindowStats([point('2026-12-28', 3, 2), point('2026-12-29', 0, 0), point('2026-12-30', 1, 1)]);
    assert.equal(stats.activeDays, 2);
    assert.equal(stats.total, 4);
    assert.equal(stats.passed, 3);
    assert.equal(stats.failed, 1);
    assert.equal(stats.passRate, 0.75);
    assert.equal(trendWindowStats([point('2026-12-30', 0, 0)]).passRate, null);
  });
  it('explains overdue skeleton calibration with owner accountability', () => {
    const base = {
      staleDays: 14, total: 5, skeletonTotal: 3, calibratedTotal: 2, calibrationProgress: 0.4,
      overdueCount: 2, maxOverdueDays: 30, ownerless: 3,
      overdue: [
        { caseId: 'c1', title: '下单', owner: '张三', systemId: 's', ageDays: 30, createdAt: '' },
        { caseId: 'c2', title: '退款', owner: '', systemId: 's', ageDays: 20, createdAt: '' },
      ],
    };
    const text = overdueCalibrationNotice(base);
    assert.match(text, /2 条骨架用例超过 14 天未校准/);
    assert.match(text, /最久 30 天/);
    assert.match(text, /其中 1 条未指定责任人/);
    assert.equal(overdueCalibrationNotice({ ...base, overdueCount: 0 }), '');
    assert.doesNotMatch(
      overdueCalibrationNotice({ ...base, overdue: [{ ...base.overdue[0], owner: '张三' }, { ...base.overdue[0], owner: '李四' }] }),
      /未指定责任人/,
    );
  });
  it('ranks flaky cases first, then flips and low pass rate, skipping single executions', () => {
    const stat = (over: Partial<Record<string, unknown>>) => ({
      executions: 4, passed: 3, failed: 1, passRate: 0.75, flips: 0, flaky: false,
      recent: [], lastStatus: 'passed', lastRunId: 'r', ...over,
    });
    const board = flakyLeaderboard(
      {
        once: stat({ executions: 1, flips: 0 }),
        stable: stat({ flips: 0 }),
        flaky1: stat({ flips: 2, flaky: true, passRate: 0.5 }),
        flaky2: stat({ flips: 3, flaky: true, passRate: 0.25 }),
        wobbly: stat({ flips: 1, passRate: 0.6 }),
      } as never,
      3,
    );
    assert.deepEqual(board.map((item) => item.caseId), ['flaky2', 'flaky1', 'wobbly']);
    assert.equal(flakyLeaderboard({} as never).length, 0);
  });
  it('includes single-execution retry-pass cases and ranks by combined instability signals', () => {
    const stat = (over: Partial<Record<string, unknown>>) => ({
      executions: 4, passed: 3, failed: 1, passRate: 0.75, flips: 0, flaky: false,
      recent: [], lastStatus: 'passed', lastRunId: 'r', ...over,
    });
    const board = flakyLeaderboard(
      {
        // 只执行过一次但靠重试才通过：旧口径被挡在榜外，新口径必须进榜且排最前。
        retriedOnce: stat({ executions: 1, passed: 1, failed: 0, passRate: 1, retryPasses: 1, flaky: true }),
        // 无翻转但重试通过 2 次：按 flips+retryPasses 合计排在单次业务翻转之前。
        retriedTwice: stat({ retryPasses: 2, flaky: true }),
        wobbly: stat({ flips: 1, passRate: 0.6 }),
        stable: stat({}),
      } as never,
      3,
    );
    assert.deepEqual(board.map((item) => item.caseId), ['retriedTwice', 'retriedOnce', 'wobbly']);
  });
  it('summarizes scenario step coverage with executed, recent-pass and unexecuted counts (G5-1/G5-5)', () => {
    const step = (over: Partial<Record<string, unknown>>) => ({
      caseId: 'c', title: '下单', executed: 2, passed: 2, failed: 0, blocked: 0, skipped: 0, lastStatus: 'passed', ...over,
    });
    assert.equal(scenarioStepSummary([]), '无步骤');
    assert.equal(
      scenarioStepSummary([step({}), step({ caseId: 'c2', lastStatus: 'failed' }), step({ caseId: 'c3', executed: 0, passed: 0, lastStatus: null })] as never),
      '执行 2/3 · 最近通过 1 · 未执行 1',
    );
    assert.equal(scenarioStepSummary([step({})] as never), '执行 1/1 · 最近通过 1');
  });
  it('orders scenario coverage rows gaps-first then by latest run time (G5-1)', () => {
    const stat = (over: Partial<Record<string, unknown>>) => ({
      runs: 2, passed: 2, failed: 0, blocked: 0, skipped: 0, lastRunAt: '2026-12-30T10:00:00+00:00',
      lastStatus: 'passed', lastRunId: 'r', neverExecuted: false,
      steps: [{ caseId: 'c', title: '下单', executed: 2, passed: 2, failed: 0, blocked: 0, skipped: 0, lastStatus: 'passed' }],
      ...over,
    });
    const rows = scenarioCoverageRows({
      healthy: stat({}),
      failing: stat({ lastStatus: 'failed', failed: 1, passed: 1 }),
      never: stat({ neverExecuted: true, runs: 0, lastStatus: null, lastRunAt: null, steps: [{ caseId: 'c', title: '下单', executed: 0, passed: 0, failed: 0, blocked: 0, skipped: 0, lastStatus: null }] }),
      partial: stat({ steps: [{ caseId: 'c', title: '下单', executed: 2, passed: 2, failed: 0, blocked: 0, skipped: 0, lastStatus: 'passed' }, { caseId: 'c2', title: '支付', executed: 0, passed: 0, failed: 0, blocked: 0, skipped: 0, lastStatus: null }] }),
      older: stat({ lastRunAt: '2026-12-28T10:00:00+00:00' }),
    } as never);
    assert.deepEqual(rows.map((row) => row.id), ['never', 'failing', 'partial', 'healthy', 'older']);
    assert.equal(scenarioCoverageRows({}).length, 0);
  });
  it('labels probe verdicts with action-oriented tone and badge mapping (G4-1)', () => {
    assert.equal(probeVerdictLabel('flaky'), '不稳定 · 建议隔离');
    assert.equal(probeVerdictLabel('failing'), '稳定失败 · 按回归处理');
    assert.equal(probeVerdictLabel('stable'), '未见不稳定');
    assert.equal(probeVerdictLabel('blocked'), '存在阻塞 · 先修环境');
    assert.equal(probeVerdictLabel('pending'), '执行中');
    assert.equal(probeVerdictLabel('inconclusive'), '无可用样本');
    assert.equal(probeVerdictLabel('unknown'), 'unknown');
    assert.equal(probeVerdictBadge('flaky'), 'failed');
    assert.equal(probeVerdictBadge('failing'), 'failed');
    assert.equal(probeVerdictBadge('stable'), 'passed');
    assert.equal(probeVerdictBadge('blocked'), 'blocked');
    assert.equal(probeVerdictBadge('pending'), 'running');
    assert.equal(probeVerdictBadge('whatever'), undefined);
  });
  it('summarizes probe samples with pass rate only when judged samples exist (G4-1)', () => {
    const report = {
      probeId: 'p', name: '探测', caseId: 'c', environmentId: 'e', roundsPlanned: 5, roundsFinished: 3,
      pendingRounds: 2, samples: 6, passed: 5, failed: 1, blocked: 0, skipped: 0, passRate: 0.8333,
      verdict: 'flaky', message: '', rounds: [],
    };
    assert.equal(probeSampleSummary(report as never), '样本 6 · 通过 5 / 失败 1 · 3/5 轮完成 · 通过率 83%');
    const withExtras = { ...report, blocked: 1, skipped: 2, passRate: null, roundsFinished: 0, pendingRounds: 5 };
    assert.equal(probeSampleSummary(withExtras as never), '样本 6 · 通过 5 / 失败 1 · 阻塞 1 · 跳过 2 · 0/5 轮完成');
  });
});

describe('coverage gap helpers', () => {
  const baseSummary = {
    total: 6, covered: 1, noCase: 1, notExecutable: 1, skeletonOnly: 1, notExecuted: 1, failing: 1,
    gaps: 5, truncated: false, capabilityTotal: 4, capabilityNoCase: 1, capabilityNoExecutable: 1,
    capabilitySkeletonOnly: 1,
  };
  it('labels every gap category and maps badge tone', () => {
    assert.equal(coverageGapLabel('no-case'), '至今无用例');
    assert.equal(coverageGapLabel('skeleton-only'), '仅骨架待校准');
    assert.equal(coverageGapLabel('unknown'), 'unknown');
    assert.equal(coverageGapBadgeValue('no-case'), 'failed');
    assert.equal(coverageGapBadgeValue('failing'), 'failed');
    assert.equal(coverageGapBadgeValue('skeleton-only'), 'blocked');
    assert.equal(coverageGapBadgeValue('not-executed'), 'queued');
    assert.equal(capabilityGapLabel('no-case'), '至今无用例');
    assert.equal(capabilityGapLabel('no-executable'), '仅手工/待校准用例');
  });
  it('summarizes interface gaps and skips zero categories', () => {
    const text = coverageGapSummary(baseSummary);
    assert.match(text, /接口 6 个/);
    assert.match(text, /已覆盖 1/);
    assert.match(text, /至今无用例 1/);
    assert.match(text, /仅骨架待校准 1/);
    assert.match(text, /从未执行 1/);
    assert.match(text, /最近未通过 1/);
    const clean = coverageGapSummary({ ...baseSummary, noCase: 0, notExecutable: 0, skeletonOnly: 0, notExecuted: 0, failing: 0, gaps: 0 });
    assert.equal(clean, '接口 6 个 · 已覆盖 1');
    assert.match(coverageGapSummary({ ...baseSummary, total: 0 }), /还没有可对照的接口/);
  });
  it('summarizes capability gaps', () => {
    assert.match(capabilityGapSummary(baseSummary), /4 个能力中 3 个有缺口/);
    assert.match(capabilityGapSummary({ ...baseSummary, capabilityNoCase: 0, capabilityNoExecutable: 0, capabilitySkeletonOnly: 0 }), /都有已校准可执行用例/);
    assert.equal(capabilityGapSummary({ ...baseSummary, capabilityTotal: 0 }), '还没有能力。');
  });
});

describe('suite helpers', () => {
  const now = Date.parse('2026-12-31T10:00:00Z');
  it('labels purposes and hints', () => {
    assert.equal(suitePurposeLabel('smoke'), '冒烟集');
    assert.equal(suitePurposeLabel('regression'), '回归集');
    assert.equal(suitePurposeLabel('patrol'), '定时巡检');
    assert.equal(suitePurposeLabel('other'), 'other');
    assert.match(suitePurposeHint('patrol'), /自动触发/);
  });
  it('summarizes patrol status by interval', () => {
    assert.equal(patrolSummary({ schedule: { enabled: false, intervalMinutes: 30 } }, now), '未开启定时');
    assert.equal(patrolSummary({ schedule: { enabled: true, intervalMinutes: 60 }, patrol: {} }, now), '待首次巡检 · 每 60 分钟');
    const recent = { schedule: { enabled: true, intervalMinutes: 60 }, patrol: { lastTriggeredAt: '2026-12-31T09:25:00Z' } };
    assert.equal(patrolSummary(recent, now), '约 25 分钟后巡检');
    const overdue = { schedule: { enabled: true, intervalMinutes: 30 }, patrol: { lastTriggeredAt: '2026-12-31T09:00:00Z' } };
    assert.equal(patrolSummary(overdue, now), '巡检已到期，等待触发');
    const far = { schedule: { enabled: true, intervalMinutes: 600 }, patrol: { lastTriggeredAt: '2026-12-31T09:00:00Z' } };
    assert.equal(patrolSummary(far, now), '约 9 小时后巡检');
    const failed = { schedule: { enabled: true, intervalMinutes: 30 }, patrol: { lastError: '尚未绑定执行环境' } };
    assert.equal(patrolSummary(failed, now), '上次巡检触发失败：尚未绑定执行环境');
    assert.equal(patrolSummary({ schedule: { enabled: true, intervalMinutes: 1 } }, now), '待首次巡检 · 每 5 分钟');
  });
  it('picks the latest run for a suite', () => {
    const runs = [
      { id: 'r1', name: 'a', status: 'passed', suiteId: 's1', createdAt: '2026-12-31T08:00:00Z' },
      { id: 'r2', name: 'b', status: 'failed', suiteId: 's1', createdAt: '2026-12-31T09:00:00Z' },
      { id: 'r3', name: 'c', status: 'passed', createdAt: '2026-12-31T10:00:00Z' },
    ];
    assert.equal(suiteRunSummary(runs, 's1')?.id, 'r2');
    assert.equal(suiteRunSummary(runs, 's2'), undefined);
  });
});

describe('suite dynamic selection helpers', () => {
  const cases = [
    { id: 'c1', systemId: 's1', moduleId: 'm1', tags: ['冒烟', '订单'], owner: 'zhang', priority: 'P0' },
    { id: 'c2', systemId: 's1', tags: ['冒烟'], owner: 'li', priority: 'P1' },
    { id: 'c3', systemId: 's2', tags: ['冒烟'], owner: 'zhang', priority: 'P0' },
    { id: 'c4', systemId: 's1', tags: [], owner: '', priority: 'P2' },
  ];
  it('activates only when enabled with at least one criterion', () => {
    assert.equal(selectionActive(undefined), false);
    assert.equal(selectionActive(null), false);
    assert.equal(selectionActive({ enabled: true }), false);
    assert.equal(selectionActive({ enabled: false, tags: ['冒烟'] }), false);
    assert.equal(selectionActive({ enabled: true, owner: '   ' }), false);
    assert.equal(selectionActive({ enabled: true, tags: ['冒烟'] }), true);
    assert.equal(selectionActive({ enabled: true, priorities: ['P0'] }), true);
    assert.equal(selectionActive({ enabled: true, moduleIds: ['m1'] }), true);
  });
  it('matches tags as OR and other dimensions as AND, scoped by system', () => {
    assert.equal(matchSelection(cases[0], { tags: ['支付', '订单'] }), true);
    assert.equal(matchSelection(cases[0], { tags: ['支付'] }), false);
    assert.equal(matchSelection(cases[0], { tags: ['冒烟'], owner: 'zhang' }), true);
    assert.equal(matchSelection(cases[0], { tags: ['冒烟'], owner: 'li' }), false);
    assert.equal(matchSelection(cases[0], { owner: ' zhang ' }), true);
    assert.equal(matchSelection(cases[0], { priorities: ['P1', 'P2'] }), false);
    assert.equal(matchSelection(cases[0], { moduleIds: ['m2'] }), false);
    assert.equal(matchSelection(cases[0], { moduleIds: ['m1'] }), true);
    assert.equal(matchSelection(cases[0], { tags: ['冒烟'] }, 's2'), false);
    assert.equal(matchSelection(cases[3], {}), true);
    assert.equal(matchSelection(cases[3], { tags: ['冒烟'] }), false);
  });
  it('resolves matching ids in library order and respects system scope', () => {
    assert.deepEqual(resolveSelection(cases, { enabled: true, tags: ['冒烟'] }).map((c) => c.id), ['c1', 'c2', 'c3']);
    assert.deepEqual(resolveSelection(cases, { enabled: true, tags: ['冒烟'] }, 's1').map((c) => c.id), ['c1', 'c2']);
    assert.deepEqual(resolveSelection(cases, { enabled: true, owner: 'zhang', priorities: ['P0'] }, 's1').map((c) => c.id), ['c1']);
    assert.deepEqual(resolveSelection(cases, { enabled: false, tags: ['冒烟'] }), []);
    assert.deepEqual(resolveSelection(cases, undefined), []);
  });
  it('describes the rule in one Chinese sentence', () => {
    assert.equal(selectionRuleText(undefined), '');
    assert.equal(selectionRuleText({ enabled: true }), '');
    assert.equal(
      selectionRuleText({ enabled: true, tags: ['冒烟', '订单'], owner: 'zhang', priorities: ['P0', 'P1'], moduleIds: ['m1', 'm2'] }),
      '标签含 冒烟 / 订单 · 责任人 zhang · 优先级 P0/P1 · 能力模块 2 个',
    );
    assert.equal(selectionRuleText({ enabled: true, owner: ' li ' }), '责任人 li');
  });
});

describe('dataset rows helpers', () => {
  it('parses labelled and unlabelled rows', () => {
    const parsed = parseDatasetRows('正常单 | orderId=1001; amount=99\n# 注释\n\norderId = 1002 ; amount=199.5');
    assert.equal(parsed.error, '');
    assert.deepEqual(parsed.rows, [
      { label: '正常单', values: { orderId: '1001', amount: '99' } },
      { label: '', values: { orderId: '1002', amount: '199.5' } },
    ]);
    assert.equal(formatDatasetRows(parsed.rows), '正常单 | orderId=1001; amount=99\norderId=1002; amount=199.5');
    assert.equal(parseDatasetRows('   ').rows.length, 0);
    assert.equal(formatDatasetRows(undefined), '');
  });
  it('reports readable errors for malformed rows', () => {
    assert.match(parseDatasetRows('orderId=1 | x=2 | y=3').error, /第 1 行只能有一个/);
    assert.match(parseDatasetRows('正常单 |').error, /第 1 行缺少入参/);
    assert.match(parseDatasetRows('orderId').error, /第 1 行「orderId」缺少等号/);
    assert.match(parseDatasetRows('order-id=1').error, /列名「order-id」/);
    assert.match(parseDatasetRows('a=1; a=2').error, /列名「a」重复/);
    assert.match(parseDatasetRows('a=1\na=1').error, /第 2 行与第 1 行取值完全相同/);
  });
});

describe('sql assertion and requirement key helpers', () => {
  it('formats sql assertion brief', () => {
    const brief = assertionBrief({ type: 'sql', connection: 'demo', sql: "SELECT status FROM demo_orders WHERE id = '1001'", path: 'status', expected: 'PAID' });
    assert.match(brief, /数据库 列 status/);
    assert.match(brief, /SELECT status FROM demo_orders/);
    assert.match(brief, /"PAID"/);
  });
  it('validates sql assertions on the client', () => {
    const base = { title: 't', systemId: 's', automation: 'http', request: { method: 'GET', url: '/x', timeout: 30 } };
    const ok = validateCase({ ...base, assertions: [{ type: 'sql', connection: 'db.demo', sql: 'SELECT status FROM t', expected: 'PAID' }] });
    assert.deepEqual(ok, []);
    const bad = validateCase({ ...base, assertions: [{ type: 'sql', connection: 'bad name', sql: 'DELETE FROM t;', expected: 1 }] });
    assert.ok(bad.some((e) => e.includes('只读 SELECT')));
    assert.ok(bad.some((e) => e.includes('连接名')));
  });
  it('keeps requirementKey in case payload validation', () => {
    const ok = validateCase({ title: 't', systemId: 's', requirementKey: 'REQ-100', automation: 'http', request: { method: 'GET', url: '/x', timeout: 30 } });
    assert.deepEqual(ok, []);
    const bad = validateCase({ title: 't', systemId: 's', requirementKey: 'R'.repeat(201), automation: 'http', request: { method: 'GET', url: '/x', timeout: 30 } });
    assert.ok(bad.some((e) => e.includes('200')));
  });
});
