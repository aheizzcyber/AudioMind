import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { Alert, Button, Drawer, Empty, Input, Popconfirm, Select, Spin, Tag } from 'antd';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import { auth } from './authClient';
import { authorized, errorText, json, post } from './api';

export type Session = { id: string; title: string; updated_at?: string; analysis_id?: string; analysis_state?: string };
type Citation = { citation_id?: string; title?: string; document_title?: string; document_id?: string; version_id?: string; parent_chunk_id?: string; child_chunk_id?: string; section_path?: string; excerpt?: string; source_url?: string; license?: string };
type Message = { role: 'user' | 'assistant'; content: string; citations?: Citation[]; answer_type?: string; degraded_reason?: string; status?: string; trace_id?: string };
const typeLabels: Record<string, string> = { extractive: '本地原文摘录 · 非生成式答案', rag: '生成式回答 · 基于检索证据', insufficient_evidence: '证据不足', audio_analysis: '本地音频分析解读', general: '一般知识回答', faq: '已审核 FAQ' };
function CodeBlock({ children }: { children?: ReactNode }) {
  const pre = useRef<HTMLPreElement>(null); const [status, setStatus] = useState('复制代码');
  return <div className="code-block"><Button size="small" onClick={async () => { try { await navigator.clipboard.writeText(pre.current?.textContent ?? ''); setStatus('已复制'); } catch { setStatus('复制失败，请手动选择'); } }}>{status}</Button><pre ref={pre}>{children}</pre></div>;
}
export function RenderMarkdown({ text }: { text: string }) {
  return <div className="markdown"><Markdown remarkPlugins={[remarkGfm, remarkMath]} rehypePlugins={[rehypeKatex]} skipHtml components={{
    // 不加载远程图片；正文不得借图片请求泄漏用户问题。
    img: () => <span className="muted">[图片未加载]</span>,
    a: ({ children, href }) => /^https?:\/\//i.test(href ?? '') ? <a href={href} target="_blank" rel="noopener noreferrer">{children} ↗</a> : <span>{children}</span>,
    pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  }}>{text}</Markdown></div>;
}
export default function ChatPanel() {
  const { sessionId = '' } = useParams(); const navigate = useNavigate();
  const [sessions, setSessions] = useState<Session[]>([]), [messages, setMessages] = useState<Message[]>([]);
  const [question, setQuestion] = useState(''), [category, setCategory] = useState(''), [busy, setBusy] = useState(false), [loading, setLoading] = useState(false);
  const [error, setError] = useState(''), [stage, setStage] = useState(''), [citation, setCitation] = useState<Citation | null>(null);
  const [rename, setRename] = useState(false), [title, setTitle] = useState('');
  const controller = useRef<AbortController | null>(null), active = useRef<{ sid: string; rid: string } | null>(null), bottom = useRef<HTMLDivElement>(null);
  const loadedSession = useRef(''), pending = useRef<{ sid: string; question: string } | null>(null);
  const session = sessions.find(s => s.id === sessionId);
  async function refresh() { const result = await json<{ items: Session[] }>(auth.token, '/sessions'); setSessions(result.items); }
  useEffect(() => { void refresh().catch(e => setError(errorText(e))); }, []);
  useEffect(() => {
    setMessages([]); setError(''); setLoading(Boolean(sessionId));
    if (!sessionId) return;
    const abort = new AbortController();
    void json<{ items: Message[] }>(auth.token, `/sessions/${sessionId}/messages`, { signal: abort.signal }).then(v => { if (!abort.signal.aborted) { loadedSession.current = sessionId; setMessages(v.items); } }).catch(e => { if (!abort.signal.aborted) setError(errorText(e)); }).finally(() => { if (!abort.signal.aborted) setLoading(false); });
    return () => abort.abort();
  }, [sessionId]);
  useEffect(() => { if (!loading && loadedSession.current === sessionId && pending.current?.sid === sessionId) { const q = pending.current.question; pending.current = null; void send(q); } }, [loading, sessionId]);
  useEffect(() => { bottom.current?.scrollIntoView({ block: 'end' }); }, [messages, stage]);
  useEffect(() => () => { controller.current?.abort(); }, []);
  async function create() {
    try { const result = await json<{ session_id: string }>(auth.token, '/sessions', post({ title: '新会话' })); await refresh(); navigate(`/chat/${result.session_id}`); }
    catch (e) { setError(errorText(e)); }
  }
  async function remove() {
    try { await authorized(auth.token, `/sessions/${sessionId}`, { method: 'DELETE' }); await refresh(); navigate('/chat'); }
    catch (e) { setError(errorText(e)); }
  }
  async function renameSession() {
    try { await authorized(auth.token, `/sessions/${sessionId}`, { ...post({ title: title.trim() }), method: 'PATCH' }); setRename(false); await refresh(); }
    catch (e) { setError(errorText(e)); }
  }
  async function stop() {
    controller.current?.abort();
    if (active.current) { try { await authorized(auth.token, `/sessions/${active.current.sid}/requests/${active.current.rid}/cancel`, post({})); } catch { setError('读取已停止，取消状态未确认；请刷新查看最终记录。'); } }
  }
  async function send(retry?: string) {
    const q = (retry ?? question).trim();
    if (!q || busy || loading || session?.analysis_state === 'unavailable') return;
    let sid = sessionId;
    if (!sid) {
      try { const created = await json<{ session_id: string }>(auth.token, '/sessions', post({ title: q.slice(0, 32) })); pending.current = { sid: created.session_id, question: q }; await refresh(); navigate(`/chat/${created.session_id}`); setQuestion(q); return; }
      catch (e) { setError(errorText(e)); return; }
    }
    setError(''); setQuestion(''); setBusy(true); setStage('连接检索服务');
    setMessages(current => [...current, { role: 'user', content: q }, { role: 'assistant', content: '', status: 'running' }]);
    const update = (change: Partial<Message>) => setMessages(current => [...current.slice(0, -1), { ...current[current.length - 1], ...change }]);
    const abort = new AbortController(); controller.current = abort;
    const rid = crypto.randomUUID(); active.current = { sid, rid };
    const timer = window.setTimeout(() => abort.abort('timeout'), 180000);
    try {
      const reply = await authorized(auth.token, '/chat/stream', { ...post({ request_id: rid, session_id: sid, question: q, category: category || null, strategy: 'direct' }), signal: abort.signal });
      const reader = reply.body?.getReader(); if (!reader) throw Error('响应流不可用');
      const decoder = new TextDecoder(); let buffer = '', text = '', completed = false;
      while (true) {
        const chunk = await reader.read(); if (chunk.done) break;
        buffer += decoder.decode(chunk.value, { stream: true }).replace(/\r\n/g, '\n');
        const events = buffer.split('\n\n'); buffer = events.pop() ?? '';
        for (const event of events) {
          const name = event.match(/^event:\s*(\w+)/m)?.[1], dataLine = event.split('\n').filter(l => l.startsWith('data:')).map(l => l.slice(5).trim()).join('\n');
          if (!dataLine) continue;
          const data = JSON.parse(dataLine);
          if (name === 'status') setStage(data.stage === 'audio_analysis' ? '读取本地音频分析' : '检索、精排与来源核验');
          if (name === 'delta') { text += data.text; update({ content: text }); }
          if (name === 'citations') update({ citations: data.items });
          if (name === 'done') { completed = true; update({ answer_type: data.answer_type, degraded_reason: data.degraded_reason, trace_id: data.trace_id, status: 'complete' }); }
          if (name === 'error') throw Error(data.message);
        }
      }
      if (!completed) throw Error('响应中断，未收到完成确认。');
      await refresh();
    } catch (e) { update({ status: abort.signal.aborted ? 'cancelled' : 'failed', degraded_reason: abort.signal.aborted ? '已停止读取；可在历史记录中确认状态' : errorText(e) }); setQuestion(q); }
    finally { window.clearTimeout(timer); setBusy(false); setStage(''); active.current = null; controller.current = null; }
  }
  return <section className="chat-workspace"><aside className="conversation-rail"><div className="rail-title"><small>SESSIONS</small><Button type="primary" disabled={busy} onClick={() => void create()}>＋ 新建会话</Button></div><div className="session-list">{sessions.map(s => <button key={s.id} disabled={busy} className={s.id === sessionId ? 'selected' : ''} onClick={() => navigate(`/chat/${s.id}`)}><span>◌ {s.title}</span><small>{s.analysis_id ? '音频分析' : '知识探索'} · {s.updated_at?.slice(0, 10)}</small></button>)}{sessions.length === 0 && <p className="muted">暂无会话，开始一次新的探索。</p>}</div></aside><div className="chat-area"><header className="chat-header"><div><small className="eyebrow">MUSIC KNOWLEDGE / CHAT</small><h1>{session?.title ?? '音乐知识问答'}</h1></div>{sessionId && <div className="inline-actions"><Button disabled={busy} onClick={() => { setTitle(session?.title ?? ''); setRename(true); }}>重命名</Button><Popconfirm title="删除此会话？" description="删除后将无法在历史列表访问。" onConfirm={remove}><Button danger disabled={busy}>删除会话</Button></Popconfirm></div>}</header>
    <div className="message-flow">{error && <Alert type="error" title={error} showIcon role="alert" />}{loading && <Spin />}{session?.analysis_id && <div className="analysis-context"><span>{session.analysis_state === 'available' ? '已关联本地音频分析' : '关联分析不可用，仅可查看历史。'}</span><Button onClick={() => navigate(`/audio/${session.analysis_id}`)}>查看分析</Button></div>}
    {!messages.length && !loading && <div className="chat-welcome"><span className="welcome-glyph">♬</span><h2>让每个问题，都有据可循。</h2><p>探索音乐理论、音频 DSP 与 AI 音乐算法。<br />未获外传授权的证据以本地原文摘录展示。</p><div className="starter-grid">{['Hann 窗如何降低频谱泄漏？', 'Mel 频谱与 STFT 有什么关系？', '音频分类模型如何处理波形？'].map(q => <button key={q} onClick={() => setQuestion(q)}>{q}<span>↗</span></button>)}</div></div>}
    {messages.map((m, i) => <article key={i} className={`message ${m.role}`}><div className="message-author">{m.role === 'user' ? '你' : '◈ AudioMind'}{m.role === 'assistant' && <Tag color={m.answer_type === 'extractive' ? 'cyan' : 'purple'}>{typeLabels[m.answer_type ?? ''] ?? (m.status === 'running' ? '处理中' : '检索与回答')}</Tag>}</div><RenderMarkdown text={m.content || (m.status === 'running' ? '正在整理知识证据…' : '本次未生成答案。')} />{m.degraded_reason && <p className="degradation" role="status">{m.answer_type === 'extractive' ? '生成模型未被调用；以下内容来自检索原文。' : '处理说明：'}<details><summary>查看原因</summary><code>{m.degraded_reason}</code></details></p>}{(m.status === 'cancelled' || m.status === 'failed') && <Tag color="orange">{m.status === 'cancelled' ? '已停止' : '未完成'}</Tag>}
      <div className="citation-chips">{m.citations?.map((c, n) => <Button key={c.citation_id ?? n} size="small" onClick={() => setCitation(c)}>↗ [{n + 1}] {c.title ?? c.document_title ?? c.section_path ?? '来源证据'}</Button>)}</div>{m.role === 'assistant' && i > 0 && i === messages.length - 1 && <Button size="small" type="text" disabled={busy} onClick={() => void send(messages[i - 1].content)}>重新提问并保留历史</Button>}</article>)}<div ref={bottom} /></div>
    <div className="chat-composer">
      <div className="composer-options"><Select aria-label="知识领域" value={category} onChange={setCategory} options={[{ value: '', label: '全部领域' }, { value: 'music_theory', label: '音乐理论' }, { value: 'audio_dsp', label: '音频 DSP' }, { value: 'music_ai', label: 'AI 音乐算法' }]} /><Tag>Direct · 混合检索</Tag>{busy && <span role="status">{stage}</span>}</div>
      <div className="composer-input"><Input.TextArea aria-label="输入问题" value={question} maxLength={4000} autoSize={{ minRows: 2, maxRows: 6 }} onChange={e => setQuestion(e.target.value)} onPressEnter={e => { if (!e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void send(); } }} placeholder="输入音乐技术问题，Enter 发送，Shift + Enter 换行…" disabled={loading || session?.analysis_state === 'unavailable'} />{busy ? <Button onClick={() => void stop()}>停止生成</Button> : <Button type="primary" disabled={loading || !question.trim() || session?.analysis_state === 'unavailable'} onClick={() => void send()}>发送</Button>}</div><small>候选语料尚未正式发布 · 引用可追溯 · 请核对重要结论</small></div></div>
    <Drawer title="检索证据与引用定位" open={Boolean(citation)} onClose={() => setCitation(null)} size="large"><Tag>实际检索证据</Tag><h2>{citation?.title ?? citation?.document_title ?? citation?.section_path}</h2><p className="citation-excerpt">{citation?.excerpt}</p><dl className="citation-details">{['document_id', 'version_id', 'parent_chunk_id', 'child_chunk_id', 'section_path', 'license'].map(key => <div key={key}><dt>{key}</dt><dd>{citation?.[key as keyof Citation] ?? '未提供'}</dd></div>)}</dl>{/^https?:\/\//i.test(citation?.source_url ?? '') && <a href={citation?.source_url} target="_blank" rel="noopener noreferrer">查看原始来源 ↗</a>}</Drawer>
    <Drawer title="会话标题" open={rename} onClose={() => setRename(false)}><Input aria-label="会话标题" value={title} maxLength={255} onChange={e => setTitle(e.target.value)} /><Button type="primary" disabled={!title.trim()} onClick={() => void renameSession()}>保存标题</Button></Drawer>
  </section>;
}
