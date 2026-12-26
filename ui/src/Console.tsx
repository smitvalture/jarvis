import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import {
  AlertTriangle, ArrowUp, Ban, Check, CircleSlash, History, Loader2, Plus, ShieldAlert, Square, X,
} from 'lucide-react';
import { Core, RING } from './Core';
import { dayLabel } from './Desk';
import { classifyInput } from './dictation';
import { Block, Markdown, VoiceOverlay } from './Hud';
import type { ApprovalRequest, Panel, Tier } from './protocol';
import { send } from './socket';
import { exchangeOf, panelsOf, spokenName, useHud, waitsForMore, type ToolRow, type TranscriptItem } from './store';

const TIER_LABEL: Record<Tier, string> = { 0: 'Observe', 1: 'Reversible', 2: 'Consequential', 3: 'Destructive' };

export function TierBadge({ tier }: { tier: Tier }) {
  return <span className={`tier tier--${tier}`} title={TIER_LABEL[tier]}>T{tier}<span className="sr-only"> {TIER_LABEL[tier]}</span></span>;
}

// ---- Cards: what the current request is about, held by thin lines that start at the globe's ring ------------------

const rate = (kbps: number) => (kbps >= 1000 ? `${(kbps / 1000).toFixed(1)} Mb/s` : `${Math.round(kbps)} kb/s`);

function Big({ value, unit, note, hot }: { value: string; unit?: string; note: string; hot?: boolean }) {
  return <p className={`fact__big${hot ? ' is-hot' : ''}`}><b>{value}</b>{unit && <i>{unit}</i>}<span>{note}</span></p>;
}
const Line = ({ label, value }: { label: string; value: string }) => <p className="fact__line"><span>{label}</span><b>{value}</b></p>;

function Meter({ label, percent, value }: { label: string; percent: number; value: string }) {
  return (
    <div className={`meter${percent >= 85 ? ' meter--hot' : ''}`}>
      <Line label={label} value={value} />
      <div className="meter__bar" role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(percent)}>
        <div className="meter__fill" style={{ transform: `scaleX(${Math.min(percent, 100) / 100})` }} />
      </div>
    </div>
  );
}

type Entry = { id: string; text: string; note: string; late?: boolean };
function List({ entries, none }: { entries: Entry[] | undefined; none: string }) {
  if (!entries?.length) return <p className="fact__none">{entries ? none : 'Loading…'}</p>;
  return (
    <>
      <ul className="fact__list">{entries.slice(0, 4).map((e) => <li key={e.id}><span>{e.text}</span>{e.note && <small className={e.late ? 'amber' : undefined}>{e.note}</small>}</li>)}</ul>
      {entries.length > 4 && <p className="fact__none">and {entries.length - 4} more</p>}
    </>
  );
}

function LoadFact() {
  const t = useHud((s) => s.telemetry);
  if (!t) return <p className="fact__none">Loading…</p>;
  return (
    <>
      <Big value={`${Math.round(t.cpu_percent)}`} unit="%" note="processor" hot={t.cpu_percent >= 85} />
      <Meter label="Memory" percent={t.ram_percent} value={`${t.ram_used_gb.toFixed(1)} of ${t.ram_total_gb.toFixed(0)} GB`} />
      {t.gpu && <Meter label="Graphics" percent={t.gpu.percent} value={`${Math.round(t.gpu.percent)}%${t.gpu.temp_c !== null ? `, ${t.gpu.temp_c}°` : ''}`} />}
      {t.disks.slice(0, 1).map((d) => <Meter key={d.mount} label={`Disk ${d.mount}`} percent={d.percent} value={`${d.free_gb.toFixed(d.free_gb < 10 ? 1 : 0)} GB free`} />)}
      {t.battery && <Line label="Battery" value={`${Math.round(t.battery.percent)}%${t.battery.plugged ? ', charging' : ''}`} />}
    </>
  );
}

