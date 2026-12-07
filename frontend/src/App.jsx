import { useEffect, useMemo, useRef, useState } from 'react';
import { fallbackAnnouncements } from './fallbackData';

const API = '/api';

function normalizeAnnouncement(item) {
  return {
    ...item,
    evidence: (item.evidence || []).map((block) => Array.isArray(block)
      ? { title: block[0], text: block[1] }
      : block),
  };
}

async function api(path, options = {}) {
  const response = await fetch(`${API}${path}`, {
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || data.error || `HTTP ${response.status}`);
  return data;
}

function Avatar({ role }) {
  return <span className={`avatar avatar-${role === '老板' ? 'owner' : 'team'}`}>{role === '老板' ? '我' : role.slice(0, 1)}</span>;
}

function MessageText({ text }) {
  return String(text).split(/(https?:\/\/[^\s<>\])]+)/g).map((part, index) => /^https?:\/\//.test(part)
    ? <a key={index} href={part} target="_blank" rel="noreferrer">{part}</a> : part);
}

function AnnouncementCard({ item, onOpen }) {
  return (
    <article className="card" style={{ '--accent': item.accent }} onClick={() => onOpen(item.id)}>
      <div className="card-top"><span className="tag"><i />{item.category}</span><span className="date">{item.date}</span></div>
      <h3>{item.title}</h3><p>{item.summary}</p>
      <div className="card-stats">{(item.stats || []).map(([value, label]) => <div className="mini-stat" key={label}><b>{value}</b><span>{label}</span></div>)}</div>
      <div className="card-footer"><span className="recommend">{item.workflow_status || item.recommendation}</span><span className="read-more">查看详情 →</span></div>
    </article>
  );
}

function localIso(date = new Date()) {
  const pad = (value) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
}

function filterLabel(key) {
  if (key === 'all') return '全部';
  if (key === '2C') return '2C 消费者';
  if (key === '2B') return '2B 企业';
  if (key === '2G') return '2G 政府';
  return key;
}

function Home({ announcements, filter, setFilter, onOpen }) {
  const filters = useMemo(() => {
    const extras = [];
    announcements.forEach((item) => {
      if (item.category && !['2C', '2B', '2G'].includes(item.category) && !extras.includes(item.category)) extras.push(item.category);
    });
    return ['all', '2C', '2B', '2G', ...extras];
  }, [announcements]);
  const visible = useMemo(() => announcements.filter((item) => filter === 'all' || item.category === filter), [announcements, filter]);
  const today = localIso();
  const todayCount = announcements.filter((item) => item.date === today).length;
  const pending = announcements.filter((item) => (item.workflow_status || '待老板确认') === '待老板确认').length;
  const count = (value) => String(value).padStart(2, '0');
  return (
    <section className="home-view">
      <div className="hero"><div><div className="eyebrow">Market intelligence · {new Date().toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: 'numeric' })}</div><h1>把市场信号，变成下一步动作。</h1></div></div>
      <div className="metrics"><Metric label="市场公告" value={count(announcements.length)} note="已完成调研" /><Metric label="今日新增" value={count(todayCount)} note="2C / 2B / 2G" /><Metric label="待老板确认" value={count(pending)} note="讨论区可追问" /><Metric label="定时调研" value="08:00" note="每天自动开始" /></div>
      <div className="section-head"><div><h2>市场部公告</h2><p>每天早上 8:00 自动调研。卡片是结果，讨论区有给老板的简短汇报。</p></div><div className="filters">{filters.map((key) => <button key={key} className={filter === key ? 'active' : ''} onClick={() => setFilter(key)}>{filterLabel(key)}</button>)}</div></div>
      <div className="cards">{visible.length ? visible.map((item) => <AnnouncementCard key={item.id} item={item} onOpen={onOpen} />) : <p className="empty-filter">这个方向今天还没有公告。</p>}</div>
    </section>
  );
}

function Metric({ label, value, note }) {
  return <div className="metric"><span>{label}</span><strong>{value}</strong><small>{note}</small></div>;
}

