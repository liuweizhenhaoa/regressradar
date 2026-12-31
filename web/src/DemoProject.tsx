import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Sparkles } from 'lucide-react';
import { errorMessage } from './domain';
import { useStore } from './store';
import type { DemoProjectResult } from './types';
import { Alert, Button, Panel } from './ui';

/** 一键载入示例项目（商城订单）：新建系统/域/能力/环境/用例/场景/套件，不覆盖已有数据。 */
export function DemoProjectLoader({
  redirectTo,
  small = false,
}: {
  redirectTo?: string;
  small?: boolean;
}) {
  const { mutate, notify } = useStore();
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function load() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await mutate<DemoProjectResult>('/examples/demo', {});
      notify(result.message);
      if (redirectTo) navigate(redirectTo);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Button variant={small ? 'small' : 'primary'} busy={busy} onClick={() => void load()}>
        <Sparkles size={small ? 13 : 15} /> 一键载入示例项目
      </Button>
      {error && <Alert>{error}</Alert>}
    </>
  );
}

export function DemoProjectPanel() {
  const [loaded, setLoaded] = useState<DemoProjectResult | null>(null);
  const { mutate, notify } = useStore();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function load() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const result = await mutate<DemoProjectResult>('/examples/demo', {});
      setLoaded(result);
      notify(result.message);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <Panel title="示例项目" extra={loaded ? <span className="tag">已载入</span> : undefined}>
      <div className="stack">
        <p className="muted text-sm">
          载入一个可直接执行的「商城订单」示例项目：1 个系统、2 个能力、1 个环境、4 条用例（含数据驱动多组入参）、1 个回归场景和 1 个冒烟套件。
          示例环境指向本服务内置的演示接口 /api/demo/orders，不依赖任何外部服务；内置演示接口不会修改你的工作区数据。
        </p>
        {error && <Alert>{error}</Alert>}
        {loaded && (
          <Alert type="success">
            {loaded.message} 环境地址：{loaded.environmentBaseUrl}。可到这里体验：
            <span className="inline">
              <Link to="/suites">测试套件</Link>、
              <Link to="/cases">测试用例</Link>、
              <Link to="/coverage">覆盖看板</Link>。
            </span>
          </Alert>
        )}
        <div className="inline">
          <Button variant="primary" busy={busy} onClick={() => void load()}>
            <Sparkles size={15} /> 一键载入示例项目
          </Button>
        </div>
      </div>
    </Panel>
  );
}