function NetworkFact() {
  const t = useHud((s) => s.telemetry);
  const ping = useHud((s) => s.activity.findLast((r) => r.tool === 'ping_check' && r.status === 'ok')?.result);
  const ms = typeof ping?.ping_ms === 'number' ? ping.ping_ms : null, lost = Number(ping?.lost_of_4 ?? 0);
  return (
    <>
      {ms !== null && <Big value={`${Math.round(ms)}`} unit="ms" note={lost ? `${lost} of 4 lost` : 'ping'} hot={ms > 80 || lost > 0} />}
      <Line label="Coming in" value={t ? rate(t.net_down_kbps) : '–'} /><Line label="Going out" value={t ? rate(t.net_up_kbps) : '–'} />
    </>
  );
}

function WeatherFact() {
  const { report, error } = useHud((s) => s.weather);
  const looking = useHud((s) => s.activity.some((r) => r.panel === 'weather' && r.status === 'running'));
  if (looking || !report) return <p className="fact__none">{looking || !error ? 'Loading…' : error}</p>;
  const now = report.current, today = report.daily[0];
  const whole = (v: number | null | undefined) => (typeof v === 'number' ? `${Math.round(v)}` : '–');
  return (
    <>
      <Big value={`${whole(now.temperature)}°`} note={now.condition} />
      {today && <><Line label="High and low" value={`${whole(today.high)}° / ${whole(today.low)}°`} /><Line label="Rain" value={`${whole(today.precip_chance)}%`} /></>}
    </>
  );
}

function Fact({ panel }: { panel: Panel }) {
  const desk = useHud((s) => s.desk);
  const top = useHud((s) => s.telemetry?.top);
  const place = useHud((s) => s.weather.report?.place.name);
  const card = (title: string, body: ReactNode) => <section className="fact glass" aria-label={title}><h2>{title}</h2>{body}</section>;
  switch (panel) {
    case 'load': return card('This computer', <LoadFact />);
    case 'processes': return card('Uses the most memory', top?.length ? top.slice(0, 5).map((p) => <Line key={p.name} label={p.name} value={`${(p.mem_mb / 1024).toFixed(1)} GB`} />) : <p className="fact__none">Loading…</p>);
    case 'network': return card('Network', <NetworkFact />);
    case 'weather': return card(place ?? 'Weather', <WeatherFact />);
    case 'todos': return card('To do', <List none="Nothing to do." entries={desk?.todos.items.map((t) => ({ id: t.id, text: t.title, note: t.state === 'overdue' || t.state === 'today' ? t.state : '', late: t.state === 'overdue' }))} />);
    case 'agenda': return card('Next 36 hours', <List none="Nothing in the next 36 hours." entries={desk?.agenda.map((e, i) => ({ id: `${e.time}-${i}`, text: e.title, note: dayLabel(e.time) }))} />);
    case 'inbox': return card('Messages', <List none="No messages." entries={desk?.inbox.latest.map((m) => ({ id: m.id, text: m.subject || m.preview, note: m.sender }))} />);
    case 'news': return card('News', <List none="No news." entries={desk?.news.items.map((n) => ({ id: n.id, text: n.title, note: n.source }))} />);
  }
}

/** At most three cards: the first and the third on the right, the second on the left. A narrow window shows the first one only. */
function Facts({ panels }: { panels: Panel[] }) {
  const ref = useRef<HTMLDivElement>(null);
  const [leads, setLeads] = useState<{ start: number[]; bend: number[]; end: number[] }[]>([]);
  const kinds = panels.slice(0, 3), key = kinds.join();
  useLayoutEffect(() => {
    const root = ref.current, globe = root?.parentElement?.querySelector('.core__canvas');
    if (!root || !globe) return;
    const cards = [...root.querySelectorAll('.fact')];
    const measure = () => {
      const o = root.getBoundingClientRect(), g = globe.getBoundingClientRect(), x = g.left - o.left + g.width / 2, y = g.top - o.top + g.height / 2, ring = g.width * RING * 1.05;
      setLeads(cards.map((c) => c.getBoundingClientRect()).filter((c) => c.width > 0).map((c) => {
        const way = c.left - o.left > x ? 1 : -1;
        const end = [way > 0 ? c.left - o.left : c.right - o.left, Math.min(Math.max(c.top - o.top + c.height / 2, c.top - o.top + 24), c.bottom - o.top - 24)];
        const slope = Math.min(Math.max(Math.atan2(end[1] - y, Math.abs(end[0] - x)), -0.9), 0.9);
        const a = slope - (Math.abs(end[1] - y) < 40 ? 0.42 : 0); // leave the ring off the middle, so the line has an angle
        return { start: [x + Math.cos(a) * ring * way, y + Math.sin(a) * ring], bend: [end[0] - 22 * way, end[1]], end };
      }));
    };
    const watch = new ResizeObserver(measure);
    [root, globe, ...cards].forEach((el) => watch.observe(el));
    return () => watch.disconnect();
  }, [key]);
  return (
    <div className="facts" ref={ref}>
      <svg className="facts__leads" aria-hidden="true">
        {leads.map(({ start, bend, end }, i) => (
          <g key={i}>
            <path pathLength={1} d={`M${start}L${bend}L${end}`} />
            <path className="facts__stop" d={`M${end[0]} ${end[1] - 9}V${end[1] + 9}`} />
            <circle cx={start[0]} cy={start[1]} r={3} />
          </g>
        ))}
      </svg>
      <div className="facts__side facts__side--right">{kinds.filter((_, i) => i !== 1).map((k) => <Fact key={k} panel={k} />)}</div>
      <div className="facts__side facts__side--left">{kinds.filter((_, i) => i === 1).map((k) => <Fact key={k} panel={k} />)}</div>
    </div>
  );
}

