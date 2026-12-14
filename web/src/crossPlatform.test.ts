import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readRunList, runListSearch } from './domain.ts';
import {
  CROSS_PLATFORM_STORAGE_KEY,
  EMPTY_CROSS_PLATFORM_CONTEXT,
  buildCrossPlatformQuery,
  buildCrossPlatformUrl,
  crossPlatformParamsForRun,
  crossPlatformTargetPath,
  hasCrossPlatformContext,
  normalizeCrossPlatformContext,
  readCrossPlatformBaseUrls,
  readCrossPlatformQuery,
  readStoredCrossPlatformContext,
  resolveInitialCrossPlatformContext,
  writeStoredCrossPlatformContext,
} from './crossPlatform.ts';

class MemoryStorage {
  private data = new Map<string, string>();
  getItem(key: string) {
    return this.data.has(key) ? this.data.get(key)! : null;
  }
  setItem(key: string, value: string) {
    this.data.set(key, String(value));
  }
  removeItem(key: string) {
    this.data.delete(key);
  }
}

describe('cross-platform query parsing', () => {
  it('reads batch, traceId and runId and ignores unrelated parameters', () => {
    assert.deepEqual(
      readCrossPlatformQuery(new URLSearchParams('batch=WB-2026-001&traceId=tr-1&runId=run-9&other=x')),
      { batch: 'WB-2026-001', traceId: 'tr-1', runId: 'run-9' },
    );
    assert.deepEqual(readCrossPlatformQuery('batch=WB-2'), { batch: 'WB-2', traceId: '', runId: '' });
  });
  it('ignores absent or blank fields and trims values', () => {
    assert.deepEqual(
      readCrossPlatformQuery(new URLSearchParams('batch=%20%20&traceId=&runId=%20run%201%20')),
      { batch: '', traceId: '', runId: 'run 1' },
    );
    assert.deepEqual(readCrossPlatformQuery(new URLSearchParams()), EMPTY_CROSS_PLATFORM_CONTEXT);
    assert.deepEqual(readCrossPlatformQuery('unknown=1'), EMPTY_CROSS_PLATFORM_CONTEXT);
    assert.equal(hasCrossPlatformContext(EMPTY_CROSS_PLATFORM_CONTEXT), false);
    assert.equal(hasCrossPlatformContext({ batch: ' ', traceId: '', runId: '' }), false);
    assert.equal(hasCrossPlatformContext({ batch: '', traceId: 'tr', runId: '' }), true);
  });
  it('normalizes untrusted stored values', () => {
    assert.deepEqual(normalizeCrossPlatformContext({ batch: 7, traceId: ' t ', runId: null }), {
      batch: '',
      traceId: 't',
      runId: '',
    });
    assert.deepEqual(normalizeCrossPlatformContext('bad'), EMPTY_CROSS_PLATFORM_CONTEXT);
  });
  it('builds target paths with runId preferred over batch/traceId', () => {
    assert.equal(crossPlatformTargetPath({ batch: 'WB 1', traceId: 't/2', runId: '' }), '/runs?batch=WB+1&traceId=t%2F2');
    assert.equal(crossPlatformTargetPath({ batch: '', traceId: '', runId: 'r 1' }), '/runs/r%201?runId=r+1');
    assert.equal(crossPlatformTargetPath({ batch: 'WB-1', traceId: '', runId: 'r-2' }), '/runs/r-2?batch=WB-1&runId=r-2');
    assert.equal(crossPlatformTargetPath({ batch: '', traceId: 'tr-only', runId: '' }), '/runs?traceId=tr-only');
    assert.equal(crossPlatformTargetPath(EMPTY_CROSS_PLATFORM_CONTEXT), '/');
  });
});

