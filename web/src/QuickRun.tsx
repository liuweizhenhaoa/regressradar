import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { Zap } from 'lucide-react';
import { validateRun, runSystemIds, environmentsForRun } from './domain';
import { EnvironmentEditor } from './Environments';
import { patchRunPrefs, readRunPrefs } from './prefs';
import { PreflightNotice, usePreflight } from './preflight';
import { useAction, useData, useStore } from './store';
import { Alert, Badge, Button, Modal, SelectField, TextField } from './ui';
import type { Run, RunInput } from './types';
export interface QuickScope {
  name: string;
  changeId?: string;
  environmentId?: string;
  caseIds: string[];
  scenarioIds: string[];
}
export function QuickRun({ initial, onClose }: { initial: QuickScope; onClose: () => void }) {
  const data = useData();
  const { mutate, notify } = useStore();
  const action = useAction();
  const navigate = useNavigate();
  const prefs = readRunPrefs();
  const caseIds = initial.caseIds.filter((id) => data.cases.some((c) => c.id === id));
  const scenarioIds = initial.scenarioIds.filter((id) => data.scenarios.some((s) => s.id === id));
  const missing = initial.caseIds.length + initial.scenarioIds.length - caseIds.length - scenarioIds.length;
  const scopeEmpty = !caseIds.length && !scenarioIds.length;
  const scopeSystems = runSystemIds(data.cases, data.scenarios, caseIds, scenarioIds);
  const envOptions = environmentsForRun(data.environments, scopeSystems);
  const [name, setName] = useState(initial.name);
  const [createEnv, setCreateEnv] = useState(false);
  const [environmentId, setEnvironmentId] = useState(() => {
    if (initial.environmentId && envOptions.some((e) => e.id === initial.environmentId)) return initial.environmentId;
    return envOptions.some((e) => e.id === prefs.environmentId) ? prefs.environmentId : '';
  });
  const environment = envOptions.find((e) => e.id === environmentId);
  const preflight = usePreflight(environment, true);
  useEffect(() => {
    if (environmentId && !environment) setEnvironmentId('');
  }, [environmentId, environment]);
  const tags = [
    ...caseIds.slice(0, 4).map((id) => data.cases.find((c) => c.id === id)?.title || id),
    ...scenarioIds.slice(0, 2).map((id) => data.scenarios.find((s) => s.id === id)?.name || id),
  ];
  const submit = () =>
    action.act(async () => {
      const input: RunInput = {
        name,
        changeId: initial.changeId,
        environmentId,
        caseIds,
        scenarioIds,
        parallel: prefs.parallel,
        retries: prefs.retries,
        failFast: prefs.failFast,
      };
      const errors = validateRun(input);
      if (errors.length) throw new Error(errors.join(' '));
      if (!environment) throw new Error('所选环境已不存在或不匹配当前范围，请重新选择或创建环境。');
      if (preflight.blocked)
        throw new Error('环境连通性预检未通过：请先修复环境或点「重新预检」，确不可达时勾选「仍要创建执行」知晓风险。');
      const run = await mutate<Run>('/runs', input);
      patchRunPrefs({ environmentId, parallel: prefs.parallel, retries: prefs.retries, failFast: prefs.failFast });
      notify('回归任务已创建，开始执行');
      onClose();
      navigate(`/runs/${run.id}`);
    });
  return (
    <Modal title="快速执行 · 一步发起" onClose={onClose} busy={action.busy}>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <Alert>{action.error}</Alert>
        <fieldset className="form-section" disabled={action.busy}>
          <div className="stack">
            <div className="inline">
              <Badge>{caseIds.length} 个独立用例</Badge>
              <Badge>{scenarioIds.length} 个场景</Badge>
              <span className="text-sm muted">使用当前资产与所选环境的最新配置，不使用历史任务快照。</span>
            </div>
            {initial.changeId && (
              <p className="text-sm wrap">
                关联变更：{data.changes.find((change) => change.id === initial.changeId)?.title || initial.changeId}
              </p>
            )}
            {missing > 0 && <Alert type="warning">{missing} 个引用资产已删除，已从本次范围移除。</Alert>}
            {scopeEmpty && (
              <Alert type="warning">
                没有可执行的范围，请
                <Link to="/regression" onClick={onClose}>
                  前往回归向导
                </Link>
                选择用例与场景。
              </Alert>
            )}
            <div className="quick-scope">
              {tags.map((t) => (
                <span className="tag" key={t}>
                  {t}
                </span>
              ))}
              {caseIds.length + scenarioIds.length > tags.length && (
                <span className="muted text-sm">+{caseIds.length + scenarioIds.length - tags.length}</span>
              )}
            </div>
            <TextField label="任务名称 *" value={name} onChange={setName} required />
            <SelectField label="执行环境 *" value={environmentId} onChange={setEnvironmentId} options={envOptions} required />
            {!envOptions.length && (
              <Alert type="warning">
                {data.environments.length ? '当前范围没有匹配环境，请创建对应系统的环境或共享环境。' : '还没有环境，请先创建执行环境。'}
                <Button variant="small" onClick={() => setCreateEnv(true)}>
                  创建执行环境
                </Button>
              </Alert>
            )}
            {environment && <p className="text-sm mono wrap">目标：{environment.baseUrl || '使用用例内的绝对 URL'}</p>}
            {environment && <PreflightNotice preflight={preflight} />}
            {environment && /prod|生产|线上/i.test(environment.name) && (
              <Alert type="warning">环境名称包含生产相关字样，请确认用途与目标地址；名称本身不能证明这是生产环境。</Alert>
            )}
            {scopeSystems.length > 0 && (
              <span className="field-hint">
                已按本次范围过滤：{scopeSystems.map((id) => data.systems.find((s) => s.id === id)?.name || id).join('、')} 的环境 +
                共享环境。
              </span>
            )}
            <Alert type="warning">
              执行将访问所选环境，可能产生真实业务数据。沿用上次执行配置：并行 {prefs.parallel} · 重试 {prefs.retries} 次 ·{' '}
              {prefs.failFast ? '失败即停' : '失败继续'}。
            </Alert>
          </div>
        </fieldset>
        <div className="modal-footer">
          <Button onClick={onClose} disabled={action.busy}>
            取消
          </Button>
          <Button type="submit" variant="primary" busy={action.busy} disabled={!environment || scopeEmpty || preflight.blocked}>
            <Zap size={14} />
            开始执行
          </Button>
        </div>
      </form>
      {createEnv && (
        <EnvironmentEditor
          onClose={() => setCreateEnv(false)}
          onSaved={(env) => {
            if (!scopeSystems.length || !env.systemId || scopeSystems.includes(env.systemId)) setEnvironmentId(env.id);
            else action.setError('新环境不匹配当前范围，请选择对应系统或共享环境。');
            setCreateEnv(false);
          }}
        />
      )}
    </Modal>
  );
}