// ---- Transcript ---------------------------------------------------------------------------------

function Item({ it, name }: { it: TranscriptItem; name: string }) {
  if (it.kind === 'user') return <div className="msg msg--user"><span className="sr-only">You</span><p>{it.text}</p></div>;
  if (it.kind === 'assistant') return (
    <div className="msg msg--assistant">
      <span className="label" title={it.model ? `Answered by ${it.model}` : undefined}>{name}</span>
      <Markdown text={it.text} />
      {it.streaming && <span className="caret" aria-hidden="true" />}
    </div>
  );
  return (
    <div className={`note note--${it.level}`} role={it.level === 'error' ? 'alert' : undefined}>
      {it.level === 'info' ? <Check size={14} aria-hidden="true" /> : <AlertTriangle size={14} aria-hidden="true" />}
      <span>{it.text}</span>
    </div>
  );
}

/** The whole conversation, and the steps of the last request. */
function Transcript() {
  const items = useHud((s) => s.transcript);
  const steps = useHud((s) => s.activity);
  const name = useHud(spokenName);
  const ref = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el && stick.current) el.scrollTop = el.scrollHeight;
  }, [items, steps]);
  return (
    <aside className="transcript" ref={ref} role="log" aria-label="Conversation" tabIndex={0}
      onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 40; }}>
      {items.map((it) => <Item key={it.id} it={it} name={name} />)}
      {steps.length > 0 && <Steps rows={steps} />}
    </aside>
  );
}

/** What you said, small, and the answer, large. A long answer reads like a page instead. */
function Exchange({ items, long }: { items: TranscriptItem[]; long: boolean }) {
  const name = useHud(spokenName);
  const writing = items.some((i) => i.kind === 'assistant' && i.streaming);
  return <div className={`exchange${long ? ' exchange--long' : ''}`} tabIndex={0} aria-label="Last request" role="log" aria-busy={writing}>{items.map((it) => <Item key={it.id} it={it} name={name} />)}</div>;
}

// ---- Command bar --------------------------------------------------------------------------------

