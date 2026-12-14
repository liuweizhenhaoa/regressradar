import assert from 'node:assert/strict';
import { test } from 'node:test';
import { formatJsonText, looksLikeJson } from './jsonFormat.ts';

test('formats a compact JSON object with two-space indentation', () => {
  const result = formatJsonText('{"b":2,"a":[1,2]}');
  assert.equal(result.ok, true);
  assert.equal(result.changed, true);
  assert.equal(result.text, '{\n  "b": 2,\n  "a": [\n    1,\n    2\n  ]\n}');
});

test('formats a compact JSON array', () => {
  const result = formatJsonText('[{"a":1},{"b":2}]');
  assert.equal(result.ok, true);
  assert.equal(result.text, '[\n  {\n    "a": 1\n  },\n  {\n    "b": 2\n  }\n]');
});

test('already formatted JSON is reported unchanged', () => {
  const text = '{\n  "a": 1\n}';
  const result = formatJsonText(text);
  assert.equal(result.ok, true);
  assert.equal(result.changed, false);
  assert.equal(result.text, text);
});

test('invalid JSON is preserved verbatim', () => {
  const text = '{"a":1,}';
  const result = formatJsonText(text);
  assert.equal(result.ok, false);
  assert.equal(result.reason, 'invalid');
  assert.equal(result.changed, false);
  assert.equal(result.text, text);
});

test('content with template variables is never reformatted', () => {
  const text = '{"orderNo":"{{createdOrderNo}}","batch":"{{run.batchNo}}"}';
  const result = formatJsonText(text);
  assert.equal(result.ok, false);
  assert.equal(result.reason, 'template');
  assert.equal(result.changed, false);
  assert.equal(result.text, text);
});

test('template variables that make JSON invalid also stay untouched', () => {
  const text = '{"payload": {{run.batchNo}}}';
  const result = formatJsonText(text);
  assert.equal(result.reason, 'template');
  assert.equal(result.text, text);
});

test('primitives and empty input are left alone', () => {
  assert.equal(formatJsonText('"hello"').reason, 'primitive');
  assert.equal(formatJsonText('123').text, '123');
  assert.equal(formatJsonText('   ').reason, 'empty');
});

test('large integers and string escapes are preserved exactly', () => {
  const text = '{"orderNo":407614921413627904,"remark":"line\\nquote\\"end","flag":true}';
  const result = formatJsonText(text);
  assert.equal(result.ok, true);
  assert.equal(result.text.includes('407614921413627904'), true);
  assert.equal(result.text.includes('"line\\nquote\\"end"'), true);
});

test('loose body fields only treat brace/bracket-leading text as JSON', () => {
  assert.equal(looksLikeJson('  {"a":1,}'), true);
  assert.equal(looksLikeJson('[1,'), true);
  assert.equal(looksLikeJson('hello world'), false);
  assert.equal(looksLikeJson('123'), false);
  assert.equal(looksLikeJson('curl -X POST /orders'), false);
});