describe('cross-platform link generation', () => {
  it('uses centralized default base URLs and keeps param order batch, traceId, runId', () => {
    const baseUrls = readCrossPlatformBaseUrls({});
    assert.deepEqual(baseUrls, {
      mock: 'http://localhost:5173/',
      radar: 'http://127.0.0.1:8767/',
      check: 'http://127.0.0.1:8000/',
    });
    assert.equal(buildCrossPlatformQuery({ runId: 'r-9', traceId: 't/2', batch: 'WB 1' }), 'batch=WB+1&traceId=t%2F2&runId=r-9');
    assert.equal(
      buildCrossPlatformUrl('mock', { runId: 'r-9', traceId: 't/2', batch: 'WB 1' }, baseUrls),
      'http://localhost:5173/?batch=WB+1&traceId=t%2F2&runId=r-9',
    );
    assert.equal(
      buildCrossPlatformUrl('check', { batch: '', traceId: 'tr-only', runId: '' }, baseUrls),
      'http://127.0.0.1:8000/?traceId=tr-only',
    );
  });
  it('reads base URLs from environment config and normalizes trailing slash', () => {
    const baseUrls = readCrossPlatformBaseUrls({
      VITE_MOCK_BASE_URL: 'http://mock.local:5173',
      VITE_RADAR_BASE_URL: 'https://radar.example/base/',
      VITE_CHECK_BASE_URL: '   ',
    });
    assert.deepEqual(baseUrls, {
      mock: 'http://mock.local:5173/',
      radar: 'https://radar.example/base/',
      check: 'http://127.0.0.1:8000/',
    });
    assert.equal(
      buildCrossPlatformUrl('mock', { batch: 'WB-1', traceId: '', runId: 'r-1' }, baseUrls),
      'http://mock.local:5173/?batch=WB-1&runId=r-1',
    );
  });
  it('builds run-specific params with batch/runId and carries global traceId', () => {
    assert.deepEqual(
      crossPlatformParamsForRun({ id: 'run-1', batchNo: 'WB-1' }, { batch: 'CTX', traceId: 'trace-1', runId: 'other' }),
      { batch: 'WB-1', traceId: 'trace-1', runId: 'run-1' },
    );
    assert.deepEqual(crossPlatformParamsForRun({ id: 'run-2', batchNo: '' }, EMPTY_CROSS_PLATFORM_CONTEXT), {
      batch: '',
      traceId: '',
      runId: 'run-2',
    });
  });
});

describe('cross-platform context persistence and filter backfill', () => {
  it('persists context in storage and treats URL params as freshest on init', () => {
    const storage = new MemoryStorage();
    writeStoredCrossPlatformContext({ batch: 'WB-1', traceId: 'tr-1', runId: '' }, storage);
    assert.deepEqual(readStoredCrossPlatformContext(storage), { batch: 'WB-1', traceId: 'tr-1', runId: '' });
    assert.deepEqual(resolveInitialCrossPlatformContext('', storage), { batch: 'WB-1', traceId: 'tr-1', runId: '' });
    assert.deepEqual(resolveInitialCrossPlatformContext('?batch=WB-2&runId=r-2', storage), {
      batch: 'WB-2',
      traceId: '',
      runId: 'r-2',
    });
    writeStoredCrossPlatformContext(EMPTY_CROSS_PLATFORM_CONTEXT, storage);
    assert.equal(storage.getItem(CROSS_PLATFORM_STORAGE_KEY), null);
    assert.deepEqual(readStoredCrossPlatformContext(storage), EMPTY_CROSS_PLATFORM_CONTEXT);
  });
  it('tolerates malformed storage without throwing', () => {
    const storage = new MemoryStorage();
    storage.setItem(CROSS_PLATFORM_STORAGE_KEY, '{bad json');
    assert.deepEqual(readStoredCrossPlatformContext(storage), EMPTY_CROSS_PLATFORM_CONTEXT);
  });
  it('backfills run-list batch filter from global context when URL has no batch', () => {
    const context = { batch: 'WB-DEEP', traceId: 'tr-1', runId: 'run-1' };
    assert.deepEqual(readRunList(new URLSearchParams(), context), {
      query: '',
      status: '',
      batch: 'WB-DEEP',
      offset: 0,
      size: 20,
    });
    assert.equal(
      runListSearch(readRunList(new URLSearchParams('q=login&batch=WB-URL'), context)),
      '?q=login&batch=WB-URL',
    );
  });
  it('keeps explicit URL batch ahead of the global context', () => {
    const context = { batch: 'WB-CTX', traceId: '', runId: '' };
    assert.equal(readRunList(new URLSearchParams('batch=WB-URL'), context).batch, 'WB-URL');
    assert.equal(readRunList(new URLSearchParams('batch='), context).batch, 'WB-CTX');
    assert.equal(readRunList(new URLSearchParams(), EMPTY_CROSS_PLATFORM_CONTEXT).batch, '');
  });
});
