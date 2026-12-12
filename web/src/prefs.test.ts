import { test } from 'node:test';
import assert from 'node:assert/strict';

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
  clear() {
    this.data.clear();
  }
}

const storage = new MemoryStorage();
Object.defineProperty(globalThis, 'localStorage', { value: storage, configurable: true });

const { patchRunPrefs, readRunPrefs, rememberEnvironment } = await import('./prefs.ts');

test('readRunPrefs tolerates missing and malformed storage', () => {
  storage.clear();
  assert.deepEqual(readRunPrefs(), {
    environmentId: '',
    parallel: 1,
    retries: 0,
    failFast: false,
    systemId: '',
    environmentBySystem: {},
  });
  storage.setItem('radar-run-prefs', '{not json');
  assert.equal(readRunPrefs().parallel, 1);
});

test('patchRunPrefs merges without dropping per-system memory', () => {
  storage.clear();
  rememberEnvironment('sys-a', 'env-a');
  rememberEnvironment('sys-b', 'env-b');
  patchRunPrefs({ parallel: 2, systemId: 'sys-b' });
  const prefs = readRunPrefs();
  assert.equal(prefs.environmentBySystem['sys-a'], 'env-a');
  assert.equal(prefs.environmentBySystem['sys-b'], 'env-b');
  assert.equal(prefs.systemId, 'sys-b');
  assert.equal(prefs.parallel, 2);
});

test('environment memory ignores blank ids and unsafe values', () => {
  storage.clear();
  rememberEnvironment('', 'env-a');
  rememberEnvironment('sys-a', '');
  assert.deepEqual(readRunPrefs().environmentBySystem, {});
  storage.setItem('radar-run-prefs', JSON.stringify({ environmentBySystem: { a: 7, b: 'env-b', c: '' } }));
  assert.deepEqual(readRunPrefs().environmentBySystem, { b: 'env-b' });
});
