import { useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import {
  Archive, CalendarDays, Car, Check, CircleStop, CloudSun, HeartPulse, ListTodo, Mail, Maximize2, Mic, Minimize2,
  Newspaper, Plus, RefreshCw, Rss, SendHorizontal, Smartphone, Trash2,
} from 'lucide-react';
import { Block, Markdown } from './Hud';
import type { Connections, DeskSnapshot, DeskWidget, HealthSummary } from './protocol';
import { send } from './socket';
import { useHud } from './store';
import { RoadBars, TrafficMap, TrafficTiles } from './Traffic';
import { DayChart, WeatherTiles, WeekStrip } from './Weather';

const TABS = ['home', 'life', 'comms', 'work', 'you'] as const;
type Tab = typeof TABS[number];
const TAB_LABEL: Record<Tab, string> = { home: 'Home', life: 'Life', comms: 'Comms', work: 'Work', you: 'You' };
type CardId = 'weather' | 'todo' | 'agenda' | 'messages' | 'news' | 'health' | 'memos' | 'traffic' | 'connections';
// Which cards each tab shows, in order.
const LAYOUT: Record<Tab, CardId[]> = {
  home: ['weather', 'todo', 'agenda', 'messages', 'news'],
  life: ['weather', 'health', 'traffic', 'agenda'],
  comms: ['messages', 'memos'],
  work: ['todo', 'agenda', 'news'],
  you: ['health', 'connections', 'memos'],
};

const clock = (iso: string) => iso.slice(11, 16);
export const dayLabel = (iso: string) => {
  const d = new Date(iso.length === 10 ? `${iso}T12:00` : iso);
  const today = new Date();
  const diff = Math.round((new Date(d.toDateString()).getTime() - new Date(today.toDateString()).getTime()) / 86_400_000);
  const day = diff === 0 ? 'Today' : diff === 1 ? 'Tomorrow' : diff === -1 ? 'Yesterday' : d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
  return iso.length > 10 ? `${day} ${clock(iso)}` : day;
};
const act = (action: Parameters<typeof send>[0] & { type: 'desk.action' }) => send(action);
const hm = (minutes: number) => `${Math.floor(minutes / 60)}h ${String(Math.round(minutes % 60)).padStart(2, '0')}`;

interface CardProps { desk: DeskSnapshot; open: boolean; toggle: () => void; tab: Tab }

function Card({ id, title, aside, open, toggle, wide, children, delay = 0 }: {
  id: CardId; title: string; aside?: string; open: boolean; toggle: () => void; wide?: boolean; children: ReactNode; delay?: number;
}) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (open) ref.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }, [open]);
  return (
    <div ref={ref} id={`card-${id}`} className={`desk-card${wide ? ' desk-card--wide' : ''}${open ? ' desk-card--open' : ''}`} style={{ animationDelay: `${delay}ms` }}>
      <button className="desk-card__grow" onClick={toggle} aria-expanded={open} aria-label={open ? `Shrink ${title}` : `Expand ${title}`}>
        {open ? <Minimize2 size={12} aria-hidden="true" /> : <Maximize2 size={12} aria-hidden="true" />}
      </button>
      <Block title={title} aside={aside} delay={delay}>{children}</Block>
    </div>
  );
}

function Todos({ desk, open, toggle }: CardProps) {
  const [text, setText] = useState('');
  const add = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim() && act({ type: 'desk.action', action: 'todo_add', text: text.trim() })) setText('');
  };
  const { items, overdue, due_today: dueToday, count, done } = desk.todos;
  return (
    <Card id="todo" title="To do" open={open} toggle={toggle} delay={120}>
      <div className="desk-stats">
        <div className="desk-stat"><b>{count}</b><span>open</span></div>
        <div className={`desk-stat${overdue ? ' desk-stat--bad' : ''}`}><b>{overdue}</b><span>past due</span></div>
        <div className={`desk-stat${dueToday ? ' desk-stat--warn' : ''}`}><b>{dueToday}</b><span>due today</span></div>
      </div>
      {items.length === 0 ? <p className="muted">Nothing to do. Add something below, or just tell Jarvis.</p> : (
        <ul className="desk-list">
          {items.slice(0, open ? 14 : 6).map((t) => (
            <li key={t.id} className={`desk-todo desk-todo--${t.state}`}>
              <button className="desk-check" onClick={() => act({ type: 'desk.action', action: 'todo_done', id: t.id })} aria-label={`Mark done: ${t.title}`}><Check size={12} aria-hidden="true" /></button>
              <span className="desk-todo__title">
                {t.priority === 'high' && <b className="desk-flag">!</b>}{t.title}
                {t.noticed_in && <em className="desk-todo__why">noticed in {t.noticed_in}{t.noticed_detail ? ` · ${t.noticed_detail}` : ''}</em>}
              </span>
              <time className="desk-todo__due" dateTime={t.due || undefined}>{t.due ? dayLabel(t.due) : 'no time set'}</time>
            </li>
          ))}
        </ul>
      )}
      {done.length > 0 && (
        <details className="desk-done" open={open}>
          <summary>Done · {done.length}</summary>
          <ul className="desk-list">{done.map((t) => <li key={t.id} className="desk-row"><span><s>{t.title}</s></span><time dateTime={t.done_at}>{dayLabel(t.done_at)}</time></li>)}</ul>
        </details>
      )}
      <form className="desk-add" onSubmit={add}>
        <label className="sr-only" htmlFor="desk-todo">New to-do</label>
        <input id="desk-todo" value={text} maxLength={300} placeholder="Add a to-do…  (add “@ tomorrow 9am” for a due time)" onChange={(e) => setText(e.target.value)} />
        <button className="btn" type="submit" disabled={!text.trim()} aria-label="Add to-do"><Plus size={13} aria-hidden="true" /></button>
      </form>
    </Card>
  );
}

