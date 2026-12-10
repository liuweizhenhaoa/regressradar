import { it, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { api } from './api.ts';
const originalFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = originalFetch;
});
it('uses same-origin API and JSON mutation bodies', async () => {
  let called = '';
  globalThis.fetch = (async (url, options) => {
    called = String(url);
    assert.equal(options?.method, 'POST');
    assert.equal(options?.body, '{"name":"Store"}');
    return new Response('{"id":"server-id","name":"Store"}', { status: 201 });
  }) as typeof fetch;
  assert.deepEqual(await api('/systems', { method: 'POST', body: { name: 'Store' } }), { id: 'server-id', name: 'Store' });
  assert.equal(called, '/api/systems');
});
it('surfaces validation errors without silently succeeding', async () => {
  globalThis.fetch = (async () =>
    new Response('{"detail":[{"loc":["body","name"],"msg":"Field required"}]}', { status: 422 })) as typeof fetch;
  await assert.rejects(() => api('/systems'), /name: Field required/);
});
it('rejects HTML fallback instead of treating it as API data', async () => {
  globalThis.fetch = (async () => new Response('<html>app</html>')) as typeof fetch;
  await assert.rejects(() => api('/bootstrap'), /JSON|后端/);
});
