/**
 * Format user-entered JSON without changing any values.
 *
 * `JSON.parse` + `JSON.stringify` would round large integers (order/payment
 * numbers often exceed Number.MAX_SAFE_INTEGER), so the pretty-printer below
 * only rewrites whitespace outside strings and keeps every literal verbatim.
 *
 * Content containing template variables ({{name}}) is always left untouched:
 * the executor resolves it later, and it may not be valid JSON yet.
 */
export type JsonFormatReason = 'empty' | 'template' | 'invalid' | 'primitive';

export interface JsonFormatResult {
  ok: boolean;
  text: string;
  changed: boolean;
  reason?: JsonFormatReason;
  message: string;
}

const TEMPLATE_VARIABLE = /\{\{[^{}]*\}\}/;
const NUMBER_BREAK = new Set([' ', '\t', '\n', '\r', ',', ']', '}']);

function unchanged(text: string, reason: JsonFormatReason, message: string): JsonFormatResult {
  return { ok: false, text, changed: false, reason, message };
}

/** Pretty-print a validated JSON document, preserving string and number lexemes. */
function prettyPrint(source: string): string {
  let index = 0;
  const pad = (depth: number) => '  '.repeat(depth);

  const skipWhitespace = () => {
    while (index < source.length && /[ \t\n\r]/.test(source[index])) index += 1;
  };

  function readString() {
    const start = index;
    index += 1;
    while (index < source.length) {
      const char = source[index];
      index += 1;
      if (char === '\\') index += 1;
      else if (char === '"') return source.slice(start, index);
    }
    throw new Error('unterminated string');
  }

  function readPrimitive() {
    const start = index;
    while (index < source.length && !NUMBER_BREAK.has(source[index])) index += 1;
    return source.slice(start, index);
  }

  function readValue(depth: number): string {
    skipWhitespace();
    const char = source[index];
    if (char === '{') return readObject(depth);
    if (char === '[') return readArray(depth);
    if (char === '"') return readString();
    if (char === 't') {
      index += 4;
      return 'true';
    }
    if (char === 'f') {
      index += 5;
      return 'false';
    }
    if (char === 'n') {
      index += 4;
      return 'null';
    }
    return readPrimitive();
  }

  function readObject(depth: number): string {
    index += 1;
    skipWhitespace();
    if (source[index] === '}') {
      index += 1;
      return '{}';
    }
    let out = '{\n';
    while (index < source.length) {
      skipWhitespace();
      const key = readString();
      skipWhitespace();
      index += 1; // ':'
      skipWhitespace();
      out += `${pad(depth + 1)}${key}: ${readValue(depth + 1)}`;
      skipWhitespace();
      if (source[index] === ',') {
        index += 1;
        out += ',\n';
        continue;
      }
      if (source[index] === '}') {
        index += 1;
        return `${out}\n${pad(depth)}}`;
      }
      throw new Error('invalid object');
    }
    throw new Error('unterminated object');
  }

  function readArray(depth: number): string {
    index += 1;
    skipWhitespace();
    if (source[index] === ']') {
      index += 1;
      return '[]';
    }
    let out = '[\n';
    while (index < source.length) {
      out += `${pad(depth + 1)}${readValue(depth + 1)}`;
      skipWhitespace();
      if (source[index] === ',') {
        index += 1;
        out += ',\n';
        continue;
      }
      if (source[index] === ']') {
        index += 1;
        return `${out}\n${pad(depth)}]`;
      }
      throw new Error('invalid array');
    }
    throw new Error('unterminated array');
  }

  const text = readValue(0);
  skipWhitespace();
  if (index !== source.length) throw new Error('trailing content');
  return text;
}

export function formatJsonText(text: string): JsonFormatResult {
  if (!text.trim()) return unchanged(text, 'empty', '内容为空。');
  if (TEMPLATE_VARIABLE.test(text)) return unchanged(text, 'template', '包含模板变量，已保持原样。');

  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch {
    return unchanged(text, 'invalid', '不是合法 JSON，已保持原样。');
  }
  if (parsed === null || typeof parsed !== 'object') {
    return unchanged(text, 'primitive', '仅对象或数组会自动格式化。');
  }

  let formatted: string;
  try {
    formatted = prettyPrint(text);
  } catch {
    return unchanged(text, 'invalid', '不是合法 JSON，已保持原样。');
  }
  if (formatted === text) return { ok: true, text, changed: false, message: '已是格式化 JSON。' };
  return { ok: true, text: formatted, changed: true, message: '已按 2 空格缩进格式化。' };
}

/** 请求体允许纯文本；只有明显像 JSON 的非法内容才值得提示。 */
export function looksLikeJson(text: string): boolean {
  const trimmed = text.trim();
  return trimmed.startsWith('{') || trimmed.startsWith('[');
}