function Agenda({ desk, open, toggle }: CardProps) {
  const feeds = desk.calendar?.feeds ?? 0;
  return (
    <Card id="agenda" title="Coming up" aside={feeds ? `next 36 hours · ${feeds} calendar${feeds === 1 ? '' : 's'}` : 'next 36 hours'} open={open} toggle={toggle} delay={180}>
      {desk.agenda.length === 0 ? <p className="muted">Nothing scheduled for today or tomorrow.</p> : (
        <ul className="desk-list">
          {desk.agenda.slice(0, open ? 12 : 6).map((e, i) => (
            <li key={`${e.time}-${i}`} className="desk-row">
              <time dateTime={e.time}>{dayLabel(e.time)}</time>
              <span>{e.title}</span>
              <i className="desk-kind">{e.kind}</i>
            </li>
          ))}
        </ul>
      )}
      {feeds === 0 && <p className="muted desk-fine">Reminders, schedules and timed to-dos show here. Add a calendar under You → Connections to see its events too.</p>}
    </Card>
  );
}

function Inbox({ desk, open, toggle }: CardProps) {
  const { counts, latest, sources } = desk.inbox;
  const channels = Object.entries(counts.unread_by_channel);
  return (
    <Card id="messages" title="Messages" wide={open} open={open} toggle={toggle} delay={240}
      aside={`${counts.total_unread} unread${counts.urgent_unread ? ` · ${counts.urgent_unread} urgent` : ''}`}>
      <div className="desk-chips">
        {channels.length === 0 && <span className="muted">{sources.length ? 'All caught up.' : 'No channel is connected yet.'}</span>}
        {channels.map(([channel, n]) => <span key={channel} className="desk-chip"><b>{n}</b> {channel}</span>)}
        <button className="btn desk-chips__sync" onClick={() => act({ type: 'desk.action', action: 'inbox_sync' })}><RefreshCw size={12} aria-hidden="true" /> Sync</button>
      </div>
      {latest.length > 0 && (
        <ul className="desk-list">
          {latest.slice(0, open ? 10 : 5).map((m) => (
            <li key={m.id} className={`desk-msg${m.read ? '' : ' is-unread'}${m.priority === 'high' ? ' is-urgent' : ''}`}>
              <i className="desk-kind">{m.channel}</i>
              <span className="desk-msg__from">{m.sender}</span>
              <span className="desk-msg__text">{m.subject || m.preview}</span>
              <time dateTime={m.time}>{dayLabel(m.time)}</time>
              {!m.read && <button className="desk-icon" onClick={() => act({ type: 'desk.action', action: 'inbox_read', id: m.id })} aria-label={`Mark read: ${m.subject || m.sender}`}><Mail size={12} aria-hidden="true" /></button>}
              <button className="desk-icon" onClick={() => act({ type: 'desk.action', action: 'inbox_archive', id: m.id })} aria-label={`Archive: ${m.subject || m.sender}`}><Archive size={12} aria-hidden="true" /></button>
            </li>
          ))}
        </ul>
      )}
      {sources.length === 0 && <p className="muted desk-fine">Connect email in Settings, or Telegram, Slack and Discord under You → Connections.</p>}
    </Card>
  );
}

