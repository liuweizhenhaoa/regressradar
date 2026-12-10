// OpenAPI/Swagger 导入的纯逻辑：来源校验、勾选状态与展示标签（可单测，无 DOM 依赖）。
export interface OpenApiAssertion {
  type: string;
  path?: string;
  expected?: unknown;
  op?: 'eq' | 'ne';
}
export interface OpenApiPreviewCase {
  key: string;
  title: string;
  capability: string;
  variant: string;
  method: string;
  path: string;
  priority: string;
  assertions: OpenApiAssertion[];
}
export interface OpenApiPreview {
  name: string;
  specType: string;
  source: string;
  sourceTag: string;
  fingerprint: string;
  operationCount: number;
  caseCount: number;
  capabilities: { name: string; caseCount: number; normalCount: number }[];
  environment: { name: string; baseUrl: string } | null;
  warnings: string[];
  system: { name: string; code: string; existingId: string | null; existingName: string | null; willCreate: boolean };
  cases: OpenApiPreviewCase[];
}
export interface OpenApiCommitResult {
  systemId: string;
  count: number;
  capabilityCount: number;
  scenarioIds: string[];
  environmentId: string | null;
  sourceTag: string;
  warnings?: string[];
}

export const OPENAPI_VARIANT_LABELS: Record<string, string> = {
  normal: '正常请求',
  missing: '必填缺失',
  boundary: '边界值',
  error: '常见错误码',
};
export const variantLabel = (variant: string) => OPENAPI_VARIANT_LABELS[variant] || variant;
export const specTypeLabel = (value: string) => (value === 'swagger2' ? 'Swagger 2.0' : 'OpenAPI 3.x');

export function validateOpenApiSource(text: string, url: string): string[] {
  const errors: string[] = [];
  const hasText = !!text.trim();
  const hasUrl = !!url.trim();
  if (hasText === hasUrl) errors.push('请提供文档内容或文档 URL 之一，且只能提供一个。');
  if (hasUrl) {
    let parsed: URL | null = null;
    try {
      parsed = new URL(url.trim());
    } catch {
      errors.push('URL 格式无效，请填写完整 http(s) 地址。');
    }
    if (parsed) {
      if (!['http:', 'https:'].includes(parsed.protocol)) errors.push('URL 必须是 http(s) 地址。');
      if (parsed.username || parsed.password) errors.push('URL 不能包含凭据。');
    }
  }
  if (hasText && new Blob([text]).size > 10_000_000) errors.push('文档超过 10 MB，请拆分后导入。');
  return errors;
}

export function openApiSourcePayload(text: string, url: string): { text: string } | { url: string } {
  return url.trim() ? { url: url.trim() } : { text };
}

export function toggleKey(keys: string[], key: string): string[] {
  return keys.includes(key) ? keys.filter((k) => k !== key) : [...keys, key];
}

export function groupKeys(cases: OpenApiPreviewCase[], capability: string): string[] {
  return cases.filter((c) => c.capability === capability).map((c) => c.key);
}

export function toggleGroup(keys: string[], group: string[]): string[] {
  const allSelected = group.every((key) => keys.includes(key));
  return allSelected ? keys.filter((key) => !group.includes(key)) : [...new Set([...keys, ...group])];
}

export function groupState(keys: string[], group: string[]): 'all' | 'none' | 'some' {
  const selected = group.filter((key) => keys.includes(key)).length;
  return selected === 0 ? 'none' : selected === group.length ? 'all' : 'some';
}

export function selectionSummary(cases: OpenApiPreviewCase[], keys: string[]): { total: number; normal: number } {
  const chosen = cases.filter((c) => keys.includes(c.key));
  return { total: chosen.length, normal: chosen.filter((c) => c.variant === 'normal').length };
}