function CommandBar() {
  const [draft, setDraft] = useState('');
  const conn = useHud((s) => s.conn);
  // While Jarvis works, a message adds to the request. While one card waits, a "yes" or "no" is an answer: the core
  // decides whether it is enough. Only with several cards nobody knows which one is meant.
  const running = useHud((s) => s.busy);
  const speaking = useHud((s) => s.speaking !== null);
  const hearing = useHud((s) => s.voice.active);
  const waiting = useHud((s) => s.approvals.length === 1);
  const byWord = useHud((s) => s.approvals[0]?.by_word);
  const several = useHud((s) => s.approvals.length > 1);
  const focusTick = useHud((s) => s.focusTick);
  const voice = useHud((s) => s.settings?.voice);
  const ready = useHud((s) => s.providers.some((p) => p.state === 'ok'));
  const ref = useRef<HTMLTextAreaElement>(null);
  const lastSent = useRef('');
  const armTimer = useRef<number | undefined>(undefined);
  const [armed, setArmed] = useState(false);
  const online = conn === 'online';
  const name = useHud(spokenName);

  const disarm = useCallback(() => { window.clearTimeout(armTimer.current); setArmed(false); }, []);

  const submit = useCallback((text: string) => {
    const clean = text.trim();
    disarm();
    if (!clean || !online || several) return;
    if (send({ type: 'user.message', text: clean })) { lastSent.current = clean; setDraft(''); }
  }, [several, disarm, online]);

  // Disabled inputs cannot take focus, and a waiting question keeps it on its "No".
  useEffect(() => { if (online && !useHud.getState().approvals.length) ref.current?.focus(); }, [focusTick, online]);
  // A command spoken after the wake word ("Jarvis, open Chrome") is sent straight away; with several open cards
  // or offline it is left in the bar for the user instead of being lost.
  const voiceCommand = useHud((s) => s.voiceCommand);
  useEffect(() => {
    if (!voiceCommand || useHud.getState().voiceCommand !== voiceCommand) return;
    useHud.setState({ voiceCommand: null }); // used up: this screen may be opened again
    if (online && !several) submit(voiceCommand.text); else setDraft(voiceCommand.text);
  }, [voiceCommand, online, several, submit]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.ctrlKey && e.key.toLowerCase() === 'l') { e.preventDefault(); ref.current?.focus(); } };
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('keydown', onKey); window.clearTimeout(armTimer.current); };
  }, []);
  useLayoutEffect(() => {
    const el = ref.current;
    if (el) { el.style.height = 'auto'; el.style.height = `${Math.min(el.scrollHeight, 132)}px`; }
  }, [draft]);

  const reason = !online ? 'Not connected' : waiting ? (byWord ? 'Yes or no?' : 'Say or type “yes, go ahead”, or no') : several ? 'Answer the cards first' : running ? 'Working… You can still add something' : !ready ? 'No model ready — open Settings' : null;

  return (
    <div className={`command glass${armed ? ' command--armed' : ''}${running && !waiting ? ' command--busy' : ''}`}>
      <label className="sr-only" htmlFor="command-input">Command</label>
      <textarea id="command-input" ref={ref} rows={1} value={draft} disabled={!online}
        placeholder={reason ?? `Ask ${name}`} autoComplete="off" spellCheck={false}
        onBlur={disarm}
        onChange={(e) => {
          const next = e.target.value;
          const verdict = classifyInput(draft.length, next.length, (e.nativeEvent as InputEvent).inputType);
          setDraft(next);
          if (!voice?.auto_send || several) return;
          if (verdict === 'arm') {
            window.clearTimeout(armTimer.current);
            setArmed(true);
            armTimer.current = window.setTimeout(() => submit(next), voice.quiet_ms);
          } else if (verdict === 'disarm') disarm();
        }}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit(draft); }
          else if (e.key === 'Escape') { if (armed) disarm(); else if (draft) setDraft(''); else if (running || speaking || hearing) send({ type: 'run.cancel' }); }
          else if (e.key === 'ArrowUp' && !draft && lastSent.current) { e.preventDefault(); setDraft(lastSent.current); }
        }} />
      {armed && <span className="command__armed" role="status">Sending… <kbd>Esc</kbd> to hold</span>}
      {running && !several && draft.trim() && (
        <button className="btn btn--icon btn--primary" disabled={!online} onClick={() => submit(draft)} aria-label="Send" title="Send (Enter)">
          <ArrowUp size={17} aria-hidden="true" />
        </button>
      )}
      {running || speaking ? (
        <button className="btn btn--icon btn--danger" onClick={() => send({ type: 'run.cancel' })} aria-label="Stop" title="Stop (Ctrl+.)">
          <Square size={13} fill="currentColor" aria-hidden="true" />
        </button>
      ) : (
        <button className="btn btn--icon btn--primary" disabled={!online || !draft.trim()} onClick={() => submit(draft)} aria-label="Send" title="Send (Enter)">
          <ArrowUp size={17} aria-hidden="true" />
        </button>
      )}
    </div>
  );
}

// ---- Approvals and steps -----------------------------------------------------------------------

