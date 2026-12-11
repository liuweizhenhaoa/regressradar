import { Link } from 'react-router-dom';
import { BookOpen, KeyRound, Route } from 'lucide-react';
import { Modal } from './ui';
const glossary = [
  { term: '系统', to: '/systems', text: '你们的一个服务或应用，例如「订单服务」。一切资产都挂在系统下。' },
  { term: '域', to: '/systems', text: '系统内的业务边界，例如「交易域」「支付域」。域下面挂能力，便于按业务组织资产。' },
  {
    term: '能力',
    to: '/systems',
    text: '域里一个可独立验证的功能，例如「下单」「余额支付」，并登记对应代码目录。变更分析靠它定位影响范围。',
  },
  {
    term: '分支用例',
    to: '/cases',
    text: '能力的一种业务情形，例如「余额支付成功」「余额不足」。一个分支用例验证一个行为，可手写或导入 Postman。',
  },
  {
    term: '回归场景（组合）',
    to: '/scenarios',
    text: '把能力按顺序组合成业务流程：每一步选一个能力的分支用例，例如「登录 → 下单 → 支付」，前一步响应可传给下一步。',
  },
  { term: '变更', to: '/changes', text: '一次代码改动的记录：粘贴 Diff 或说明改动能力，平台据此推荐回归范围。' },
  {
    term: '执行环境',
    to: '/environments',
    text: '测试打向哪里：服务地址、变量与密钥。可归属某个系统；发起回归时候选只含范围系统的环境与共享环境。密钥只存服务端，页面不回显。',
  },
  { term: '影响关系', to: '/impact', text: '系统、域、能力、分支用例之间的真实关联图，回答「改这里会波及哪些测试」。' },
  { term: '执行记录', to: '/runs', text: '每次回归的进度与结果，可看断言、响应、日志，并下载 HTML / JSON / MD 报告。' },
];
export function HelpDialog({ onClose }: { onClose: () => void }) {
  return (
    <Modal title="新手指南 · 3 分钟了解 RegressRadar" onClose={onClose}>
      <div className="stack">
        <section className="help-section">
          <h3>
            <Route size={15} />
            回归测试怎么跑
          </h3>
          <ol className="help-flow">
            <li>
              <strong>登记资产</strong> — 在
              <Link to="/systems" onClick={onClose}>
                系统 · 域 · 能力
              </Link>
              按「系统 → 域 → 能力」建立结构并登记代码目录。
            </li>
            <li>
              <strong>准备分支用例</strong> — 在
              <Link to="/cases" onClick={onClose}>
                测试用例
              </Link>
              为能力新建分支用例，或
              <Link to="/import" onClick={onClose}>
                导入 Postman
              </Link>
              ；需要跨能力链路时组合成
              <Link to="/scenarios" onClick={onClose}>
                回归场景
              </Link>
              。
            </li>
            <li>
              <strong>配置环境</strong> — 在
              <Link to="/environments" onClick={onClose}>
                环境管理
              </Link>
              填写目标地址、变量与密钥。
            </li>
            <li>
              <strong>发起回归</strong> — 在
              <Link to="/changes" onClick={onClose}>
                变更管理
              </Link>
              登记本次改动，然后
              <Link to="/regression" onClick={onClose}>
                发起回归
              </Link>
              ：分析影响 → 选择范围 → 真实执行，结果在
              <Link to="/runs" onClick={onClose}>
                执行记录
              </Link>
              查看。
            </li>
          </ol>
        </section>
        <section className="help-section">
          <h3>
            <BookOpen size={15} />
            核心概念速查
          </h3>
          <div className="help-grid">
            {glossary.map((g) => (
              <Link className="help-item" key={g.term} to={g.to} onClick={onClose}>
                <strong>{g.term}</strong>
                {g.text}
              </Link>
            ))}
          </div>
        </section>
        <section className="help-section">
          <h3>
            <KeyRound size={15} />
            变量与密钥怎么写
          </h3>
          <div className="stack">
            <p className="text-sm muted">
              用例里的 <span className="mono">{'{{变量名}}'}</span>{' '}
              会在执行时替换：普通变量来自所选环境，或来自场景前序步骤的「响应变量提取」（例如登录提取 token，下单引用{' '}
              <span className="mono">{'{{token}}'}</span>）。
            </p>
            <p className="text-sm muted">
              密码等敏感值请先存入环境密钥，用例中只写 <span className="mono">{'{{secret}}'}</span>{' '}
              引用，不要填写明文；密钥仅保存在服务端，读取时不回显。
            </p>
            <p className="text-sm muted">
              需要「每次执行都不一样」的值（当前时间、唯一单号、随机字符串）时，用内置动态变量：
              <span className="mono">{'{{$timestamp}}'}</span> 当前时间（Unix 秒）、<span className="mono">{'{{$isoTimestamp}}'}</span> UTC
              时间字符串、<span className="mono">{'{{$uuid}}'}</span> 随机 UUID、<span className="mono">{'{{$randomString(8)}}'}</span>{' '}
              随机字母数字（默认 8 位）、<span className="mono">{'{{$sha256(变量名)}}'}</span> 对变量解析后的值做 SHA-256
              （变量值可再引用动态变量，同一请求内取值一致，适合回调签名）。执行时自动生成，同一请求内同一占位符取值一致，无需在环境配置。在请求 URL / 请求头 / 请求体里输入{' '}
              <span className="mono">{'{{'}</span> 会弹出补全候选（动态变量、上游提取的变量、环境变量与密钥名），继续输入可过滤，↑↓
              选择、Enter 插入。
            </p>
          </div>
        </section>
        <p className="text-sm muted">企业身份、角色权限与操作审计已预留接口，将在公司权限体系集成阶段接入。</p>
      </div>
    </Modal>
  );
}