function News({ desk, open, toggle }: CardProps) {
  const { items, feeds, by_hour: byHour, by_kind: byKind, freshness, recurring } = desk.news;
  const peak = Math.max(1, ...byHour.map((h) => h.count));
  const freshPeak = Math.max(1, ...(freshness ?? []).map((f) => f.count));
  const topicPeak = Math.max(1, ...(recurring ?? []).map((r) => r.count));
  return (
    <Card id="news" title="Situation" wide={open} open={open} toggle={toggle} delay={300} aside={feeds ? `${items.length} stories · ${feeds} feed${feeds === 1 ? '' : 's'} · last 24 h` : undefined}>
      {feeds === 0 ? (
        <div className="desk-empty">
          <p className="muted">No feeds are followed yet. Jarvis can read local headlines, weather and traffic news on a schedule and warn you when something serious turns up.</p>
          <button className="btn btn--primary" onClick={() => act({ type: 'desk.action', action: 'feeds_add_local' })}><Rss size={13} aria-hidden="true" /> Follow local news</button>
        </div>
      ) : (
        <>
          <div className="desk-chips">
            {Object.entries(byKind).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([kind, n]) => <span key={kind} className="desk-chip"><b>{n}</b> {kind}</span>)}
            <button className="btn desk-chips__sync" onClick={() => act({ type: 'desk.action', action: 'feeds_refresh' })}><RefreshCw size={12} aria-hidden="true" /> Refresh</button>
          </div>
          <div className={open ? 'desk-split' : undefined}>
            {byHour.length > 1 && (
              <figure className="desk-week">
                <figcaption>Stories by hour</figcaption>
                <div className="desk-bars" role="img" aria-label={`Stories per hour, up to ${peak}`}>
                  {byHour.map((h) => <i key={h.hour} style={{ height: `${Math.max(6, (h.count / peak) * 100)}%` }} title={`${h.hour.slice(11)}:00 · ${h.count}`} />)}
                </div>
              </figure>
            )}
            {open && freshness && (
              <figure className="desk-week">
                <figcaption>How fresh</figcaption>
                <ol className="desk-hbars">{freshness.map((f) => <li key={f.label}><span>{f.label}</span><i aria-hidden="true"><b style={{ width: `${(f.count / freshPeak) * 100}%` }} /></i><em>{f.count}</em></li>)}</ol>
              </figure>
            )}
            {open && recurring && recurring.length > 0 && (
              <figure className="desk-week">
                <figcaption>What keeps coming up</figcaption>
                <ol className="desk-hbars">{recurring.map((r) => <li key={r.topic}><span>{r.topic}</span><i aria-hidden="true"><b style={{ width: `${(r.count / topicPeak) * 100}%` }} /></i><em>{r.count}</em></li>)}</ol>
              </figure>
            )}
          </div>
          {items.length === 0 ? <p className="muted">Nothing new in the last day.</p> : (
            <ul className="desk-list">
              {items.slice(0, open ? 50 : 5).map((n) => (
                <li key={n.id} className={`desk-news desk-news--${n.severity}`}>
                  <span className="desk-news__title">{n.title}</span>
                  <span className="desk-news__meta">{n.source} · {dayLabel(n.time)}{n.severity !== 'info' && <b> · {n.severity}</b>}</span>
                </li>
              ))}
            </ul>
          )}
          {open && desk.news.feed_list && desk.news.feed_list.length > 0 && (
            <details className="desk-sources">
              <summary className="desk-sources__toggle">{desk.news.feed_list.length} sources</summary>
              <ul className="desk-sources__list">
                {desk.news.feed_list.map((f: any) => (
                  <li key={f.id} className={f.error ? 'desk-sources__err' : undefined}>
                    <span>{f.name}</span><em>{f.items}</em>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </Card>
  );
}

function Memos({ desk, open, toggle }: CardProps) {
  const { items, recording, seconds } = desk.memos;
  const [elapsed, setElapsed] = useState(seconds);
  useEffect(() => {
    setElapsed(seconds);
    if (!recording) return;
    const started = Date.now() - seconds * 1000;
    const id = window.setInterval(() => setElapsed((Date.now() - started) / 1000), 500);
    return () => window.clearInterval(id);
  }, [recording, seconds]);
  const mmss = (s: number) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  return (
    <Card id="memos" title="Voice memos" open={open} toggle={toggle} delay={360} aside={recording ? `recording ${mmss(elapsed)}` : undefined}>
      {recording ? (
        <button className="btn btn--danger desk-rec is-live" onClick={() => act({ type: 'desk.action', action: 'memo_stop' })}><CircleStop size={14} aria-hidden="true" /> Stop and transcribe</button>
      ) : (
        <button className="btn desk-rec" onClick={() => act({ type: 'desk.action', action: 'memo_start' })}><Mic size={14} aria-hidden="true" /> Record a memo</button>
      )}
      {items.length === 0 ? <p className="muted">Recordings are transcribed on this computer and kept here.</p> : (
        <ul className="desk-list">
          {items.map((m) => (
            <li key={m.id} className="desk-row">
              <time dateTime={m.created}>{dayLabel(m.created)}</time>
              <span>{m.title}</span>
              <i className="desk-kind">{m.duration ? mmss(m.duration) : `${m.word_count} w`}</i>
              <button className="desk-icon" onClick={() => act({ type: 'desk.action', action: 'memo_delete', id: m.id })} aria-label={`Delete memo: ${m.title}`}><Trash2 size={12} aria-hidden="true" /></button>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

// ---- Health ----------------------------------------------------------------------------------------

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

function Spark({ title, values, unit, labels }: { title: string; values: (number | null)[]; unit: string; labels: string[] }) {
  const known = values.filter((v): v is number => v !== null);
  if (known.length < 2) return null;
  const lo = Math.min(...known), hi = Math.max(...known), span = Math.max(1, hi - lo);
  const W = 220, H = 56;
  const pts = values.map((v, i) => (v === null ? null : { x: 4 + (i / (values.length - 1)) * (W - 8), y: 6 + (1 - (v - lo) / span) * (H - 16) }));
  const d = pts.filter((p): p is { x: number; y: number } => p !== null).map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(' ');
  const last = known[known.length - 1];
  return (
    <figure className="health-spark">
      <figcaption><span>{title}</span><b>{Number.isInteger(last) ? last : last.toFixed(1)}</b><i>{unit}</i></figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`${title} over ${labels.length} days, from ${lo} to ${hi} ${unit}`}>
        <path d={d} className="health-spark__line" pathLength={1} />
        {pts.map((p, i) => p && <circle key={labels[i]} cx={p.x} cy={p.y} r={i === pts.length - 1 ? 3 : 1.6} />)}
      </svg>
    </figure>
  );
}

function SleepWeek({ week }: { week: HealthSummary['week'] }) {
  const nights = week.map((d) => ({
    date: String(d.date), deep: num(d.deep_minutes) ?? 0, rem: num(d.rem_minutes) ?? 0, light: num(d.light_minutes) ?? 0, total: num(d.sleep_minutes) ?? 0,
  }));
  const peak = Math.max(...nights.map((n) => Math.max(n.total, n.deep + n.rem + n.light)));
  if (!peak) return null;
  return (
    <figure className="health-sleep">
      <figcaption>Sleep · {nights.length} nights <span><i className="is-deep" /> deep <i className="is-rem" /> REM <i className="is-light" /> light</span></figcaption>
      <ol>
        {nights.map((n) => {
          const staged = n.deep + n.rem + n.light;
          const rest = Math.max(0, n.total - staged);
          return (
            <li key={n.date} title={`${n.date} · ${n.total ? hm(n.total) : 'no data'}`}>
              <div style={{ height: `${(Math.max(n.total, staged) / peak) * 100}%` }} role="img" aria-label={`${n.date}: ${n.total ? hm(n.total) : 'no data'}`}>
                {n.deep > 0 && <b className="is-deep" style={{ flex: n.deep }} />}
                {n.rem > 0 && <b className="is-rem" style={{ flex: n.rem }} />}
                {n.light > 0 && <b className="is-light" style={{ flex: n.light }} />}
                {rest > 0 && <b className="is-plain" style={{ flex: rest }} />}
              </div>
              <span>{new Date(`${n.date}T12:00`).toLocaleDateString(undefined, { weekday: 'narrow' })}</span>
            </li>
          );
        })}
      </ol>
    </figure>
  );
}

function Health({ desk, open, toggle }: CardProps) {
  const h = desk.health;
  const get = (metric: string) => h.last_night?.[metric] ?? h.today?.[metric];
  const tile = (metric: string, label: string, format: (v: number) => string, sub?: string) => {
    const r = get(metric);
    if (!r) return null;
    return <div key={metric} className="desk-stat"><b>{format(r.value)}</b><span>{label}{r.estimated ? ' · est.' : ''}</span>{sub && <em>{sub}</em>}</div>;
  };
  const efficiency = get('sleep_efficiency');
  const tiles = [
    tile('sleep_score', 'sleep score', (v) => v.toFixed(0)),
    tile('sleep_minutes', 'slept', hm, efficiency ? `${efficiency.value.toFixed(0)}% efficient` : undefined),
    tile('deep_minutes', 'deep', hm), tile('rem_minutes', 'REM', hm),
    tile('resting_hr', 'resting HR', (v) => v.toFixed(0), 'bpm'), tile('hrv_ms', 'HRV', (v) => v.toFixed(0), 'ms'),
    tile('vo2_max', 'VO2 max', (v) => v.toFixed(0)), tile('recovery', 'recovery', (v) => `${v.toFixed(0)}%`),
    tile('steps', 'steps today', (v) => v.toLocaleString()), tile('active_minutes', 'active min', (v) => v.toFixed(0)),
    tile('spo2', 'SpO₂', (v) => `${v.toFixed(0)}%`), tile('stress', 'stress', (v) => v.toFixed(0)),
  ].filter(Boolean);
  const labels = h.week.map((d) => String(d.date));
  const series = (metric: string) => h.week.map((d) => num(d[metric]));
  const live = h.sources.filter((s) => s.connected && s.kind !== 'manual');
  return (
    <Card id="health" title="Health" wide={open} open={open} toggle={toggle} delay={420}
      aside={live.length ? `${live.map((s) => s.label).join(', ')}${h.last_sync ? ` · ${dayLabel(h.last_sync)}` : ''}` : undefined}>
      {tiles.length === 0 ? (
        <div className="desk-empty">
          <p className="muted">No health data yet. Connect a wearable under You → Connections (Galaxy Watch through Samsung Health, Apple Watch, Fitbit, Oura, Whoop, Ultrahuman, Withings, Garmin), or say “log 2000 steps” or “I slept 7 hours”.</p>
        </div>
      ) : (
        <>
          <div className="desk-stats desk-stats--health">{open ? tiles : tiles.slice(0, 4)}</div>
          <SleepWeek week={h.week} />
          {open && (
            <div className="health-sparks">
              <Spark title="Recovery" values={series('recovery')} unit="%" labels={labels} />
              <Spark title="HRV" values={series('hrv_ms')} unit="ms" labels={labels} />
              <Spark title="Resting heart rate" values={series('resting_hr')} unit="bpm" labels={labels} />
              <Spark title="Steps" values={series('steps')} unit="" labels={labels} />
            </div>
          )}
        </>
      )}
      {tiles.some((t) => t !== null) && Object.values({ ...h.today, ...h.last_night }).some((r) => r.estimated) && (
        <p className="muted desk-fine">“est.” marks a figure Jarvis worked out from your other readings because your device did not report it.</p>
      )}
    </Card>
  );
}

// ---- Traffic ---------------------------------------------------------------------------------------

function Traffic({ desk, open, toggle }: CardProps) {
  const t = desk.traffic;
  return (
    <Card id="traffic" title="Traffic" wide open={open} toggle={toggle} delay={200} aside={t?.configured ? `${t.place} · ${clock(t.fetched_at)}` : undefined}>
      {!t || !t.configured ? (
        <div className="desk-empty">
          <p className="muted">{t?.error || 'Live traffic needs a key from a map provider.'}</p>
          <p className="muted desk-fine">Add a TomTom, HERE, Azure Maps, Mapbox, Google Maps or MapQuest key under Settings → Keys; You → Connections lists the exact names.</p>
        </div>
      ) : (
        <>
          <TrafficTiles report={t} />
          <div className={open ? 'desk-split desk-split--map' : undefined}>
            <TrafficMap report={t} tall={open} />
            <div>
              <RoadBars report={t} />
              {t.items.length > 0 && (
                <ul className="desk-list">
                  {t.items.slice(0, open ? 10 : 3).map((i) => (
                    <li key={i.id} className={`desk-news desk-news--${i.severity}`}>
                      <span className="desk-news__title">{i.road ? `${i.road}: ` : ''}{i.description}</span>
                      <span className="desk-news__meta">{i.kind}{i.delay_min ? ` · ${Math.round(i.delay_min)} min delay` : ''}</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
          {t.error && <p className="muted desk-fine">{t.error}</p>}
        </>
      )}
    </Card>
  );
}

// ---- Connections (You tab) -------------------------------------------------------------------------

function Row({ label, ok, note, tag }: { label: string; ok: boolean; note: string; tag?: string }) {
  return (
    <li className={`conn-row${ok ? ' is-on' : ''}`}>
      <i aria-hidden="true" /><b>{label}</b>{tag && <span className="desk-kind">{tag}</span>}
      <span className="conn-row__state">{ok ? 'connected' : 'not connected'}</span>
      <p>{note}</p>
    </li>
  );
}

function ConnectionsCard({ open, toggle }: CardProps) {
  const c: Connections | null = useHud((s) => s.connections);
  const conn = useHud((s) => s.conn);
  const [path, setPath] = useState('');
  useEffect(() => { if (conn === 'online') send({ type: 'connections.get' }); }, [conn]);
  if (!c) return <Card id="connections" title="Connections" open={open} toggle={toggle}><p className="muted">Checking what is connected…</p></Card>;
  const phone = c.phone;
  return (
    <Card id="connections" title="Connections" wide open={open} toggle={toggle} delay={300} aside="keys are added in Settings → Keys">
      <div className="conn-grid">
        <section aria-label="Wearables">
          <h3>Wearables and health</h3>
          <ul>{c.health.map((s) => <Row key={s.id} label={s.label} ok={s.connected} tag={s.region_note || s.kind} note={s.error || s.needs + (s.verified || s.kind !== 'live' ? '' : ' Not yet confirmed against the live service.')} />)}</ul>
          <form className="desk-add" onSubmit={(e) => { e.preventDefault(); if (path.trim() && send({ type: 'health.action', action: 'import', path: path.trim() })) setPath(''); }}>
            <label className="sr-only" htmlFor="health-path">Health export file or folder</label>
            <input id="health-path" value={path} maxLength={1000} placeholder="Path to a Samsung Health, Apple Health, Fitbit or CSV export…" onChange={(e) => setPath(e.target.value)} />
            <button className="btn" type="submit" disabled={!path.trim()}>Import</button>
            <button className="btn" type="button" onClick={() => send({ type: 'health.action', action: 'sync' })}><RefreshCw size={12} aria-hidden="true" /> Sync</button>
          </form>
        </section>
        <section aria-label="Maps and traffic">
          <h3>Maps and traffic</h3>
          <ul>{c.maps.map((m) => {
            const names = m.key_names?.length ? m.key_names : m.key_name ? [m.key_name] : [];
            return <Row key={m.id} label={m.label} ok={m.configured} tag={m.recommended ? 'suggested here' : undefined}
              note={m.error || `${names.length ? `Key name${names.length > 1 ? 's' : ''}: ${names.join(', ')}. ` : ''}${m.key_help}${m.note ? ` ${m.note}` : ''}${m.verified || !names.length ? '' : ' Not yet confirmed against the live service.'}`} />;
          })}</ul>
        </section>
        {([['Weather, air quality and alerts', c.providers.weather], ['News services', c.providers.news], ['Phone-call services', c.providers.calls]] as const).map(([title, list]) => (
          <section key={title} aria-label={title}>
            <h3>{title}</h3>
            <ul>{list.map((p) => <Row key={p.id} label={p.label} ok={p.configured} tag={p.kind || (p.regions.includes(c.country) ? 'local' : undefined)}
              note={p.error || `${p.keys.length ? `Key name${p.keys.length > 1 ? 's' : ''}: ${p.keys.join(', ')}. ` : ''}${p.help}${p.note ? ` ${p.note}` : ''}${p.verified || !p.keys.length ? '' : ' Not yet confirmed against the live service.'}`} />)}</ul>
          </section>
        ))}
        <section aria-label="Message channels">
          <h3>Message channels</h3>
          <ul>{c.channels.map((ch) => <Row key={ch.id} label={ch.label} ok={ch.configured} tag={ch.kind} note={ch.error || ch.needs} />)}</ul>
          <h3>Calendars</h3>
          <ul><Row label={`${c.calendar.feeds} calendar feed${c.calendar.feeds === 1 ? '' : 's'}`} ok={c.calendar.feeds > 0} note={c.calendar.errors[0] || c.calendar.needs} /></ul>
        </section>
        <section aria-label="Phone">
          <h3><Smartphone size={13} aria-hidden="true" /> Phone on your Wi-Fi</h3>
          <p className="muted desk-fine">Off by default. When on, Jarvis also answers on your home network so a paired phone can open a small Desk. The connection is not encrypted, so use it only on a network you trust.</p>
          <div className="desk-chips">
            <button className="btn" onClick={() => send({ type: 'phone.action', action: phone.enabled ? 'disable' : 'enable' })}>{phone.enabled ? 'Turn off' : 'Turn on'}</button>
            {phone.enabled && <button className="btn btn--primary" onClick={() => send({ type: 'phone.action', action: phone.pairing.active ? 'cancel_pairing' : 'pair' })}>{phone.pairing.active ? 'Cancel pairing' : 'Pair a phone'}</button>}
          </div>
          {phone.enabled && phone.url && <p>Open <code className="mono">{phone.url}</code> on the phone.</p>}
          {phone.pairing.active && phone.pairing.code && <p className="conn-code" aria-live="polite">Pairing code <b>{phone.pairing.code}</b> <span className="muted">valid for {phone.pairing.expires_in} s</span></p>}
          <ul>
            {phone.devices.map((d) => (
              <li key={d.id} className="conn-row is-on"><i aria-hidden="true" /><b>{d.name}</b><span className="conn-row__state">paired {dayLabel(d.paired_at)}</span>
                <button className="desk-icon" onClick={() => send({ type: 'phone.action', action: 'revoke', id: d.id })} aria-label={`Unpair ${d.name}`}><Trash2 size={12} aria-hidden="true" /></button></li>
            ))}
          </ul>
          {phone.error && <p className="wx__error" role="alert">{phone.error}</p>}
          {phone.enabled && (
            <details className="desk-done">
              <summary>Send watch and health data from the phone</summary>
              <p className="desk-fine muted">For a Galaxy Watch: Samsung Health → Health Connect on the phone, then an automation app posts the readings here. Create a token for that app; it can only add health readings.</p>
              <button className="btn" onClick={() => send({ type: 'phone.action', action: 'push_token' })}>Create a health token</button>
              {c.push_token && <p className="conn-token" aria-live="polite">Copy this now, it is not shown again: <code className="mono">{c.push_token.token}</code><br />Post to <code className="mono">{c.push_token.url}</code></p>}
              <pre className="desk-fine muted conn-help">{c.health_push_help}</pre>
            </details>
          )}
        </section>
      </div>
    </Card>
  );
}

function Widget({ widget }: { widget: DeskWidget }) {
  const data = widget.data;
  const series = (data?.series ?? []).filter((p) => typeof p.value === 'number') as { label?: string; value: number }[];
  const peak = Math.max(1, ...series.map((p) => p.value));
  const numeric = typeof data?.value === 'number' ? data.value : null;
  return (
    <div className="desk-card">
      <Block title={widget.title} aside={data ? `${data.trend === 'up' ? '▲ ' : data.trend === 'down' ? '▼ ' : ''}${clock(data.timestamp)}` : undefined}>
        {!data ? <p className="muted">Waiting for its first reading.</p> : (
          <>
            {data.value !== null && data.value !== undefined && <p className="desk-big">{String(data.value)}<span>{data.label}</span></p>}
            {widget.type === 'gauge' && numeric !== null && (
              <div className="desk-gauge" role="img" aria-label={`${numeric} of ${Number(widget.config?.max ?? 100)}`}><i style={{ width: `${Math.min(100, (numeric / Number(widget.config?.max ?? 100)) * 100)}%` }} /></div>
            )}
            {widget.type === 'list' ? (
              <ul className="desk-list">{(data.series ?? []).slice(0, 8).map((p, i) => <li key={i} className="desk-row"><span>{String(p.label ?? '')}</span><i className="desk-kind">{String(p.value ?? '')}</i></li>)}</ul>
            ) : series.length > 1 && (
              <div className="desk-bars desk-bars--tall" role="img" aria-label={`${widget.title}: ${series.length} points, up to ${peak}`}>
                {series.map((p, i) => <i key={i} style={{ height: `${Math.max(4, (p.value / peak) * 100)}%` }} title={`${p.label ?? i} · ${p.value}`} />)}
              </div>
            )}
          </>
        )}
      </Block>
    </div>
  );
}

// ---- Ask, shortcuts and the glance rail ---------------------------------------------------------------

function Ask() {
  const [text, setText] = useState('');
  const busy = useHud((s) => s.busy);
  const agent = useHud((s) => s.agent);
  const last = useHud((s) => { for (let i = s.transcript.length - 1; i >= 0; i--) { const t = s.transcript[i]; if (t.kind === 'assistant') return t; } return null; });
  const asked = useRef(false);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim() && !busy && send({ type: 'user.message', text: text.trim() })) { asked.current = true; setText(''); }
  };
  return (
    <section className="desk-ask" aria-label="Ask Jarvis">
      <form onSubmit={submit}>
        <label className="sr-only" htmlFor="desk-ask">Ask Jarvis</label>
        <input id="desk-ask" value={text} maxLength={4000} placeholder="Ask for anything, or say its name…" onChange={(e) => setText(e.target.value)} />
        <button className="btn btn--primary" type="submit" disabled={!text.trim() || busy} aria-label="Send"><SendHorizontal size={14} aria-hidden="true" /></button>
      </form>
      <div className="desk-ask__reply" aria-live="polite">
        {busy && <p className="desk-ask__state">{agent === 'acting' ? 'Working…' : agent === 'awaiting_approval' ? 'Needs your approval in the Console' : 'Thinking…'}</p>}
        {asked.current && last && <Markdown text={last.text} />}
      </div>
    </section>
  );
}

const SHORTCUTS: { card: CardId; tab: Tab; label: string; icon: typeof Mail }[] = [
  { card: 'agenda', tab: 'home', label: 'Plan', icon: CalendarDays }, { card: 'messages', tab: 'comms', label: 'Unread', icon: Mail },
  { card: 'todo', tab: 'home', label: 'To do', icon: ListTodo }, { card: 'health', tab: 'you', label: 'Sleep', icon: HeartPulse },
  { card: 'weather', tab: 'home', label: 'Weather', icon: CloudSun }, { card: 'news', tab: 'work', label: 'News', icon: Newspaper },
  { card: 'traffic', tab: 'life', label: 'Traffic', icon: Car }, { card: 'memos', tab: 'comms', label: 'Memo', icon: Mic },
  { card: 'connections', tab: 'you', label: 'Connect', icon: Smartphone },
];

function Glance({ desk }: { desk: DeskSnapshot }) {
  const report = desk.weather.report;
  const slept = desk.health.last_night?.sleep_minutes;
  const today = desk.now.slice(0, 10);
  const events = desk.agenda.filter((e) => e.time.slice(0, 10) === today).length;
  const unread = desk.inbox.counts.total_unread;
  const needs = desk.waiting.length;
  const ring = Math.min(1, unread / 30);
  const recovery = desk.health.week.map((d) => num(d.recovery));
  return (
    <aside className="desk-glance" aria-label="At a glance">
      <p className="desk-glance__lead">{needs ? `${needs} thing${needs === 1 ? '' : 's'} need${needs === 1 ? 's' : ''} you` : 'Nothing is waiting on you'}</p>
      <div className="desk-stats">
        <div className="desk-stat"><b>{slept ? hm(slept.value) : '—'}</b><span>slept</span></div>
        <div className="desk-stat"><b>{events}</b><span>event{events === 1 ? '' : 's'} today</span></div>
        <div className="desk-stat"><b>{report ? `${Math.round(report.current.temperature ?? 0)}°` : '—'}</b><span>{report ? report.current.condition.toLowerCase() : 'weather'}</span></div>
      </div>
      {report && <Block title="The day" delay={120}><DayChart hours={report.today} day={report.daily[0]} nowIso={report.current.time} unit={report.units.temperature} /></Block>}
      <Block title="Waiting on you" aside={needs ? String(needs) : undefined} delay={180}>
        {needs === 0 ? <p className="muted">All clear.</p> : (
          <ul className="desk-list">
            {desk.waiting.map((wt) => (
              <li key={`${wt.kind}-${wt.id}`} className={`desk-row${wt.urgent ? ' is-urgent' : ''}`}>
                {wt.urgent && <b className="desk-flag" aria-label="urgent">!</b>}<span>{wt.title}</span><i className="desk-kind">{wt.label}</i>
              </li>
            ))}
          </ul>
        )}
      </Block>
      <div className="desk-glance__pair">
        <figure className="desk-ring" role="img" aria-label={`${unread} unread messages`}>
          <svg viewBox="0 0 64 64"><circle cx="32" cy="32" r="26" className="desk-ring__track" /><circle cx="32" cy="32" r="26" className="desk-ring__value" pathLength={1} style={{ strokeDasharray: `${ring} 1` }} /></svg>
          <figcaption><b>{unread}</b><span>unread</span></figcaption>
        </figure>
        <Spark title="Recovery · 7 days" values={recovery} unit="%" labels={desk.health.week.map((d) => String(d.date))} />
      </div>
    </aside>
  );
}

export function DeskView() {
  const desk = useHud((s) => s.desk);
  const conn = useHud((s) => s.conn);
  const setView = useHud((s) => s.setView);
  const shown = useHud((s) => s.deskShow);
  const [tab, setTab] = useState<Tab>('home');
  const [open, setOpen] = useState<CardId | null>(null);
  useEffect(() => {
    if (conn !== 'online') return;
    send({ type: 'desk.get' });
    const id = window.setInterval(() => send({ type: 'desk.get' }), 5 * 60_000);
    return () => window.clearInterval(id);
  }, [conn]);
  // "Show me my health data": Jarvis names a card, the Desk switches to its tab and opens it.
  useEffect(() => {
    if (!shown || shown.card === 'desk' || shown.card === 'weather') return;
    const next = (TABS as readonly string[]).includes(shown.tab) ? (shown.tab as Tab) : tab;
    setTab(next);
    setOpen(shown.card as CardId);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [shown?.tick]);

  if (!desk) return <div className="view desk"><p className="muted" role="status">Gathering your day…</p></div>;
  const report = desk.weather.report;
  const go = (card: CardId, target: Tab) => { if (card === 'weather') { setView('weather'); return; } setTab(target); setOpen(card); };
  const props = (id: CardId): CardProps => ({ desk, tab, open: open === id, toggle: () => setOpen(open === id ? null : id) });
  const cards: Record<CardId, () => ReactNode> = {
    weather: () => (
      <div key="weather" className="desk-card desk-card--wide">
        <Block title="Weather" delay={60} aside={report ? report.place.name : undefined}>
          {report ? (
            <button className="desk-weather" onClick={() => setView('weather')} aria-label="Open the full weather view">
              <WeatherTiles report={report} only={['now', 'feel', 'aqi']} />
              <WeekStrip days={report.daily} unit={report.units.temperature} compact />
            </button>
          ) : <p className="muted">{desk.weather.error || 'Weather is not available.'}</p>}
        </Block>
      </div>
    ),
    todo: () => <Todos key="todo" {...props('todo')} />,
    agenda: () => <Agenda key="agenda" {...props('agenda')} />,
    messages: () => <Inbox key="messages" {...props('messages')} />,
    news: () => <News key="news" {...props('news')} />,
    health: () => <Health key="health" {...props('health')} />,
    memos: () => <Memos key="memos" {...props('memos')} />,
    traffic: () => <Traffic key="traffic" {...props('traffic')} />,
    connections: () => <ConnectionsCard key="connections" {...props('connections')} />,
  };

  return (
    <div className="view desk">
      <header className="view__head desk__head">
        <div>
          <h1>{desk.greeting}</h1>
          <p className="desk__brief">{desk.briefing}</p>
        </div>
        <button className="btn" onClick={() => send({ type: 'desk.get', fresh: true })} aria-label="Refresh everything"><RefreshCw size={13} aria-hidden="true" /> Refresh</button>
      </header>
      <div className="desk__top">
        <Ask />
        <nav className="desk-shortcuts" aria-label="Shortcuts">
          {SHORTCUTS.map(({ card, tab: target, label, icon: Icon }) => (
            <button key={card} onClick={() => go(card, target)}><Icon size={16} aria-hidden="true" /><span>{label}</span></button>
          ))}
        </nav>
      </div>
      <div className="desk__tabs" role="tablist" aria-label="Desk sections">
        {TABS.map((name) => <button key={name} role="tab" aria-selected={tab === name} className={tab === name ? 'is-active' : ''} onClick={() => { setTab(name); setOpen(null); }}>{TAB_LABEL[name]}</button>)}
      </div>
      <div className={`desk__body${tab === 'home' ? ' desk__body--glance' : ''}`}>
        <div className="desk__grid" role="tabpanel" aria-label={TAB_LABEL[tab]}>
          {LAYOUT[tab].map((id) => cards[id]())}
          {desk.widgets.filter((wd) => wd.tab === tab).map((wd) => <Widget key={wd.id} widget={wd} />)}
        </div>
        {tab === 'home' && <Glance desk={desk} />}
      </div>
    </div>
  );
}