function ApprovalCard({ a, first }: { a: ApprovalRequest; first: boolean }) {
  const denyRef = useRef<HTMLButtonElement>(null);
  const [left, setLeft] = useState(a.timeout_s);
  const [sent, setSent] = useState(false);
  const shown = useRef(Date.now());
  useEffect(() => { // focus the safe default, unless a message is being typed; the box still grows, so it must not scroll
    const typing = document.activeElement instanceof HTMLTextAreaElement && document.activeElement.value !== '';
    if (first && !typing) denyRef.current?.focus({ preventScroll: true });
  }, [first]);
  useEffect(() => {
    const started = Date.now();
    const id = window.setInterval(() => setLeft(Math.max(0, a.timeout_s - Math.floor((Date.now() - started) / 1000))), 1000);
    return () => window.clearInterval(id);
  }, [a.timeout_s]);
  const respond = (decision: 'allow' | 'deny', remember = false) => {
    if (send({ type: 'approval.respond', approval_id: a.approval_id, decision, remember })) setSent(true);
  };
  const destructive = a.tier === 3;
  return (
    <section className={`approval glass approval--t${a.tier}`} role="alertdialog" aria-labelledby={`ap-${a.approval_id}`} aria-describedby={`apd-${a.approval_id}`}
      onKeyDown={(e) => {
        if (sent || e.ctrlKey || e.altKey || e.metaKey || e.repeat || Date.now() - shown.current < 700) return; // not meant for this card
        const k = e.key.toLowerCase();
        if (k === 'escape' || k === 'd') { e.preventDefault(); respond('deny'); }
        else if (k === 'a' && !destructive) { e.preventDefault(); respond('allow'); } // T3 needs a click, or words
        else if (k === 's' && a.can_remember) { e.preventDefault(); respond('allow', true); }
      }}>
      <header className="approval__head">
        <ShieldAlert size={16} aria-hidden="true" />
        <h3 id={`ap-${a.approval_id}`}>{destructive ? 'Are you sure?' : 'May I?'}</h3>
        <TierBadge tier={a.tier} />
        <span className="approval__timer" aria-label={`${left} seconds left`}>{left}s</span>
      </header>
      <div className="approval__clock" aria-hidden="true"><i style={{ transform: `scaleX(${left / a.timeout_s})` }} /></div>
      <p className="approval__summary">{a.summary}</p>
      <p className="approval__reason" id={`apd-${a.approval_id}`}>{a.reason}</p>
      <details className="approval__more"><summary>Technical details</summary>
        <pre className="approval__args" tabIndex={0} aria-label="Exact arguments">{JSON.stringify(a.args, null, 2)}</pre>
      </details>
      <div className="approval__actions">
        <button ref={denyRef} className="btn" disabled={sent} onClick={() => respond('deny')}>No <kbd>D</kbd></button>
        {a.can_remember && <button className="btn" disabled={sent} onClick={() => respond('allow', true)}>Always today <kbd>S</kbd></button>}
        <button className={`btn ${destructive ? 'btn--danger' : 'btn--attention'}`} disabled={sent} title={destructive ? 'Click it with the mouse, or say “yes, do it”' : undefined}
          onClick={(e) => { if (!destructive || e.detail > 0) respond('allow'); /* the keyboard sends 0 */ }}>
          {a.by_word ? 'Yes' : 'Yes, do it'}{!destructive && <> <kbd>A</kbd></>}
        </button>
      </div>
    </section>
  );
}

function StatusIcon({ status }: { status: ToolRow['status'] }) {
  switch (status) {
    case 'running': return <Loader2 size={14} className="spin" aria-label="Running" />;
    case 'waiting': return <ShieldAlert size={14} className="amber" aria-label="Waiting for approval" />;
    case 'ok': return <Check size={14} className="ok" aria-label="Succeeded" />;
    case 'denied': return <Ban size={14} className="amber" aria-label="Denied" />;
    case 'refused': return <CircleSlash size={14} className="danger" aria-label="Refused by policy" />;
    case 'cancelled': return <X size={14} className="muted" aria-label="Cancelled" />;
    default: return <AlertTriangle size={14} className="danger" aria-label="Failed" />;
  }
}

