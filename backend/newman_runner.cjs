'use strict';

// The Newman sandbox is NOT a security boundary. Run authorized, trusted collections only.
const util = require('node:util');
const {createHash} = require('node:crypto');
const SCOPE_KEY = '__regression_newman_scope__';
const SCOPE_FORMAT = 'regression-newman-scopes/v1';
const started = Date.now();
const MAX_BODY = 65536;
const MAX_LOGS = 100;
const MAX_LOG_LENGTH = 2048;
const result = {status: 'passed', durationMs: 0, assertions: [], logs: [], variables: {}};
let finished = false;
let runtimeError;
let collectionScope;
const GUARD_ERROR = '__REGRESSION_RUNNER_ERROR__:';

function text(value) {
  return (typeof value === 'string' ? value : util.inspect(value, {
    depth: 3, maxArrayLength: 20, maxStringLength: MAX_LOG_LENGTH
  })).slice(0, MAX_LOG_LENGTH);
}
function log(value) {
  if (result.logs.length < MAX_LOGS) result.logs.push(text(value));
}
for (const method of ['log', 'info', 'warn', 'error', 'debug']) {
  console[method] = (...args) => log(args.map(text).join(' '));
}
function finish(error, status = 'error') {
  if (finished) return;
  finished = true;
  if (error) {
    result.status = status;
    result.error = text(error.message || error);
  }
  result.durationMs = Date.now() - started;
  process.stdout.write(JSON.stringify(result), () => process.exit(0));
}
process.on('uncaughtException', error => finish(error));
process.on('unhandledRejection', error => finish(error));

function active(values) {
  return (Array.isArray(values) ? values : []).filter(value => value && !value.disabled && value.enabled !== false);
}

function prune(collection, itemId) {
  let matches = 0;
  function select(items) {
    const kept = [];
    for (const item of items || []) {
      if (Array.isArray(item.item)) {
        const children = select(item.item);
        if (children.length) kept.push({...item, item: children});
      } else if (item.request && item.id === itemId) {
        matches += 1;
        kept.push(item);
      }
    }
    return kept;
  }
  collection.item = select(collection.item);
  if (matches !== 1) throw new Error('Selected request itemId must identify exactly one leaf: ' + itemId);
  return collection;
}

// Validation runs AFTER inherited and leaf prerequest scripts, allowing those
// scripts to create variables. No original script is replaced or interpreted here.
const guardScript = `
(function () {
  const values = [];
  function collect(value) {
    if (value && typeof value === 'object') {
      if (value.disabled) return;
      Object.keys(value).forEach(key => collect(value[key]));
    } else if (typeof value === 'string') values.push(value);
  }
  const request = pm.request.toJSON();
  collect(request);
  // The sandbox request omits inherited auth; runtime adds it only afterwards.
  if (!request.auth) collect(__RUNNER_INHERITED_AUTH__);
  let issue;
  for (const value of values) {
    let rendered = value;
    for (let i = 0; i < 20 && /{{[^{}]+}}/.test(rendered); i++) {
      const next = pm.variables.replaceIn(rendered);
      if (next === rendered) break;
      rendered = next;
    }
    const unresolved = rendered.match(/{{\\s*([^{}]+?)\\s*}}/);
    if (unresolved) { issue = 'Missing variable: ' + unresolved[1]; break; }
  }
  const url = pm.variables.replaceIn(pm.request.url.toString());
  if (!issue && !/^https?:\\/\\//i.test(url)) issue = '请求 URL 必须是 http(s) 地址';
  if (issue) {
    console.error(${JSON.stringify(GUARD_ERROR)} + issue);
    pm.execution.skipRequest();
  }
})();`;

function applyBatchHeader(items, itemId, batchNo) {
  if (!batchNo) return;
  for (const item of items || []) {
    if (Array.isArray(item.item)) {
      applyBatchHeader(item.item, itemId, batchNo);
      continue;
    }
    if (item.id !== itemId) continue;
    if (typeof item.request === 'string') item.request = {method: 'GET', url: item.request};
    const headers = active(item.request.header).filter(header =>
      String(header.key || '').toLowerCase() !== 'x-trade-batch');
    headers.push({key: 'X-Trade-Batch', value: batchNo});
    item.request.header = headers;
  }
}

