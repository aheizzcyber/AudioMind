import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Alert, Button, Empty, Form, Input, Select, Spin, Table, Tabs, Tag } from 'antd';
import { auth } from './authClient';
import { authorized, errorText, json, post } from './api';
import type { Session } from './ChatPanel';
import { EvaluationResults } from './EvaluationResults';

type Row = Record<string, string | number>;
function useData<T>(path: string) {
  const [data, setData] = useState<T | null>(null), [error, setError] = useState(''), [loading, setLoading] = useState(true), [tick, setTick] = useState(0);
  useEffect(() => { const cancel = new AbortController(); setLoading(true); setError(''); setData(null); void json<T>(auth.token, path, { signal: cancel.signal }).then(v => { if (!cancel.signal.aborted) setData(v); }).catch(e => { if (!cancel.signal.aborted) setError(errorText(e)); }).finally(() => { if (!cancel.signal.aborted) setLoading(false); }); return () => cancel.abort(); }, [path, tick]);
  return { data, error, loading, reload: () => setTick(v => v + 1) };
}
function ErrorNotice({ error, retry }: { error: string; retry: () => void }) { return error ? <Alert type="error" title={error} action={<Button onClick={retry}>重试</Button>} showIcon /> : null; }
function Heading({ overline, title, text }: { overline: string; title: string; text: string }) { return <div className="page-heading"><small className="eyebrow">{overline}</small><h1>{title}</h1><p>{text}</p></div>; }
export function Dashboard() {
  const sessions = useData<{ items: Session[] }>('/sessions'), analyses = useData<{ items: Row[] }>('/audio/analyses'), library = useData<{ total: number }>('/knowledge/documents');
  const [health, setHealth] = useState<{ components: Record<string, string>; readiness: string } | null>(null), [healthError, setHealthError] = useState('');
  async function check() { try { const reply = await fetch('/api/v1/health', { cache: 'no-store' }); setHealth((await reply.json()).data); setHealthError(''); } catch { setHealthError('服务状态读取失败'); } }
  useEffect(() => { void check(); }, []);
  return <div className="page"><Heading overline="OVERVIEW / 工作台" title={`你好，${auth.user?.username}。开始新的探索。`} text="用可追溯的知识和可视化的声音，理解音乐背后的技术。" /><div className="hero-panel"><div><Tag color="cyan">中文 AI 音乐知识助手</Tag><h2>从好奇，到理解。</h2><p>提问、检索、验证。让专业知识与真实音频在这里连接。</p><Link className="primary-link" to="/chat">开启音乐知识问答 ↗</Link></div><div className="hero-meter" aria-hidden="true">{Array.from({ length: 24 }, (_, i) => <i key={i} style={{ height: `${18 + Math.abs(Math.sin(i * .42)) * 94}px` }} />)}</div></div>
    <div className="feature-grid">{[['01', '音乐理论', '从音程、和声到音乐结构，建立知识联系。', '/chat'], ['02', '音频 DSP', '上传一段声音，观察波形、STFT 与 Mel。', '/audio'], ['03', 'AI 音乐算法', '理解音频表示、特征与模型工作方式。', '/chat']].map(([n, title, text, to]) => <Link to={to} className="feature-card" key={n}><small>{n} / EXPLORE</small><h3>{title} ↗</h3><p>{text}</p></Link>)}</div>
    <div className="dashboard-grid"><section className="panel"><h2>最近会话 <Link to="/chat">查看全部 →</Link></h2><ErrorNotice error={sessions.error} retry={sessions.reload} />{sessions.loading ? <Spin /> : sessions.data?.items.length ? sessions.data.items.slice(0, 5).map(s => <Link className="recent-item" key={s.id} to={`/chat/${s.id}`}><span>◌ {s.title}</span><small>{s.updated_at?.slice(0, 10)} ↗</small></Link>) : <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有会话，向 AudioMind 提出第一个问题吧。" />}</section><section className="panel"><h2>你的工作空间</h2><div className="workspace-stat"><span>已发布知识文档</span><strong>{library.loading ? '…' : library.data?.total ?? 'N/A'}</strong></div><div className="workspace-stat"><span>个人音频分析记录</span><strong>{analyses.loading ? '…' : analyses.data?.items.length ?? 'N/A'}</strong></div><p className="muted">开发候选索引与正式发布资源隔离。未批准文档不会出现在公开资源库。</p><ErrorNotice error={library.error || analyses.error} retry={() => { library.reload(); analyses.reload(); }} /><Link to="/audio">进入音频分析实验室 →</Link></section></div>
    <section className="panel service-panel"><h2>服务状态 <Button size="small" onClick={() => void check()}>重新检查</Button></h2><p>{health?.readiness === 'ready' ? '依赖已就绪' : '依赖尚未全部就绪'}{healthError}</p><dl>{['mysql', 'redis', 'milvus', 'ollama'].map(name => <div key={name}><dt>{name}</dt><dd data-status={health?.components[name]}>{health?.components[name] ?? '检查中'}</dd></div>)}</dl></section>
  </div>;
}
export function Library() {
  const [q, setQ] = useState(''), [category, setCategory] = useState('');
  const result = useData<{ items: Row[] }>(`/knowledge/documents?q=${encodeURIComponent(q)}&category=${category}`);
  return <div className="page"><Heading overline="KNOWLEDGE / 资源库" title="专业知识资源" text="仅展示已正式批准发布的文档。开发候选语料保持 pending，不等同于发布。" /><div className="toolbar"><Input.Search aria-label="搜索资源" placeholder="搜索已发布文档" onSearch={setQ} allowClear /><Select aria-label="资源分类" value={category} onChange={setCategory} options={[{ label: '全部分类', value: '' }, { label: '音乐理论', value: 'music_theory' }, { label: '音频 DSP', value: 'audio_dsp' }, { label: 'AI 音乐算法', value: 'music_ai' }]} /></div><ErrorNotice error={result.error} retry={result.reload} /><Table rowKey="version_id" loading={result.loading} dataSource={result.data?.items ?? []} columns={['title', 'category', 'version', 'license'].map((key, i) => ({ title: ['标题', '分类', '版本', '许可'][i], dataIndex: key }))} locale={{ emptyText: '暂无已发布文档。候选内容未被自动批准。' }} /></div>;
}
export function Profile() {
  const sessions = useData<{ items: Session[] }>('/sessions'); const [error, setError] = useState(''), [saved, setSaved] = useState(false), [busy, setBusy] = useState(false);
  async function change(values: Record<string, string>) {
    setBusy(true); setError('');
    try { await authorized(auth.token, '/auth/change-password', post(values)); auth.set('', null); setSaved(true); }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }
  return <div className="page"><Heading overline="ACCOUNT / 个人中心" title="你的个人工作空间" text="会话和音频仅属于你；管理员也不能通过管理界面读取私人内容。" /><div className="dashboard-grid"><section className="panel"><h2>账户信息</h2><dl className="profile-details"><dt>用户名</dt><dd>{auth.user?.username}</dd><dt>邮箱</dt><dd>{auth.user?.email}</dd><dt>角色</dt><dd>{auth.user?.role === 'admin' ? '管理员' : '普通用户'}</dd></dl><Link to="/audio">查看及管理我的音频分析 →</Link></section><section className="panel"><h2>修改密码</h2><Form layout="vertical" onFinish={change}><Form.Item name="old_password" label="当前密码" rules={[{ required: true }]}><Input.Password autoComplete="current-password" /></Form.Item><Form.Item name="new_password" label="新密码" rules={[{ required: true, min: 12, max: 128, message: '密码需为 12～128 个字符' }]}><Input.Password autoComplete="new-password" /></Form.Item><Form.Item name="confirm" label="确认新密码" dependencies={['new_password']} rules={[({ getFieldValue }) => ({ validator: (_, value) => value && value === getFieldValue('new_password') ? Promise.resolve() : Promise.reject(Error('两次密码不一致')) })]}><Input.Password autoComplete="new-password" /></Form.Item><Button type="primary" loading={busy} htmlType="submit">更新密码并重新登录</Button></Form>{error && <Alert type="error" title={error} />}{saved && <Alert type="success" title="密码已更新，请重新登录。" />}</section></div><section className="panel"><h2>历史会话</h2><ErrorNotice error={sessions.error} retry={sessions.reload} />{sessions.loading ? <Spin /> : sessions.data?.items.length ? sessions.data.items.map(s => <Link className="recent-item" key={s.id} to={`/chat/${s.id}`}>{s.title}<span>查看及管理 →</span></Link>) : <Empty description="暂无历史会话" />}</section></div>;
}
export function Admin() {
  const { page = 'knowledge' } = useParams();
  const result = useData<{ items?: Row[]; runs?: Row[]; logs?: Row[] }>(page === 'evaluation' ? '/evaluation/runs' : `/admin/${page}`);
  const [filter, setFilter] = useState(''), [error, setError] = useState(''), [reason, setReason] = useState(''), [target, setTarget] = useState<Row | null>(null), [busy, setBusy] = useState(false);
  const [debug, setDebug] = useState<unknown>(null), [strategy, setStrategy] = useState('direct'), [question, setQuestion] = useState('');
  const [evalDataset, setEvalDataset] = useState('dev'), [evalBusy, setEvalBusy] = useState(false), [evalMessage, setEvalMessage] = useState('');
  const rows = result.data?.items ?? [];
  async function changeStatus() {
    if (!target) return; setBusy(true); setError('');
    try { await json(auth.token, `/admin/users/${target.id}/status`, { ...post({ status: target.status === 'active' ? 'disabled' : 'active', reason }), method: 'PATCH' }); setTarget(null); setReason(''); result.reload(); }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }
  async function retrieve() {
    setBusy(true); setError(''); setDebug(null);
    try { setDebug(await json(auth.token, '/retrieval/debug', post({ question, strategy }))); }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  }
  async function enqueueEvaluation() {
    setEvalBusy(true); setEvalMessage('');
    try {
      await json(auth.token, '/evaluation/run', post({ dataset_id: evalDataset, experiment_ids: ['EXP01_dense', 'EXP01_bm25', 'EXP01_hybrid', 'EXP02_hyde', 'EXP02_subquery', 'EXP02_step_back'], request_id: crypto.randomUUID() }));
      setEvalMessage('评估已排队；请由评估 worker 执行，完成后刷新列表。'); result.reload();
    } catch (e) { setEvalMessage(errorText(e)); } finally { setEvalBusy(false); }
  }
  const titles: Record<string, string> = { knowledge: '知识库管理', evaluation: '检索调试与评估', users: '用户管理', jobs: '任务与审计' };
  return <div className="page"><Heading overline="ADMIN / 管理工作台" title={titles[page] ?? '管理工作台'} text="真实状态与操作记录。权限不会授予访问用户私人音频或聊天正文的能力。" /><ErrorNotice error={result.error} retry={result.reload} />{error && <Alert type="error" title={error} role="alert" />}{page === 'evaluation' && <EvaluationResults />}
    {page === 'knowledge' && <><Alert type="info" title="开发候选知识库" description="候选数据保持 pending；正式发布、采集及审核写入入口暂未接入，界面不会生成 approved 或触发重新导入。" /><Tabs items={[{ key: 'documents', label: '文档与版本', children: <><div className="toolbar"><Input aria-label="筛选文档" placeholder="按标题、来源或状态筛选" value={filter} onChange={e => setFilter(e.target.value)} /><Button disabled>导入 / 发布（接口未开放）</Button></div><Table loading={result.loading} rowKey="version_id" dataSource={rows.filter(row => JSON.stringify(row).toLowerCase().includes(filter.toLowerCase()))} scroll={{ x: 850 }} columns={['title', 'source_id', 'category', 'version', 'license', 'review_status', 'state'].map((key, i) => ({ title: ['标题', '来源', '分类', '版本', '许可', '审核状态', '索引状态'][i], dataIndex: key }))} /></> }, { key: 'sources', label: '来源与许可', children: <Table rowKey="source_id" dataSource={Array.from(new Map(rows.map(row => [row.source_id, row])).values())} columns={[{ title: '来源', dataIndex: 'source_id' }, { title: '许可样本（以文档为准）', dataIndex: 'license' }, { title: '外部 LLM', render: () => <Tag color="orange">须逐文档授权，默认拒绝</Tag> }]} /> }, { key: 'faq', label: 'FAQ', children: <Empty description="FAQ 管理后端尚未实现，不能创建或启用。" /> }]} /></>}
    {page === 'users' && <><Table rowKey="id" loading={result.loading} dataSource={rows} scroll={{ x: 700 }} columns={[...['username', 'email', 'role', 'status'].map((key, i) => ({ title: ['用户名', '邮箱', '角色', '状态'][i], dataIndex: key })), { title: '账号状态', render: (_, row) => <Button disabled={row.role === 'admin'} onClick={() => setTarget(row)}>{row.status === 'active' ? '禁用' : '启用'}</Button> }]} />{target && <section className="panel"><h2>确认{target.status === 'active' ? '禁用' : '启用'}：{target.username}</h2><p>状态变更将撤销该账号现有登录凭据，不删除任何数据。</p><Input aria-label="状态变更理由" value={reason} onChange={e => setReason(e.target.value)} maxLength={200} placeholder="填写理由（至少2字）" /><div className="toolbar"><Button danger loading={busy} disabled={reason.trim().length < 2} onClick={() => void changeStatus()}>确认变更</Button><Button onClick={() => setTarget(null)}>取消</Button></div></section>}</>}
    {page === 'evaluation' && <><section className="panel"><h2>单次检索调试</h2><p className="muted">查询现有候选索引。增强策略仍受外部传输门禁保护，未授权时明确降级。</p><Input.TextArea aria-label="检索调试问题" value={question} onChange={e => setQuestion(e.target.value)} maxLength={4000} /><div className="toolbar"><Select aria-label="检索策略" value={strategy} onChange={setStrategy} options={['direct', 'hyde', 'subquery', 'step_back'].map(value => ({ value, label: value }))} /><Button type="primary" disabled={!question.trim()} loading={busy} onClick={() => void retrieve()}>执行检索</Button></div>{debug !== null && <pre className="debug-output">{JSON.stringify(debug, null, 2)}</pre>}</section><section className="panel"><h2>Phase 09 评估运行</h2><Alert type="info" title="本地检索优先" description="Direct 与 Dense/BM25/混合消融使用冻结评估集；RAGAS Judge、HyDE、Subquery、Step-back 的外部生成受来源授权门禁，未授权时保持 NOT_RUN。" /><div className="toolbar"><Select aria-label="评估数据集" value={evalDataset} onChange={setEvalDataset} options={[{ value: 'dev', label: '开发集（15）' }, { value: 'test', label: '测试集（35）' }]} /><Button type="primary" loading={evalBusy} onClick={() => void enqueueEvaluation()}>启动本地评估</Button></div>{evalMessage && <Alert type="info" title={evalMessage} />}<Table rowKey="run_id" size="small" loading={result.loading} dataSource={result.data?.items ?? []} columns={[{ title: '运行 ID', dataIndex: 'run_id' }, { title: '数据集', dataIndex: 'dataset_id' }, { title: '状态', dataIndex: 'state' }, { title: '创建时间', dataIndex: 'created_at' }]} /></section></>}
    {page === 'jobs' && <Tabs items={[{ key: 'runs', label: '知识导入批次', children: <Table rowKey="import_run_id" loading={result.loading} dataSource={result.data?.runs} scroll={{ x: 800 }} columns={['import_run_id', 'status', 'parent_count', 'child_count', 'error_code'].map(key => ({ title: key, dataIndex: key }))} /> }, { key: 'logs', label: '脱敏审计', children: <Table rowKey={(_, i) => String(i)} loading={result.loading} dataSource={result.data?.logs} scroll={{ x: 700 }} columns={['action', 'resource_type', 'outcome', 'created_at'].map(key => ({ title: key, dataIndex: key }))} /> }]} />}
  </div>;
}
