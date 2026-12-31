import { useState } from 'react';
import { Link } from 'react-router-dom';
import { Upload } from 'lucide-react';
import { errorMessage } from './domain';
import { useData, useStore } from './store';
import type { TrafficDraftResult } from './types';
import { Alert, Button, Field, Panel, SelectField, TextArea } from './ui';

/** 从 mock 录制流量（HAR / 录制数组）生成「断言待校验」骨架用例草稿，进入既有校准闭环。 */
export function TrafficImport({ active, onImported }: { active: boolean; onImported: () => void }) {
  const data = useData();
  const { mutate } = useStore();
  const [text, setText] = useState('');
  const [systemId, setSystemId] = useState('');
  const [moduleId, setModuleId] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<TrafficDraftResult | null>(null);
  const modules = data.modules.filter((m) => m.systemId === systemId);
  async function readFile(file: File | undefined) {
    if (!file) return;
    if (file.size > 20 * 1024 * 1024) {
      setError('录制文件超过 20MB，请拆分后导入。');
      return;
    }
    setError('');
    setResult(null);
    setText(await file.text());
  }
  async function submit() {
    if (busy) return;
    if (!systemId) {
      setError('请选择目标系统。');
      return;
    }
    if (!text.trim()) {
      setError('请粘贴或选择录制内容（HAR 或请求/响应数组 JSON）。');
      return;
    }
    setBusy(true);
    setError('');
    try {
      const next = await mutate<TrafficDraftResult>('/cases/drafts/from-traffic', {
        systemId,
        ...(moduleId ? { moduleId } : {}),
        text,
      });
      setResult(next);
      onImported();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  }
  return (
    <section hidden={!active} aria-label="录制流量生成用例草稿">
      <div className="grid">
        <Panel title="01 / 粘贴或选择录制内容">
          <div className="stack">
            <p className="muted text-sm">
              支持 HAR（浏览器 DevTools 导出的 log.entries）或 mock 平台录制的请求/响应数组。同一接口（方法 + 路径）的多条录制会合并成一条用例草稿。
              录制里的 Authorization / Cookie / Token 等敏感请求头会被自动丢弃，不写入用例库。
            </p>
            <Field label="录制文件（.har / .json）">
              <input
                className="file-picker"
                type="file"
                accept=".json,.har,application/json"
                onChange={(e) => void readFile(e.target.files?.[0])}
              />
            </Field>
            <TextArea
              label="或粘贴录制内容 JSON *"
              value={text}
              onChange={(value) => {
                setText(value);
                setResult(null);
                setError('');
              }}
              mono
              rows={12}
              required
              hint="HAR 的 log.entries 或请求/响应数组；同一接口（方法 + 路径）多条录制会合并成一条草稿。"
            />
          </div>
        </Panel>
        <Panel title="02 / 目标系统与生成">
          <div className="stack">
            {error && <Alert>{error}</Alert>}
            <Alert type="info">
              生成的是「断言待校验」骨架用例草稿：断言取自录制响应并给出必填、类型、枚举与边界建议，生成后先执行一次，再在用例库批量校准并移除标签才计入验收。
            </Alert>
            <SelectField
              label="目标系统 *"
              value={systemId}
              onChange={(value) => {
                setSystemId(value);
                setModuleId('');
                setResult(null);
              }}
              options={data.systems.filter((s) => !s.archived).map((s) => ({ id: s.id, name: s.name }))}
              required
            />
            <SelectField
              label="目标能力（可选）"
              value={moduleId}
              onChange={setModuleId}
              options={modules.map((m) => ({ id: m.id, name: m.name }))}
              placeholder="暂不归属能力"
            />
            <div className="inline">
              <Button variant="primary" busy={busy} disabled={!systemId || !text.trim()} onClick={() => void submit()}>
                <Upload size={14} /> 生成骨架用例草稿
              </Button>
            </div>
            {result && (
              <div className="stack">
                <Alert type="success">
                  {result.message}{' '}
                  <Link to="/cases">到用例库查看与批量校准 →</Link>
                </Alert>
                {result.skipped.length > 0 && (
                  <Alert type="warning">
                    已跳过 {result.skipped.length} 条无法识别的录制：{result.skipped.slice(0, 3).join('；')}
                    {result.skipped.length > 3 ? ' 等' : ''}
                  </Alert>
                )}
                <div className="table-scroll">
                  <table>
                    <thead>
                      <tr>
                        <th>草稿用例</th>
                        <th>请求</th>
                        <th>录制条数</th>
                        <th>建议断言</th>
                      </tr>
                    </thead>
                    <tbody>
                      {result.items.map((item) => (
                        <tr key={item.id}>
                          <td>
                            <Link to={`/cases/${item.id}`}>{item.title}</Link>
                          </td>
                          <td>
                            {item.method} {item.url}
                          </td>
                          <td>{item.recordings}</td>
                          <td>{item.assertions}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </div>
        </Panel>
      </div>
    </section>
  );
}
