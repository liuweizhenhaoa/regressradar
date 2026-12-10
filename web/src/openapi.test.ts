import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  groupKeys,
  groupState,
  openApiSourcePayload,
  selectionSummary,
  specTypeLabel,
  toggleGroup,
  toggleKey,
  validateOpenApiSource,
  variantLabel,
  type OpenApiPreviewCase,
} from './openapi.ts';

const cases: OpenApiPreviewCase[] = [
  {
    key: 'GET:/a:normal',
    title: 'A · 正常请求',
    capability: 'alpha',
    variant: 'normal',
    method: 'GET',
    path: '/a',
    priority: 'P1',
    assertions: [{ type: 'status', expected: 200 }],
  },
  {
    key: 'GET:/a:missing:q',
    title: 'A · 缺少必填 q',
    capability: 'alpha',
    variant: 'missing',
    method: 'GET',
    path: '/a',
    priority: 'P2',
    assertions: [{ type: 'status', expected: 400 }],
  },
  {
    key: 'POST:/b:normal',
    title: 'B · 正常请求',
    capability: 'beta',
    variant: 'normal',
    method: 'POST',
    path: '/b',
    priority: 'P1',
    assertions: [{ type: 'status', expected: 201 }],
  },
];

test('来源校验：必须二选一', () => {
  assert.equal(validateOpenApiSource('', '').length, 1);
  assert.equal(validateOpenApiSource('{}', 'http://x/y').length, 1);
  assert.deepEqual(validateOpenApiSource('{"openapi":"3.0.0"}', ''), []);
  assert.deepEqual(validateOpenApiSource('', 'http://127.0.0.1:8080/v3/api-docs'), []);
});

test('来源校验：URL 协议与凭据', () => {
  assert.ok(validateOpenApiSource('', 'ftp://x/y').some((e) => e.includes('http')));
  assert.ok(validateOpenApiSource('', 'not a url').some((e) => e.includes('格式')));
  assert.ok(validateOpenApiSource('', 'http://user:pass@x/y').some((e) => e.includes('凭据')));
});

test('来源校验：超过 10 MB 拒绝', () => {
  assert.ok(validateOpenApiSource('x'.repeat(10_000_001), '').some((e) => e.includes('10 MB')));
});

test('payload：URL 优先且去空白', () => {
  assert.deepEqual(openApiSourcePayload('', ' http://x/y '), { url: 'http://x/y' });
  assert.deepEqual(openApiSourcePayload('{"a":1}', ''), { text: '{"a":1}' });
});

test('勾选：单条切换与整组切换', () => {
  const all = cases.map((c) => c.key);
  assert.deepEqual(toggleKey(all, cases[0].key), all.slice(1));
  assert.deepEqual(toggleKey([], cases[0].key), [cases[0].key]);
  const alpha = groupKeys(cases, 'alpha');
  assert.deepEqual(alpha, ['GET:/a:normal', 'GET:/a:missing:q']);
  assert.deepEqual(toggleGroup(all, alpha), ['POST:/b:normal']);
  assert.deepEqual(toggleGroup(['POST:/b:normal'], alpha).sort(), all.slice().sort());
  // 去重：整组补选不产生重复 key
  assert.deepEqual(toggleGroup(['GET:/a:normal'], alpha), ['GET:/a:normal', 'GET:/a:missing:q']);
});

test('勾选状态与摘要', () => {
  const alpha = groupKeys(cases, 'alpha');
  assert.equal(groupState([], alpha), 'none');
  assert.equal(groupState([alpha[0]], alpha), 'some');
  assert.equal(groupState(alpha, alpha), 'all');
  assert.deepEqual(selectionSummary(cases, [cases[0].key, cases[1].key]), { total: 2, normal: 1 });
  assert.deepEqual(selectionSummary(cases, []), { total: 0, normal: 0 });
});

test('展示标签', () => {
  assert.equal(variantLabel('normal'), '正常请求');
  assert.equal(variantLabel('missing'), '必填缺失');
  assert.equal(variantLabel('boundary'), '边界值');
  assert.equal(variantLabel('error'), '常见错误码');
  assert.equal(variantLabel('unknown'), 'unknown');
  assert.equal(specTypeLabel('swagger2'), 'Swagger 2.0');
  assert.equal(specTypeLabel('openapi3'), 'OpenAPI 3.x');
});
