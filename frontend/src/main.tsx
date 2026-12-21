import { useEffect, useState, lazy, Suspense } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Routes, Route, Navigate, Link, useLocation, useNavigate, useParams } from 'react-router-dom';
import { Alert, Button, ConfigProvider, Drawer, Form, Input, Spin, Tag, theme } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { auth, logout, refreshSession } from './authClient';
import { errorText, json, post, readResponse, responseError } from './api';
import ChatPanel from './ChatPanel';
import { Dashboard, Library, Profile, Admin } from './Pages';
import './styles.css';
import './workstation.css';
import 'katex/dist/katex.min.css';
const AudioLab = lazy(() => import('./AudioLab'));
function Brand() { return <div className="brand"><span className="brand-mark" aria-hidden="true">ııⅠıı</span><span>AudioMind<small>MUSIC INTELLIGENCE / V1.0</small></span></div>; }
function AuthPage({ register = false }: { register?: boolean }) {
  const [busy, setBusy] = useState(false), [error, setError] = useState(''), [success, setSuccess] = useState(false);
  const navigate = useNavigate();
  async function submit(values: Record<string, string>) {
    setBusy(true); setError('');
    try {
      const reply = await fetch(`/api/v1/auth/${register ? 'register' : 'login'}`, { ...post(register ? { username: values.username, email: values.email, password: values.password } : { identifier: values.identifier, password: values.password }), credentials: 'include' });
      const body = await readResponse(reply);
      if (!reply.ok) throw Error(responseError(body, reply.status));
      if (register) { setSuccess(true); }
      else {
        const data = body && typeof body === 'object' && 'data' in body ? (body as { data?: { access_token?: string; user?: typeof auth.user } }).data : undefined;
        if (!data?.access_token || !data.user) throw Error('登录响应无效，请稍后重试');
        auth.set(data.access_token, data.user); navigate('/', { replace: true });
      }
    } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }
  return <main className="auth-layout"><section className="auth-story"><Brand /><Tag color="purple">为音乐技术探索者而建</Tag><h1>听见问题。<br />看见原理。</h1><p>从一段波形到一条可靠的知识线索，<br />让音乐理论、音频 DSP 与 AI 算法在同一工作台相遇。</p><div className="signal-visual" aria-hidden="true">{Array.from({ length: 36 }, (_, i) => <i key={i} style={{ height: `${18 + Math.abs(Math.sin(i * .65)) * 65 * Math.sin((i + 1) / 37 * Math.PI)}px` }} />)}</div><footer>基于检索证据 · 可追溯引用 · 本地音频分析</footer></section>
    <section className="auth-form"><div><small className="eyebrow">YOUR MUSIC WORKSPACE</small><h2>{register ? '创建你的工作台' : '欢迎回来'}</h2><p className="muted">{register ? '使用独立账户，保存你的探索与分析。' : '登录 AudioMind，继续你的音乐技术探索。'}</p>
      {success ? <><Alert type="success" title="注册成功" description="现在可以使用新账户登录。" /><Link to="/login">前往登录 →</Link></> : <Form layout="vertical" onFinish={submit} requiredMark={false}>
        {register ? <><Form.Item label="用户名" name="username" rules={[{ required: true, min: 3, max: 64, message: '用户名需为 3～64 个字符' }]}><Input autoComplete="username" size="large" /></Form.Item><Form.Item label="邮箱" name="email" rules={[{ required: true, type: 'email', message: '请输入有效邮箱' }]}><Input autoComplete="email" size="large" /></Form.Item></> : <Form.Item label="用户名或邮箱" name="identifier" rules={[{ required: true, message: '请输入用户名或邮箱' }]}><Input autoComplete="username" size="large" /></Form.Item>}
        <Form.Item label="密码" name="password" rules={[{ required: true, min: register ? 12 : 1, max: 128, message: register ? '密码需为 12～128 个字符' : '请输入密码' }]}><Input.Password autoComplete={register ? 'new-password' : 'current-password'} size="large" /></Form.Item>
        {register && <Form.Item label="确认密码" name="confirm" dependencies={['password']} rules={[{ required: true, message: '请确认密码' }, ({ getFieldValue }) => ({ validator(_, value) { return value === getFieldValue('password') ? Promise.resolve() : Promise.reject(Error('两次密码不一致')); } })]}><Input.Password autoComplete="new-password" size="large" /></Form.Item>}
        {error && <Alert type="error" title={error} showIcon role="alert" />}
        <Button block size="large" type="primary" htmlType="submit" loading={busy}>{register ? '创建账户' : '登录工作台'}</Button>
      </Form>}
      <p className="auth-switch">{register ? '已有账户？' : '还没有账户？'} <Link to={register ? '/login' : '/register'}>{register ? '登录' : '注册账户'}</Link></p><small className="muted">凭据由安全会话管理，无需手动配置 Token。</small>
    </div></section></main>;
}
function AudioPage() {
  const { analysisId = '' } = useParams(); const navigate = useNavigate();
  return <Suspense fallback={<Spin tip="加载音频实验室"><div className="loading-panel" /></Spin>}><AudioLab key={analysisId} token={auth.token} initialAnalysis={analysisId} onDiscuss={async id => {
    const created = await json<{ session_id: string }>(auth.token, '/sessions', post({ title: '音频分析追问', analysis_id: id }));
    navigate(`/chat/${created.session_id}`);
  }} /></Suspense>;
}
function Workspace() {
  const [menu, setMenu] = useState(false), [error, setError] = useState(''); const location = useLocation();
  useEffect(() => { setMenu(false); }, [location.pathname]);
  const links = [['/', '◈', '工作台'], ['/chat', '◌', '音乐知识问答'], ['/audio', '≋', '音频分析实验室'], ['/library', '▤', '专业知识资源'], ['/profile', '◎', '个人中心']];
  const adminLinks = [['/admin/knowledge', '▦', '知识库管理'], ['/admin/evaluation', '⌁', '检索与评估'], ['/admin/users', '♙', '用户管理'], ['/admin/jobs', '≡', '任务与审计']];
  const nav = <><Brand /><p className="nav-caption">工作空间</p><nav aria-label="工作站导航">{links.map(([to, icon, text]) => <Link key={to} to={to} className={(to === '/' ? location.pathname === '/' : location.pathname.startsWith(to)) ? 'selected' : ''}><span>{icon}</span>{text}</Link>)}{auth.user?.role === 'admin' && <><p className="nav-caption">管理工作台</p>{adminLinks.map(([to, icon, text]) => <Link key={to} to={to} className={location.pathname === to ? 'selected' : ''}><span>{icon}</span>{text}</Link>)}</>}</nav><div className="sidebar-bottom"><Tag color="cyan">开发候选语料模式</Tag><p>回答附带来源，内容尚待正式发布。</p><div className="account-line"><span className="avatar">{auth.user?.username[0]?.toUpperCase()}</span><span>{auth.user?.username}<small>{auth.user?.role === 'admin' ? '管理员' : '个人工作空间'}</small></span></div><Button block onClick={() => void logout().catch(e => setError(errorText(e)))}>退出登录</Button>{error && <p role="alert">{error}</p>}</div></>;
  return <div className="app-shell"><aside className="sidebar">{nav}</aside><Drawer title="工作站导航" placement="left" open={menu} onClose={() => setMenu(false)}><div className="drawer-nav">{nav}</div></Drawer><section className="app-main"><header className="topbar"><Button className="mobile-menu" aria-label="打开导航" onClick={() => setMenu(true)}>☰</Button><span>AudioMind <span className="topbar-divider">/</span> 音乐技术工作站</span><span className="topbar-right"><i className="status-dot" />本地工作空间 <Tag>V1.0</Tag></span></header><div className="route-content"><Routes><Route path="/" element={<Dashboard />} /><Route path="/chat/:sessionId?" element={<ChatPanel />} /><Route path="/audio/:analysisId?" element={<AudioPage />} /><Route path="/library/:documentId?" element={<Library />} /><Route path="/profile" element={<Profile />} /><Route path="/admin/:page" element={auth.user?.role === 'admin' ? <Admin /> : <div className="page"><Alert type="error" title="权限不足" description="此页面仅面向管理员。私人会话与音频始终受所有权保护。" /></div>} /><Route path="*" element={<div className="page"><h1>页面不存在</h1><Link to="/">返回工作台</Link></div>} /></Routes></div></section></div>;
}
function App() {
  const [, setVersion] = useState(0), [ready, setReady] = useState(false);
  useEffect(() => auth.subscribe(() => setVersion(v => v + 1)), []);
  useEffect(() => { void refreshSession().finally(() => setReady(true)); }, []);
  if (!ready) return <div className="boot"><Spin size="large" /><p>正在恢复安全会话…</p></div>;
  return <BrowserRouter>{auth.user ? <Routes><Route path="/login" element={<Navigate to="/" replace />} /><Route path="/register" element={<Navigate to="/" replace />} /><Route path="*" element={<Workspace key={auth.user.id} />} /></Routes> : <Routes><Route path="/register" element={<AuthPage key="register" register />} /><Route path="/login" element={<AuthPage key="login" />} /><Route path="*" element={<Navigate to="/login" replace />} /></Routes>}</BrowserRouter>;
}
createRoot(document.getElementById('root')!).render(<ConfigProvider locale={zhCN} button={{ autoInsertSpace: false }} theme={{ algorithm: theme.darkAlgorithm, token: { colorPrimary: '#A78BFA', colorInfo: '#A78BFA', colorSuccess: '#5EEAD4', colorBgBase: '#11131B', colorBgContainer: '#191C28', colorText: '#F1F5F9', colorTextSecondary: '#A5AEC0', colorBorder: '#35394A', borderRadius: 8, fontFamily: 'Inter, system-ui, "Microsoft YaHei", sans-serif' } }}><App /></ConfigProvider>);