function Discussion({ messages, jobs, dbOnline, onSend, onRetry }) {
  const [text, setText] = useState('');
  const [mentionOpen, setMentionOpen] = useState(false);
  const [sending, setSending] = useState(false);
  const listRef = useRef(null);
  const sendingRef = useRef(false);
  useEffect(() => { if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight; }, [messages, jobs]);
  const send = async () => {
    const message = text.trim();
    if (!message || sendingRef.current) return;
    const mentioned = message.match(/@(市场部|研发部|老板)/);
    setSending(true);
    sendingRef.current = true;
    try {
      await onSend(message, mentioned?.[1] || '市场部');
      setText('');
      setMentionOpen(false);
    } catch {
      // Keep the draft for retry; Detail displays the actual API error.
    } finally {
      setSending(false);
      sendingRef.current = false;
    }
  };
  const insertMention = (role) => {
    setText((current) => `${current.replace(/@[^@\s]*$/, '')}@${role} `);
    setMentionOpen(false);
  };
  const handleTextChange = (event) => {
    const value = event.target.value;
    setText(value);
    setMentionOpen(/@[^@\s]*$/.test(value));
  };
  const handleKeyDown = (event) => {
    if (event.key !== 'Enter' || event.shiftKey || event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) send();
  };
  return (
    <section className="discussion"><div className="discussion-head"><h3>公告讨论区</h3></div>
      <div className="messages" ref={listRef}>{messages.map((message, index) => <div className={`message ${message.role === '老板' ? 'me' : ''}`} key={`${message.id || 'local'}-${index}`}><Avatar role={message.role} /><div className="bubble"><b>{message.role}</b><MessageText text={message.text} /></div></div>)}{jobs.map((job) => <div className="message" key={job.id}><Avatar role={job.target_role} /><div className={`bubble agent-status ${job.status === 'failed' ? 'failed' : ''}`} role="status"><b>{job.target_role}</b>{job.status === 'failed' ? <>{job.error}<button className="retry-reply" onClick={() => onRetry(job.id)}>重试回复</button></> : <><span className="thinking-dot" />{job.status === 'queued' ? '正在等待处理…' : '正在思考，必要时查找资料…'}</>}</div></div>)}</div>
      <div className="composer"><div className="mention-wrap"><textarea value={text} onChange={handleTextChange} onKeyDown={handleKeyDown} placeholder={dbOnline ? '输入 @ 指定市场部、研发部或老板…' : '系统维护中，请稍等'} disabled={!dbOnline || sending} />{mentionOpen && !sending && <div className="mention-menu"><button type="button" onClick={() => insertMention('市场部')}>@市场部</button><button type="button" onClick={() => insertMention('研发部')}>@研发部</button><button type="button" onClick={() => insertMention('老板')}>@老板</button></div>}</div><div className="composer-bottom"><small>{dbOnline ? '输入 @ 选择讨论对象' : '系统维护中，请稍等'}</small><button className="send" onClick={send} disabled={!dbOnline || !text.trim() || sending}><span>{sending ? '发送中' : '发送'}</span><svg width="15" height="15" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="m4 4 17 8-17 8 3-8-3-8Zm3 8h14" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" strokeLinecap="round" /></svg></button></div></div>
    </section>
  );
}

function Detail({ item, dbOnline, approval, messages, jobs, onBack, onSend, onRetry }) {
  const [toast, setToast] = useState('');
  const showToast = (message) => { setToast(message); window.setTimeout(() => setToast(''), 2200); };
  const send = async (text, role) => { try { await onSend(text, role); showToast('讨论已保存'); } catch (error) { showToast(error.message); throw error; } };
  const visibleEvidence = item.evidence.filter((block) => !['研发前验证门槛', '首个付费验证'].includes(block.title));
  const plan = approval?.rd_plan;
  return <section className="detail-view">
    <button className="back" onClick={onBack}>← 返回公告板</button>
    <div className="detail-hero">
      <article className="detail-main"><div className="detail-id">{item.id} · 市场部公告</div><div className="eyebrow">{item.category}</div><h1>{item.title}</h1><p>{item.lede}</p></article>
    </div>
    <div className="evidence">{visibleEvidence.map((block, index) => <article className={index === visibleEvidence.length - 1 ? 'evidence-card wide' : 'evidence-card'} key={block.title}><h4>{block.title}</h4><p>{block.text}</p>{block.source && <a className="source" href={block.href} target="_blank" rel="noreferrer">{block.source}</a>}</article>)}</div>
    {plan && <section className="tdd-card"><div className="tdd-head"><div><small>研发部输出</small><h2>{item.title} · 研发方案</h2></div></div><div className="rd-meta"><div><small>交付时间</small><p>{plan.delivery_time}</p></div><div><small>研发费用</small><p>{plan.estimated_cost}</p></div></div><div className="tdd-sections"><article><h3>TDD · 技术设计文档</h3><div className="document-body">{plan.tdd_markdown || '暂无 TDD 文档'}</div></article></div></section>}
    <Discussion key={item.id} messages={messages} jobs={jobs} dbOnline={dbOnline} onSend={send} onRetry={onRetry} />
    {toast && <div className="toast">{toast}</div>}
  </section>;
}

