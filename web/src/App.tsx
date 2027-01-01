import { Component, Fragment, useEffect, useRef, useState } from 'react';
import type { ErrorInfo, ReactNode } from 'react';
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate, useNavigationType } from 'react-router-dom';
import {
  Activity,
  Boxes,
  CircleHelp,
  Database,
  FileCheck2,
  FileDiff,
  Gauge,
  GitBranch,
  Globe2,
  HardDrive,
  LayoutDashboard,
  ListChecks,
  Menu,
  Moon,
  Network,
  Play,
  Radar,
  RefreshCw,
  Search,
  Send,
  Settings,
  ShieldCheck,
  Sun,
  Upload,
} from 'lucide-react';
import { api } from './api';
import { HelpDialog } from './Help';
import { CasesPage, CaseDetail } from './Cases';
import { ChangeDetail, ChangesPage } from './Changes';
import { CoveragePage } from './Coverage';
import { EnvironmentsPage } from './Environments';
import { GatePage } from './GateHistory';
import { ImpactPage } from './Impact';
import { ImportPostmanPage } from './ImportPostman';
import { OverviewPage } from './Overview';
import { QuickRequestPage } from './QuickRequest';
import { RegressionPage } from './Regression';
import { RunDetail, RunsPage } from './Runs';
import { ScenarioDetail, ScenariosPage } from './Scenarios';
import { SettingsPage } from './Settings';
import { SuitesPage } from './Suites';
import { CapabilityDetail, SystemsPage } from './Systems';
import { useStore } from './store';
import { crossPlatformTargetPath, hasCrossPlatformContext, readCrossPlatformQuery } from './crossPlatform.ts';
import { errorMessage, nextHitIndex, searchAssets } from './domain';
import type { RunPage } from './types';
import { Alert, Button, Empty, Loading } from './ui';
class ErrorBoundary extends Component<{ children: ReactNode }, { error: string }> {
  state = { error: '' };
  static getDerivedStateFromError(error: Error) {
    return { error: error.message };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('工作区渲染错误', error, info);
  }
  render() {
    return this.state.error ? (
      <div className="stack">
        <Alert>页面无法显示：{this.state.error}</Alert>
        <Button onClick={() => window.location.reload()}>重新加载工作区</Button>
      </div>
    ) : (
      this.props.children
    );
  }
}
const nav = [
  { to: '/', label: '工作台概览', icon: LayoutDashboard, group: '验证工作' },
  { to: '/changes', label: '变更管理', icon: FileDiff },
  { to: '/regression', label: '发起回归', icon: Play },
  { to: '/quick', label: '接口快速测', icon: Send },
  { to: '/runs', label: '执行记录', icon: Activity, count: 'runs' },
  { to: '/ci/gate', label: '门禁记录', icon: ShieldCheck },
  { to: '/coverage', label: '覆盖看板', icon: Gauge },
  { to: '/systems', label: '系统 · 域 · 能力', icon: Boxes, group: '测试资产' },
  { to: '/cases', label: '测试用例', icon: FileCheck2, count: 'cases' },
  { to: '/scenarios', label: '回归场景', icon: GitBranch, count: 'scenarios' },
  { to: '/suites', label: '测试套件', icon: ListChecks, count: 'suites' },
  { to: '/impact', label: '影响关系', icon: Network },
  { to: '/import', label: '导入测试资产', icon: Upload },
  { to: '/environments', label: '环境管理', icon: Globe2, group: '工作区配置' },
  { to: '/settings', label: '工作区设置', icon: Settings },
] as const;
export function App() {
  const { data, loading, error, refresh, refreshing, updateCrossPlatform } = useStore();
  const location = useLocation();
  const navigate = useNavigate();
  const appliedDeepLinkSearch = useRef<string | null>(null);
  // 接收端：任意页面收到 batch / traceId / runId 时写入全局上下文；缺失字段忽略。
  useEffect(() => {
    if (appliedDeepLinkSearch.current === location.search) return;
    appliedDeepLinkSearch.current = location.search;
    const incoming = readCrossPlatformQuery(location.search);
    if (!hasCrossPlatformContext(incoming)) return;
    updateCrossPlatform(incoming);
  }, [location.search, updateCrossPlatform]);
  // 根路由收到深链后跳到对应业务页面：runId → 执行详情，batch / traceId → 执行记录。
  useEffect(() => {
    if (location.pathname !== '/') return;
    const incoming = readCrossPlatformQuery(location.search);
    if (!hasCrossPlatformContext(incoming)) return;
    navigate(crossPlatformTargetPath(incoming), { replace: true });
  }, [location.pathname, location.search, navigate]);
  const [open, setOpen] = useState(false);
  const [help, setHelp] = useState(false);
  const [query, setQuery] = useState('');
  const [healthy, setHealthy] = useState<boolean | null>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const [mobile, setMobile] = useState(() => window.matchMedia('(max-width: 900px)').matches);
  const [searchOpen, setSearchOpen] = useState(false);
  const q = query.trim().toLowerCase();
  const [runSearch, setRunSearch] = useState<{ query: string; items: RunPage['items']; total: number; error: string; loading: boolean }>({
    query: '',
    items: [],
    total: 0,
    error: '',
    loading: false,
  });
  const [searchRetry, setSearchRetry] = useState(0);
  useEffect(() => {
    if (!q || !searchOpen) return;
    const controller = new AbortController();
    setRunSearch({ query: q, items: [], total: 0, error: '', loading: true });
    const timer = setTimeout(() => {
      void api<RunPage>(`/runs?limit=4&q=${encodeURIComponent(q)}`, { signal: controller.signal })
        .then((page) => {
          if (!controller.signal.aborted) setRunSearch({ query: q, items: page.items, total: page.total, error: '', loading: false });
        })
        .catch((error) => {
          if (!controller.signal.aborted) setRunSearch({ query: q, items: [], total: 0, error: errorMessage(error), loading: false });
        });
    }, 250);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [q, searchOpen, searchRetry]);
  const hits = q && data ? { ...searchAssets(data, q), runs: runSearch.query === q ? runSearch.items : [] } : null;
  const [hitPath, setHitPath] = useState('');
  const flatHits = hits
    ? [
        ...hits.capabilities.map((m) => `/capabilities/${m.id}`),
        ...hits.cases.map((c) => `/cases/${c.id}`),
        ...hits.scenarios.map((s) => `/scenarios/${s.id}`),
        ...hits.runs.map((r) => `/runs/${r.id}`),
        ...hits.changes.map((c) => `/changes/${c.id}`),
      ]
    : [];
  const hitIndex = flatHits.indexOf(hitPath);
  const hitTotal = flatHits.length;
  const searchLoading = !!q && (runSearch.query !== q || runSearch.loading);
  const hitProps = (path: string) => {
    const idx = flatHits.indexOf(path);
    return { id: `search-hit-${idx}`, className: `search-hit ${idx === hitIndex ? 'active' : ''}` };
  };
  const goHit = (path: string) => {
    navigate(path);
    setQuery('');
    setSearchOpen(false);
    setHitPath('');
  };
  const [theme, setTheme] = useState<'light' | 'dark'>(() => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'));
  const toggleTheme = () =>
    setTheme((t) => {
      const next = t === 'dark' ? 'light' : 'dark';
      document.documentElement.dataset.theme = next;
      localStorage.setItem('radar-theme', next);
      return next;
    });
  useEffect(() => {
    const media = window.matchMedia('(max-width: 900px)');
    const update = () => {
      setMobile(media.matches);
      if (!media.matches) setOpen(false);
    };
    media.addEventListener('change', update);
    return () => media.removeEventListener('change', update);
  }, []);
  const navigationType = useNavigationType();
  const scrollPositions = useRef<Record<string, number>>({});
  const scrollContext = useRef('');
  useEffect(() => {
    setOpen(false);
    // History keys are absent on entries created before the first router navigation,
    // so key positions by URL instead to survive POP back to the initial entry.
    const key = location.pathname + location.search;
    // 仅列表选中项（?sel=）变化时不重置滚动：选中行不应把长列表拉回顶部。
    const contextParams = new URLSearchParams(location.search);
    contextParams.delete('sel');
    const context = `${location.pathname}?${contextParams.toString()}`;
    const sameContext = scrollContext.current === context;
    scrollContext.current = context;
    let timer: ReturnType<typeof setTimeout>;
    // Cleanup runs after the next route's DOM commit, when the browser has already
    // clamped scrollY to the shorter document; trust the last scroll event instead.
    let last = scrollPositions.current[key] ?? 0;
    if (navigationType === 'POP') {
      // List pages remount into a loading state; retry until the document is tall enough.
      const target = last;
      let tries = 0;
      const attempt = () => {
        window.scrollTo({ top: target });
        if (window.scrollY < target - 4 && tries++ < 30) timer = setTimeout(attempt, 50);
      };
      attempt();
    } else if (!sameContext) window.scrollTo({ top: 0 });
    const save = () => {
      last = window.scrollY;
      scrollPositions.current[key] = last;
    };
    window.addEventListener('scroll', save, { passive: true });
    return () => {
      clearTimeout(timer);
      scrollPositions.current[key] = last;
      window.removeEventListener('scroll', save);
    };
  }, [location, navigationType]);
  useEffect(() => {
    const fn = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key === 'k') {
        event.preventDefault();
        searchRef.current?.focus();
      }
      if (event.key === 'Escape') {
        setOpen(false);
        // 行内「更多操作」等表格内折叠：Esc 一次收起，不必逐个点回去。
        // 对话框、搜索建议、右栏详情各自有更近的处理者时不抢 Esc。
        const inSearch = (event.target as HTMLElement | null)?.closest?.('.topbar-search');
        if (!inSearch && !document.querySelector('dialog[open], .search-pop')) {
          const folds = document.querySelectorAll<HTMLDetailsElement>('tbody details[open]');
          if (folds.length) {
            event.preventDefault();
            folds.forEach((fold) => {
              fold.open = false;
            });
          }
        }
      }
    };
    window.addEventListener('keydown', fn);
    return () => window.removeEventListener('keydown', fn);
  }, []);
  useEffect(() => {
    const controller = new AbortController();
    const check = async () => {
      try {
        await api('/health', { signal: controller.signal });
        if (!controller.signal.aborted) setHealthy(true);
      } catch {
        if (!controller.signal.aborted) setHealthy(false);
      }
    };
    void check();
    const timer = setInterval(check, 30000);
    return () => {
      controller.abort();
      clearInterval(timer);
    };
  }, []);
  useEffect(() => {
    if (!open || !mobile) return;
    const trigger = document.querySelector<HTMLElement>('.menu-button');
    document.querySelector<HTMLElement>('.sidebar .nav-link')?.focus();
    const containFocus = (event: KeyboardEvent) => {
      if (event.key !== 'Tab') return;
      const controls = Array.from(document.querySelectorAll<HTMLElement>('.mobile-scrim, .sidebar a[href]'));
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (!controls.includes(document.activeElement as HTMLElement)) {
        event.preventDefault();
        first?.focus();
      } else if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first?.focus();
      }
    };
    window.addEventListener('keydown', containFocus);
    return () => {
      window.removeEventListener('keydown', containFocus);
      trigger?.focus({ preventScroll: true });
    };
  }, [open, mobile]);
  const entryHost = window.location.host || (data?.mode === 'standalone' ? '127.0.0.1:8767' : '127.0.0.1:8765');
  const standalone = data?.mode === 'standalone';
  const usesPostgres = data?.database === 'postgresql' || (data?.database !== 'sqlite' && standalone);
  return (
    <>
      <a className="skip-link" href="#main" inert={mobile && open}>
        跳到主要内容
      </a>
      <div className="app-bg" />
      <button
        className={`mobile-scrim ${open ? 'open' : ''}`}
        aria-label="关闭导航菜单"
        onClick={() => setOpen(false)}
        tabIndex={open ? 0 : -1}
      />
      <aside className={`sidebar ${open ? 'open' : ''}`} aria-label="工作区导航" inert={mobile && !open}>
        <Link className="brand" to="/">
          <Radar size={33} strokeWidth={1.5} />
          <div>
            <div className="brand-name">
              Regress<em>Radar</em>
            </div>
            <div className="brand-sub">回归测试 · 工程工作台</div>
          </div>
        </Link>
        <nav className="nav">
          {nav.map((n) => (
            <Fragment key={n.to}>
              {'group' in n && <div className="nav-label">{n.group}</div>}
              <NavLink to={n.to} end={n.to === '/'} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`}>
                <n.icon size={16} />
                {n.label}
                {'count' in n && data && (
                  <span className="nav-count">{n.count === 'runs' ? data.runCounts.total : (data[n.count] || []).length}</span>
                )}
              </NavLink>
            </Fragment>
          ))}
        </nav>
        <div className="sidebar-foot">
          <p>企业身份 / 权限 / 审计 · 预留</p>
        </div>
      </aside>
      <div className="main-shell" inert={mobile && open}>
        <div className="topbar">
          <Button
            className="menu-button"
            variant="ghost icon"
            aria-label="打开导航菜单"
            aria-expanded={open}
            onClick={() => setOpen((v) => !v)}
          >
            <Menu size={18} />
          </Button>
          <form
            className="topbar-search"
            role="search"
            onBlur={(e) => {
              if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setSearchOpen(false);
            }}
            onSubmit={(e) => {
              e.preventDefault();
              if (flatHits.length) goHit(flatHits[Math.max(0, hitIndex)] || flatHits[0]);
              else setSearchOpen(true);
            }}
          >
            <Search size={15} />
            <input
              ref={searchRef}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setSearchOpen(true);
                setHitPath('');
              }}
              onFocus={() => setSearchOpen(true)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setSearchOpen(false);
                if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && searchOpen && hitTotal) {
                  e.preventDefault();
                  setHitPath(flatHits[nextHitIndex(e.key as 'ArrowDown' | 'ArrowUp', hitIndex, hitTotal)]);
                }
                if (e.key === 'Enter' && searchOpen && hitIndex >= 0 && flatHits[hitIndex]) {
                  e.preventDefault();
                  goHit(flatHits[hitIndex]);
                }
              }}
              placeholder="搜索能力、用例、历史任务…"
              aria-label="搜索能力、用例、场景、历史任务、变更"
              aria-expanded={searchOpen && !!hits}
              aria-controls={searchOpen && hits ? 'workspace-search-results' : undefined}
              aria-activedescendant={searchOpen && hitIndex >= 0 ? `search-hit-${hitIndex}` : undefined}
            />
            <kbd className="text-sm">⌘K</kbd>
            {searchOpen && hits && (
              <div className="search-pop" id="workspace-search-results" aria-label="搜索建议">
                {hitTotal ? (
                  <>
                    {hits.capabilities.length > 0 && (
                      <div className="search-group">
                        <span className="search-group-label">能力 · 按系统与域查找</span>
                        {hits.capabilities.map((m) => (
                          <button
                            type="button"
                            key={m.id}
                            {...hitProps(`/capabilities/${m.id}`)}
                            onClick={() => goHit(`/capabilities/${m.id}`)}
                          >
                            <span className="search-hit-title">{m.name}</span>
                            <span className="text-sm muted">{data?.systems.find((s) => s.id === m.systemId)?.name}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {hits.cases.length > 0 && (
                      <div className="search-group">
                        <span className="search-group-label">用例</span>
                        {hits.cases.map((c) => (
                          <button type="button" key={c.id} {...hitProps(`/cases/${c.id}`)} onClick={() => goHit(`/cases/${c.id}`)}>
                            <span className="search-hit-title">{c.title}</span>
                            <span className="tag">{c.priority}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {hits.scenarios.length > 0 && (
                      <div className="search-group">
                        <span className="search-group-label">场景</span>
                        {hits.scenarios.map((s) => (
                          <button type="button" key={s.id} {...hitProps(`/scenarios/${s.id}`)} onClick={() => goHit(`/scenarios/${s.id}`)}>
                            <span className="search-hit-title">{s.name}</span>
                            <span className="tag">{s.steps.length} 步</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {hits.runs.length > 0 && (
                      <div className="search-group">
                        <span className="search-group-label">执行记录</span>
                        {hits.runs.map((r) => (
                          <button type="button" key={r.id} {...hitProps(`/runs/${r.id}`)} onClick={() => goHit(`/runs/${r.id}`)}>
                            <span className="search-hit-title">{r.name}</span>
                            <span className="tag">{r.status}</span>
                          </button>
                        ))}
                      </div>
                    )}
                    {hits.changes.length > 0 && (
                      <div className="search-group">
                        <span className="search-group-label">变更</span>
                        {hits.changes.map((c) => (
                          <button type="button" key={c.id} {...hitProps(`/changes/${c.id}`)} onClick={() => goHit(`/changes/${c.id}`)}>
                            <span className="search-hit-title">{c.title}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </>
                ) : !searchLoading && !runSearch.error ? (
                  <p className="search-empty">没有匹配结果，请换一个名称、标签或 ID。</p>
                ) : null}
                {searchLoading && (
                  <p className="search-empty" role="status">
                    正在搜索完整执行历史…
                  </p>
                )}
                {runSearch.query === q && runSearch.error && (
                  <Alert
                    action={
                      <Button variant="small" onClick={() => setSearchRetry((n) => n + 1)}>
                        重试
                      </Button>
                    }
                  >
                    历史任务搜索失败：{runSearch.error}
                  </Alert>
                )}
                <div className="search-footer">
                  <Link to={`/cases?q=${encodeURIComponent(q)}`} onClick={() => setSearchOpen(false)}>
                    在用例库中查看
                  </Link>
                  <Link to={`/runs?q=${encodeURIComponent(q)}`} onClick={() => setSearchOpen(false)}>
                    全部历史匹配{runSearch.query === q && !runSearch.loading && !runSearch.error ? `（${runSearch.total}）` : ''}
                  </Link>
                </div>
              </div>
            )}
          </form>
          <div className="topbar-status">
            <span className={`dot ${healthy ? 'online' : healthy === false ? 'offline' : ''}`} />
            <span>{healthy === null ? '连接中' : healthy ? 'API 在线' : 'API 离线'}</span>
          </div>
          <Button variant="ghost icon" aria-label="打开新手指南" title="新手指南" onClick={() => setHelp(true)}>
            <CircleHelp size={15} />
          </Button>
          <Button
            variant="ghost icon"
            aria-label={theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'}
            title={theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'}
            onClick={toggleTheme}
          >
            {theme === 'dark' ? <Sun size={15} /> : <Moon size={15} />}
          </Button>
          <Button variant="ghost icon" aria-label="刷新工作区数据" title="刷新工作区数据" busy={refreshing} onClick={() => void refresh()}>
            {!refreshing && <RefreshCw size={15} />}
          </Button>
        </div>
        <div className={`mode-banner ${standalone ? 'standalone' : 'local'}`} role="status" aria-label="当前工作区连接、存储与入口">
          <span className="mode-name">
            {usesPostgres ? <Database size={13} /> : <HardDrive size={13} />}
            {data ? (standalone ? '独立部署工作区' : '本地工作区') : '正在连接工作区'}
          </span>
          <span className="mode-sep" aria-hidden="true">
            /
          </span>
          <span>
            <span className="mode-key">存储</span> {data ? (usesPostgres ? '容器 PostgreSQL' : '本地 SQLite') : '待确认'}
          </span>
          <span className="mode-sep" aria-hidden="true">
            /
          </span>
          <span>
            <span className="mode-key">入口</span>{' '}
            <code className="mode-endpoint" title="当前浏览器访问的工作区地址">
              {entryHost}
            </code>
          </span>
          <span className="mode-banner-note">两套工作区数据互不相通，请固定在一个入口操作</span>
        </div>
        <main className="content" id="main" tabIndex={-1}>
          <ErrorBoundary key={location.pathname}>
            {loading ? (
              <Loading />
            ) : !data ? (
              <div className="stack">
                <Alert>{error || '无法连接工作区。'}</Alert>
                <Button onClick={() => void refresh()} busy={refreshing}>
                  重新连接后端
                </Button>
              </div>
            ) : (
              <>
                {error && (
                  <div className="banner">
                    <Alert
                      action={
                        <Button variant="small" onClick={() => void refresh()}>
                          重试同步
                        </Button>
                      }
                    >
                      工作区刷新失败，当前展示上次数据：{error}
                    </Alert>
                  </div>
                )}
                <Routes>
                  <Route path="/" element={<OverviewPage />} />
                  <Route path="/overview" element={<Navigate to="/" replace />} />
                  <Route path="/systems" element={<SystemsPage />} />
                  <Route path="/coverage" element={<CoveragePage />} />
                  <Route path="/modules" element={<SystemsPage />} />
                  <Route path="/capabilities/:id" element={<CapabilityDetail />} />
                  <Route path="/cases" element={<CasesPage />} />
                  <Route path="/cases/:id" element={<CaseDetail />} />
                  <Route path="/scenarios" element={<ScenariosPage />} />
                  <Route path="/scenarios/:id" element={<ScenarioDetail />} />
                  <Route path="/suites" element={<SuitesPage />} />
                  <Route path="/environments" element={<EnvironmentsPage />} />
                  <Route path="/changes" element={<ChangesPage />} />
                  <Route path="/changes/:id" element={<ChangeDetail />} />
                  <Route path="/impact" element={<ImpactPage />} />
                  <Route path="/regression" element={<RegressionPage />} />
                  <Route path="/quick" element={<QuickRequestPage />} />
                  <Route path="/runs" element={<RunsPage />} />
                  <Route path="/runs/:id" element={<RunDetail />} />
                  <Route path="/ci/gate" element={<GatePage />} />
                  <Route path="/settings" element={<SettingsPage />} />
                  <Route path="/import" element={<ImportPostmanPage />} />
                  <Route
                    path="*"
                    element={
                      <Empty
                        title="页面不存在"
                        action={
                          <Link className="btn" to="/">
                            返回工作台
                          </Link>
                        }
                      />
                    }
                  />
                </Routes>
              </>
            )}
          </ErrorBoundary>
        </main>
      </div>
      {help && <HelpDialog onClose={() => setHelp(false)} />}
    </>
  );
}
