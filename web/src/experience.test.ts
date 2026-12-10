import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import * as domain from './domain.ts';

describe('trustworthy workspace decisions', () => {
  const base = { systems: 1, cases: 1, environments: 1, runs: 5, changes: 8, pendingChanges: 0 };
  it('does not count validated changes as pending', () => {
    assert.doesNotMatch(domain.nextStep(base).text, /8 条变更待验证/);
    assert.match(domain.nextStep(base).text, /已验证/);
  });
  it('prioritizes a known failure over a generic start action', () => {
    assert.equal(domain.nextStep({ ...base, latestFailureId: 'broken' }).to, '/runs/broken');
  });
  it('includes error executions in recent outcomes', () => {
    const run = { id: 'broken', name: 'timeout', status: 'error', createdAt: '2026-11-19', stats: { total: 1, passed: 0 } };
    assert.deepEqual(
      domain.runTrend([run]).map((r) => r.id),
      ['broken'],
    );
  });
  it('counts blocked attempts separately and never calls them verified', () => {
    const result = domain.coverageRollup({
      systems: [{ id: 's', name: '商城' }],
      domains: [],
      modules: [{ id: 'm', name: '支付', systemId: 's' }],
      cases: [],
      scenarios: [],
      stats: { m: { runs: 1, passed: 0, failed: 0, blocked: 1, lastRunAt: '2026-11-19', lastStatus: 'blocked' } },
    });
    assert.equal(result.systems[0].verified, 0);
    assert.equal(result.systems[0].executed, 1);
    assert.equal(result.systems[0].blocked, 1);
  });
});

describe('workspace search context', () => {
  const data = {
    systems: [{ id: 's', name: '订单系统' }],
    domains: [{ id: 'd', name: '核心域', systemId: 's' }],
    modules: [{ id: 'm', name: '创建订单', systemId: 's', domainId: 'd' }],
    cases: [{ id: 'c', title: '下单成功', systemId: 's', tags: ['smoke'] }],
    scenarios: [{ id: 'sc', name: '购买链路' }],
    changes: [{ id: 'ch', title: '折扣调整' }],
  };
  it('finds capabilities by system or domain context', () => {
    assert.equal(typeof domain.searchAssets, 'function');
    assert.equal(domain.searchAssets(data, '订单系统').capabilities[0].id, 'm');
    assert.equal(domain.searchAssets(data, '核心域').capabilities[0].id, 'm');
  });
  it('supports IDs, tags, whitespace and case insensitive matching', () => {
    assert.equal(typeof domain.searchAssets, 'function');
    assert.equal(domain.searchAssets(data, ' SMOKE ').cases[0].id, 'c');
    assert.equal(domain.searchAssets(data, 'sc').scenarios[0].id, 'sc');
    assert.equal(domain.searchAssets(data, '   ').cases.length, 0);
    assert.equal(domain.searchAssets(data, 'missing').capabilities.length, 0);
  });
});
