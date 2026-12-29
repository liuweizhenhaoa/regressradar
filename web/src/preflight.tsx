import { useEffect, useState } from 'react';
import { errorMessage, preflightBlocksSubmit, preflightStatus } from './domain';
import { useStore } from './store';
import { Alert, Button } from './ui';
import type { Environment, EnvironmentProbe } from './types';

// 执行前自动连通性预检：进入执行配置（或打开快速执行）且选中带基础地址的环境时，
// 自动调用只读 probe 端点；不可达时须显式勾选知晓风险才放行提交。
// 预检请求本身失败（如后端暂不可用）不阻断执行，只提示稍后重试。
// baseUrlOverride 供「按原快照重试」对准历史快照地址：带覆盖的探测不持久化摘要。
export function usePreflight(environment: Environment | undefined, active: boolean, baseUrlOverride?: string) {
  const { mutate } = useStore();
  const [probe, setProbe] = useState<EnvironmentProbe | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [acknowledged, setAcknowledged] = useState(false);
  const [nonce, setNonce] = useState(0);
  const envId = environment?.id || '';
  const baseUrl = baseUrlOverride || environment?.baseUrl || '';
  useEffect(() => {
    setProbe(null);
    setError('');
    setAcknowledged(false);
    if (!active || !envId || !baseUrl) {
      setBusy(false);
      return;
    }
    let alive = true;
    setBusy(true);
    void (async () => {
      try {
        const result = await mutate<EnvironmentProbe>(
          `/environments/${encodeURIComponent(envId)}/probe`,
          baseUrlOverride ? { baseUrl: baseUrlOverride } : undefined,
          'POST',
        );
        if (alive) setProbe(result);
      } catch (e) {
        if (alive) setError(errorMessage(e));
      } finally {
        if (alive) setBusy(false);
      }
    })();
    return () => {
      alive = false;
    };
    // mutate 会顺带刷新 bootstrap；依赖只取环境标识与地址，避免刷新引发重复探测。
  }, [envId, baseUrl, baseUrlOverride, active, nonce]);
  // 未激活（弹窗未开/步骤未到/环境记录缺失）不参与门禁，恒为 skip。
  const status = active ? preflightStatus(baseUrl, busy, probe, error) : 'skip';
  return {
    status,
    probe,
    error,
    busy,
    acknowledged,
    setAcknowledged,
    blocked: preflightBlocksSubmit(status, acknowledged),
    recheck: () => setNonce((n) => n + 1),
  };
}

export type Preflight = ReturnType<typeof usePreflight>;

export function PreflightNotice({ preflight }: { preflight: Preflight }) {
  const { status, probe, error, busy, acknowledged, setAcknowledged, recheck } = preflight;
  if (status === 'skip')
    return <p className="text-sm muted">该环境未配置基础地址，将使用用例内绝对 URL，跳过连通性预检。</p>;
  if (status === 'checking') return <p className="text-sm muted">正在预检环境连通性…</p>;
  if (status === 'ok' && probe)
    return (
      <p className="text-sm">
        连通性预检通过：HTTP {probe.status} · {probe.latencyMs} ms。任何 HTTP 响应都说明网络可达；401/404 等属业务状态码。
      </p>
    );
  if (status === 'unknown')
    return <Alert type="info">连通性预检未完成：{error}。不影响执行；可稍后在环境管理页重试。</Alert>;
  return (
    <Alert
      type="warning"
      action={
        <Button variant="small" busy={busy} onClick={recheck}>
          重新预检
        </Button>
      }
    >
      <div className="stack">
        <span>{probe?.message || '无法连通目标地址：请确认目标服务已启动、端口正确。'}</span>
        <label className="check">
          <input type="checkbox" checked={acknowledged} onChange={(e) => setAcknowledged(e.target.checked)} />
          我已知晓环境不可达，仍要创建执行（结果可能全部失败）
        </label>
      </div>
    </Alert>
  );
}