function prepareItems(items, inheritedAuth) {
  for (const item of items || []) {
    const auth = item.auth || inheritedAuth;
    if (Array.isArray(item.item)) {
      prepareItems(item.item, auth);
      continue;
    }
    if (typeof item.request === 'string') item.request = {method: 'GET', url: item.request};
    if (Array.isArray(item.request.header)) item.request.header = active(item.request.header);
    item.event = [...(item.event || []),
      {listen: 'prerequest', script: {type: 'text/javascript', exec: [
        guardScript.replace('__RUNNER_INHERITED_AUTH__', () => JSON.stringify(auth || null))]}},
      {listen: 'test', script: {type: 'text/javascript', exec: ['pm.execution.setNextRequest(null);']}}];
  }
}

function environmentFor(environment) {
  const map = new Map(active(environment.values).map(value => [value.key, value.value]));
  for (const [key, value] of Object.entries(environment.variables || {})) map.set(key, value);
  if (environment.baseUrl) map.set('baseUrl', environment.baseUrl);
  for (const [key, value] of Object.entries(environment.secrets || {})) map.set(key, value);
  return {name: environment.name || 'Regression environment', values: Array.from(map, ([key, value]) => ({key, value, enabled: true}))};
}

function scopesFor(input, collection) {
  const variables = input.variables || {};
  const record = value => value && typeof value === 'object' && !Array.isArray(value);
  const [metadataKey, state] = Object.entries(variables).find(([key, value]) =>
    key.startsWith(SCOPE_KEY) && record(value) && value.format === SCOPE_FORMAT &&
    record(value.collections) && Object.values(value.collections).every(Array.isArray) &&
    Array.isArray(value.environment) && record(value.exported)) || [];
  // Hash the original definition, not the pruned request. A scenario may switch
  // collections, including collections without a stable Postman id.
  const collectionId = createHash('sha256').update(JSON.stringify(input.collection)).digest('hex');
  const collections = {...state?.collections};
  if (Object.hasOwn(collections, collectionId)) collection.variable = collections[collectionId];
  const environment = environmentFor(input.environment || {});
  // Full snapshots (including empty ones) preserve unset/clear against defaults.
  const values = new Map((state ? state.environment : environment.values).map(value => [value.key, value]));
  const incoming = Object.fromEntries(Object.entries(variables).filter(([key]) => key !== metadataKey));
  for (const [key, value] of Object.entries(incoming)) {
    // Unchanged flattened exports are NOT environment overrides. The worker
    // merges dictionaries, so even deleted exports can remain in incoming.
    if (!state || !Object.hasOwn(state.exported, key) || !util.isDeepStrictEqual(value, state.exported[key])) {
      values.set(key, {key, value, enabled: true});
    }
  }
  // Provenance wins even when an explicit value equals a flattened export.
  for (const [key, value] of Object.entries(input.explicitOverrides || {})) {
    if (key !== metadataKey) values.set(key, {key, value, enabled: true});
  }
  environment.values = Array.from(values.values());
  if (input.runBatchNo) {
    environment.values = environment.values.filter(value => value.key !== 'run.batchNo');
    environment.values.push({key: 'run.batchNo', value: input.runBatchNo, enabled: true});
  }
  return {metadataKey, collectionId, collections, environment,
    exported: {...state?.exported, ...incoming}};
}

function exportVariables(summary, scopes) {
  // Newman exposes the mutated collection scope on script execution events;
  // summary.collection is the original SDK collection, not that runtime scope.
  const collectionValues = collectionScope ? collectionScope.values : summary.collection && summary.collection.variables;
  const snapshot = values => values ? active(values.toJSON()) : [];
  const collection = snapshot(collectionValues);
  const environment = snapshot(summary.environment && summary.environment.values);
  scopes.collections[scopes.collectionId] = collection;
  // Keep the public flat dictionary, with Newman's environment precedence.
  result.variables = Object.fromEntries([...collection, ...environment].map(value => [value.key, value.value]));
  const exported = {...scopes.exported, ...result.variables};
  // Retain historical exports to recognize stale keys left by worker.update,
  // but never reserve a user's variable name or inject metadata into Newman.
  let key = scopes.metadataKey || SCOPE_KEY;
  for (let suffix = 1; Object.hasOwn(exported, key); suffix++) key = SCOPE_KEY + suffix;
  result.variables[key] = {format: SCOPE_FORMAT, collections: scopes.collections, environment, exported};
}