function Approvals() {
  const approvals = useHud((s) => s.approvals);
  if (approvals.length === 0) return null;
  return <div className="approvals">{approvals.map((a, i) => <ApprovalCard key={a.approval_id} a={a} first={i === 0} />)}</div>;
}

function Steps({ rows }: { rows: ToolRow[] }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Block title="Steps">
      <ol className="rows">
        {rows.map((r) => (
          <li key={r.callId} className={`row row--${r.status}`}>
            <button className="row__main" aria-expanded={open === r.callId} onClick={() => setOpen(open === r.callId ? null : r.callId)}>
              <StatusIcon status={r.status} />
              <span className="row__summary">{r.summary}</span>
            </button>
            {r.error && <p className="row__error">{r.error}</p>}
            {open === r.callId && <pre className="row__args">{r.tool} {JSON.stringify(r.args, null, 2)}</pre>}
          </li>
        ))}
      </ol>
    </Block>
  );
}

// ---- Console ------------------------------------------------------------------------------------

/** One line while nothing can answer, with the way to fix it. */
function ModelNotice() {
  const providers = useHud((s) => s.providers);
  const routing = useHud((s) => s.settings?.routing);
  const setView = useHud((s) => s.setView);
  if (!providers.length || providers.some((p) => p.state === 'ok' && (routing?.mode !== 'manual' || p.id === routing.manual_provider))) return null;
  return (
    <p className="stage__notice" role="status">
      {providers.some((p) => p.state === 'testing') ? 'Testing your models. This can take a minute.' : 'No model is ready.'}
      <button className="btn btn--ghost" onClick={() => setView('settings')}>Settings</button>
    </p>
  );
}

export function Console() {
  const transcript = useHud((s) => s.transcript);
  const old = useHud((s) => s.old);
  const busy = useHud((s) => s.busy);
  // After an answer Jarvis listens again. The answer stays until the first words of the next request.
  const hearing = useHud((s) => s.voice.active && !waitsForMore(s));
  const asking = useHud((s) => s.approvals.length > 0);
  const steps = useHud((s) => s.activity);
  const hotkey = useHud((s) => s.hotkeys.summon);
  const online = useHud((s) => s.conn === 'online');
  const [history, setHistory] = useState(false);
  const said = exchangeOf(transcript, old);
  const panels = history ? [] : panelsOf(steps);
  const answer = said.filter((i) => i.kind === 'assistant').map((i) => i.text).join('\n');
  const long = answer.length > 240 || answer.includes('```') || answer.split('\n').length > 4 || /^\s*([-*]|\d+\.)\s/m.test(answer);
  // News is part of the exchange while that has room for it, and stands above the message field otherwise.
  const apart: TranscriptItem[] = asking || hearing || long ? said.filter((i) => i.kind === 'notice').slice(-2) : [];
  const quiet = said.length === 0 && !asking && !hearing;
  // The globe is as large as what stands below it allows.
  const share = quiet ? 'quiet' : asking || long ? 'small' : 'middle';
  return (
    <div className={`console${history ? ' console--history' : ''}`}>
      <main className={`stage stage--${share}${panels.length ? ' stage--facts' : ''}`} aria-label="Console">
        <Core said={said.length > 0} />
        {panels.length > 0 && <Facts panels={panels} />}
        {asking ? <Approvals /> : hearing ? <VoiceOverlay /> : said.length > 0 ? <Exchange items={said.filter((i) => !apart.includes(i))} long={long} />
          : <p className="stage__hint">{online && <>Press <kbd>{hotkey}</kbd> in any app, then type what you need.</>}</p>}
        <ModelNotice />
        {apart.length > 0 && <div className="stage__news" role="status">{apart.map((i) => <Item key={i.id} it={i} name="" />)}</div>}
        <CommandBar />
        {transcript.length > 0 && (
          <div className="corner glass">
            <button className={history ? 'is-on' : ''} aria-pressed={history} onClick={() => setHistory(!history)} aria-label="History" title="Earlier in this conversation"><History size={15} aria-hidden="true" /></button>
            <button disabled={busy || !online} onClick={() => { setHistory(false); send({ type: 'conversation.new' }); }} aria-label="New conversation" title="New conversation"><Plus size={16} aria-hidden="true" /></button>
          </div>
        )}
      </main>
      {history && <Transcript />}
    </div>
  );
}
