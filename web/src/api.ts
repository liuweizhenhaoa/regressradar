import { errorMessage } from './domain.ts';
interface ApiOptions {
  method?: string;
  body?: unknown;
  signal?: AbortSignal;
}
export async function api<T>(path: string, options: ApiOptions = {}): Promise<T> {
  const response = await fetch(`/api${path}`, {
    method: options.method || 'GET',
    signal: options.signal,
    headers: { Accept: 'application/json', ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    ...(options.body !== undefined ? { body: JSON.stringify(options.body) } : {}),
  });
  const text = await response.text();
  let data: unknown;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    throw new Error(`后端响应不是有效 JSON（HTTP ${response.status}），请检查 API 服务。`);
  }
  if (!response.ok) throw new Error(data ? errorMessage(data) : `请求失败（HTTP ${response.status}）`);
  return data as T;
}
export async function downloadReport(id: string, format: 'html' | 'json' | 'md') {
  const response = await fetch(`/api/runs/${encodeURIComponent(id)}/report?format=${format}`);
  if (!response.ok) {
    let detail: unknown;
    try {
      detail = await response.json();
    } catch {
      detail = new Error(`报告下载失败（HTTP ${response.status}）`);
    }
    throw new Error(errorMessage(detail));
  }
  const url = URL.createObjectURL(await response.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = `regress-radar-${id}.${format}`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