export default function App() {
  const [view, setView] = useState('home');
  const [announcements, setAnnouncements] = useState(fallbackAnnouncements.map(normalizeAnnouncement));
  const [filter, setFilter] = useState('all');
  const [selectedId, setSelectedId] = useState(null);
  const [selected, setSelected] = useState(null);
  const [messages, setMessages] = useState([]);
  const [jobs, setJobs] = useState([]);
  const selectedIdRef = useRef(null);
  const [approval, setApproval] = useState(null);
  const [dbOnline, setDbOnline] = useState(false);
  const [error, setError] = useState('');

  const loadAnnouncements = async () => {
    try { const data = await api('/announcements'); setAnnouncements(data.map(normalizeAnnouncement)); setDbOnline(true); setError(''); } catch { setDbOnline(false); setError('PostgreSQL 离线 · 当前为只读演示'); }
  };
  const openDetail = async (id) => {
    const fallback = announcements.find((item) => item.id === id); selectedIdRef.current = id; setSelectedId(id); setMessages([]); setJobs([]); setSelected(fallback ? normalizeAnnouncement(fallback) : null); setView('detail'); window.location.hash = id;
    await api(`/announcements/${encodeURIComponent(id)}/brief`, {method:'POST'}).catch(() => {});
    try { const [detail, storedMessages] = await Promise.all([api(`/announcements/${encodeURIComponent(id)}`), api(`/announcements/${encodeURIComponent(id)}/messages`)]); if (selectedIdRef.current !== id) return; setSelected(normalizeAnnouncement(detail)); setApproval(detail.approval); setMessages(storedMessages); setDbOnline(true); } catch { if (selectedIdRef.current !== id) return; setApproval(null); setMessages([]); setDbOnline(false); }
  };
  const backHome = () => { selectedIdRef.current = null; setView('home'); setSelectedId(null); setSelected(null); setApproval(null); setJobs([]); window.location.hash = ''; loadAnnouncements(); };
  const sendMessage = async (text, role) => {
    if (!dbOnline || !selectedId) throw new Error('offline');
    const id = selectedId;
    const data = await api(`/announcements/${encodeURIComponent(id)}/messages`, { method: 'POST', body: JSON.stringify({ role: '老板', target_role: role, text }) });
    if (selectedIdRef.current !== id) return;
    setMessages((current) => current.some((message) => message.id === data.created.id) ? current : [...current, data.created]);
    if (data.reply_job) setJobs((current) => [...current.filter((job) => job.id !== data.reply_job.id), data.reply_job]);
  };
  const retryReply = async (jobId) => {
    try {
      await api(`/announcements/${encodeURIComponent(selectedId)}/reply-jobs/${jobId}/retry`, {method:'POST'});
      setJobs((current) => current.map((job) => job.id === jobId ? {...job,status:'queued',error:''} : job));
    } catch (error) { setError(error.message); }
  };
  useEffect(() => {
    loadAnnouncements();
    const initial = window.location.hash.slice(1);
    if (initial) openDetail(initial);
    const timer = window.setInterval(loadAnnouncements, 15000);
    return () => window.clearInterval(timer);
  }, []);
  useEffect(() => {
    if (view !== 'detail' || !selectedId) return;
    let cancelled = false;
    let timer;
    const refresh = async () => {
      try {
        const base = `/announcements/${encodeURIComponent(selectedId)}`;
        // Read jobs before messages: a reply committed during the poll will
        // appear as a message, never disappear together with its status row.
        const pending = await api(`${base}/reply-jobs`);
        const stored = await api(`${base}/messages`);
        if (!cancelled) {
          setMessages((current) => [...new Map([...current, ...stored].map((message) => [message.id, message])).values()].sort((a,b) => a.id-b.id));
          setJobs(pending.filter((job) => !stored.some((message) => message.reply_to_message_id === job.owner_message_id)));
        }
      } catch { /* Retry polling without discarding sent messages or drafts. */ }
      if (!cancelled) timer = window.setTimeout(refresh, 1200);
    };
    refresh();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [view, selectedId]);
  if (view === 'detail' && selected) return <div className="app"><main className="main"><Detail item={selected} dbOnline={dbOnline} approval={approval} messages={messages} jobs={jobs} onBack={backHome} onSend={sendMessage} onRetry={retryReply} /></main></div>;
  return <div className="app"><main className="main"><Home announcements={announcements} filter={filter} setFilter={setFilter} onOpen={openDetail} /></main>{error && <div className="toast">{error}</div>}</div>;
}