function run(input) {
  let newman;
  try {
    newman = require('newman');
  } catch (error) {
    return finish('Newman is not installed; install the root npm dependencies', 'blocked');
  }
  if (!input.collection || !input.itemId) return finish('Collection and selected request itemId are required', 'blocked');
  const collection = prune(JSON.parse(JSON.stringify(input.collection)), input.itemId);
  collection.variable = active(collection.variable);
  applyBatchHeader(collection.item, input.itemId, input.runBatchNo);
  const scopes = scopesFor(input, collection);
  prepareItems(collection.item, collection.auth);
  const timeout = Math.min(60000, Math.max(1, Number(input.timeoutMs) || 30000));
  const deadline = setTimeout(() => finish('Newman 执行超时'), timeout);
  const emitter = newman.run({
    collection,
    environment: scopes.environment,
    reporters: [], silent: true, iterationCount: 1,
    timeout, timeoutRequest: timeout, timeoutScript: timeout,
    workingDir: process.cwd(), insecureFileRead: false,
    ignoreRedirects: true
  }, (error, summary) => {
    clearTimeout(deadline);
    if (summary) exportVariables(summary, scopes);
    const failures = summary && summary.run && summary.run.failures || [];
    const executionFailure = failures.find(failure => failure.error && failure.error.name !== 'AssertionError');
    if (error || runtimeError || executionFailure) {
      return finish(runtimeError || error || executionFailure.error);
    }
    if (!result.response) return finish('Selected request did not produce a response', 'blocked');
    if (!result.assertions.length && !input.hasAssertions) {
      const passed = result.response.status >= 200 && result.response.status < 300;
      result.assertions.push({name: 'Default HTTP status is 2xx', passed,
        expected: '2xx', actual: result.response.status,
        ...(!passed ? {message: 'HTTP 状态码为 ' + result.response.status,
                       error: 'HTTP 状态码为 ' + result.response.status} : {})});
      log('No assertions configured; default assertion verifies HTTP 2xx.');
    }
    if (failures.length || result.assertions.some(assertion => !assertion.passed)) result.status = 'failed';
    finish();
  });
  emitter.on('console', (error, args) => {
    for (const message of args.messages || []) {
      if (typeof message === 'string' && message.startsWith(GUARD_ERROR)) runtimeError = message.slice(GUARD_ERROR.length);
    }
    log((args.messages || []).map(text).join(' '));
  });
  emitter.on('exception', (error, args) => { runtimeError = args.error || error; });
  emitter.on('script', (error, args) => {
    if (error) runtimeError = error;
    if (args.execution && args.execution.collectionVariables) collectionScope = args.execution.collectionVariables;
  });
  emitter.on('assertion', (error, args) => {
    // A skipped assertion is never represented as a successful check.
    const assertion = {name: String(args.assertion || 'Postman assertion'), passed: !error && !args.skipped};
    if (error) {
      // Chai/Postman exposes the compared values on the assertion error.
      if (error.expected !== undefined) assertion.expected = error.expected;
      if (error.actual !== undefined) assertion.actual = error.actual;
    }
    if (error || args.skipped) {
      const message = text(error && error.message || '断言被跳过');
      assertion.message = message;
      assertion.error = message;
    }
    if (result.assertions.length < 1000) result.assertions.push(assertion);
    else runtimeError = 'Too many Postman assertions (maximum 1000)';
  });
  emitter.on('request', (error, args) => {
    if (error) { runtimeError = error; return; }
    if (!args.response) return;
    // pm.sendRequest calls are part of trusted scripts, not the selected response.
    if (!args.item || args.item.id !== input.itemId) return;
    const headerMap = list => {
      const map = {};
      for (const header of (list && typeof list.toJSON === 'function' ? list.toJSON() : []) || []) {
        if (!header.disabled) map[header.key] = header.value;
      }
      return map;
    };
    if (args.request) {
      const body = args.request.body ? args.request.body.toString() : undefined;
      result.request = {method: args.request.method, url: args.request.url.toString(),
        headers: headerMap(args.request.headers),
        ...(body !== undefined ? {body: body.slice(0, MAX_BODY)} : {})};
    }
    const stream = args.response.stream || Buffer.alloc(0);
    if (stream.length > MAX_BODY) log('Response body truncated at ' + MAX_BODY + ' bytes.');
    result.response = {status: args.response.code, headers: headerMap(args.response.headers),
      body: stream.subarray(0, MAX_BODY).toString('utf8')};
  });
}

let input = '';
process.stdin.setEncoding('utf8');
process.stdin.on('data', chunk => {
  input += chunk;
  if (input.length > 16 * 1024 * 1024) finish('Input exceeds 16 MiB limit');
});
process.stdin.on('error', finish);
process.stdin.on('end', () => {
  try { run(JSON.parse(input)); } catch (error) { finish(error); }
});
