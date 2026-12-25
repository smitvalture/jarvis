import { useEffect, useLayoutEffect, useRef } from 'react';
import { ClipboardList, CloudSun, LayoutDashboard, ListChecks, Minus, Settings as Cog, Square, TerminalSquare, WifiOff, Wrench, X } from 'lucide-react';
import { AuditView } from './Audit';
import { Console } from './Console';
import { Core } from './Core';
import { DeskView } from './Desk';
import { Backdrop, Scramble } from './Hud';
import { Onboarding } from './Onboarding';
import { RepairView } from './Repair';
import { RunsView } from './Runs';
import { SettingsView } from './Settings';
import { FLOATING, send } from './socket';
import { spokenName, useHud, type View } from './store';
import { WeatherView } from './Weather';

/** Every screen has its shortcut. The rail shows only talking, the Desk and Settings, plus what is open or needs the user. */
const RAIL: View[] = ['console', 'desk', 'settings'];
export const NAV: { id: View; label: string; icon: typeof Cog; key: string }[] = [
  { id: 'console', label: 'Console', icon: TerminalSquare, key: '1' },
  { id: 'desk', label: 'Desk', icon: LayoutDashboard, key: '6' },
  { id: 'weather', label: 'Weather', icon: CloudSun, key: '7' },
  { id: 'audit', label: 'Audit', icon: ClipboardList, key: '2' },
  { id: 'repair', label: 'Repair', icon: Wrench, key: '3' },
  { id: 'settings', label: 'Settings', icon: Cog, key: '4' },
  { id: 'runs', label: 'Runs', icon: ListChecks, key: '5' },
];

/** One line about what needs attention, or how to stop what is running. Nothing to say, nothing shown. */
function StatusChip() {
  const conn = useHud((s) => s.conn);
  const busy = useHud((s) => s.busy);
  const wake = useHud((s) => s.integrations?.wake);
  const killKey = useHud((s) => s.hotkeys.kill);
  const setView = useHud((s) => s.setView);
  if (conn !== 'online') return null; // the banner says so
  if (busy) return <span className="chip-s chip-s--quiet" title="Stops every request and answers no to every open question">Stop: {killKey}</span>;
  if (wake && (wake.silent || wake.state === 'error')) {
    return (
      <button className="chip-s chip-s--bad" onClick={() => setView('settings')} title={wake.silent ? 'The microphone sends no sound. It may be muted.' : wake.error}>
        <i aria-hidden="true" />{wake.silent ? 'Microphone silent' : 'Microphone not working'}
      </button>
    );
  }
  return null;
}

function TitleBar() {
  const name = useHud((s) => s.settings?.assistant_name) || 'J.A.R.V.I.S';
  const spoken = useHud(spokenName);
  const hasWindow = useHud((s) => s.hasWindow);
  const hides = useHud((s) => s.canBackground && (s.settings?.background?.keep_running ?? true));
  const closeLabel = hides ? 'Close the window (Jarvis keeps running in the background)' : 'Close and quit Jarvis';
  useEffect(() => { document.title = spoken; }, [spoken]);
  return (
    <header className="titlebar">
      <span className="wordmark pywebview-drag-region" aria-label={name}><i aria-hidden="true" /><Scramble text={name} /></span>
      <span className="titlebar__spacer pywebview-drag-region" />
      <div className="chips" role="status"><StatusChip /></div>
      {hasWindow && (
        <div className="winctl">
          <button onClick={() => send({ type: 'window.control', action: 'minimize' })} aria-label="Minimize"><Minus size={14} aria-hidden="true" /></button>
          <button onClick={() => send({ type: 'window.control', action: 'toggle_maximize' })} aria-label="Maximize or restore"><Square size={12} aria-hidden="true" /></button>
          <button className="winctl__close" onClick={() => send({ type: 'window.control', action: 'close' })} aria-label={closeLabel} title={closeLabel}><X size={14} aria-hidden="true" /></button>
        </div>
      )}
    </header>
  );
}

function Rail() {
  const view = useHud((s) => s.view);
  const setView = useHud((s) => s.setView);
  const pending = useHud((s) => s.approvals.length);
  const open = useHud((s) => s.selfheal.faults.filter((f) => f.status === 'open' || f.status === 'proposed').length);
  return (
    <nav className="rail glass" aria-label="Primary">
      {NAV.map(({ id, label, icon: Icon, key }) => {
        const count = view === id ? 0 : id === 'repair' ? open : id === 'console' ? pending : 0;
        if (!RAIL.includes(id) && view !== id && !count) return null;
        return (
          <button key={id} className={`rail__item${view === id ? ' is-active' : ''}`} aria-current={view === id ? 'page' : undefined} onClick={() => setView(id)}
            title={`${label} (Ctrl+${key})`} aria-label={count ? `${label}, ${count} waiting` : label}>
            <Icon size={18} aria-hidden="true" />
            {count > 0 && <b className="rail__badge" aria-hidden="true">{count}</b>}
          </button>
        );
      })}
    </nav>
  );
}

function ConnectionBanner() {
  const conn = useHud((s) => s.conn);
  const attempt = useHud((s) => s.attempt);
  if (conn === 'online') return null;
  const text = conn === 'connecting' ? 'Connecting to core…'
    : conn === 'rejected' ? 'This window is not authorised for the running core. Close it and start the app again.'
    : `Core offline — reconnecting (attempt ${attempt})`;
  return <div className={`banner banner--${conn}`} role="alert"><WifiOff size={14} aria-hidden="true" />{text}</div>;
}

/** The globe that floats on top of other windows. The window library moves the window with the mouse. */
function Float() {
  const down = useRef({ x: 0, y: 0, began: false, stopping: 0 });
  return (
    <div className="float" onContextMenu={(e) => e.preventDefault()}
      onMouseDown={(e) => { if (e.detail < 2) down.current = { x: e.screenX, y: e.screenY, began: false, stopping: 0 }; }}>
      <Core said small onPress={(e) => {
        const at = down.current, s = useHud.getState();
        if (Math.hypot(e.screenX - at.x, e.screenY - at.y) > 4) return; // it was moved, not clicked
        if (e.detail === 2) { // the first of the two clicks must not leave the microphone open
          window.clearTimeout(at.stopping);
          if (at.began) send({ type: 'run.cancel' });
          send({ type: 'window.open' });
        } else if (s.approvals.length) send({ type: 'window.open' }); // a question has to be read
        else if (s.busy && !s.voice.active) at.stopping = window.setTimeout(() => send({ type: 'run.cancel' }), 500); // unless a second click follows
        else { at.began = !s.voice.active; send({ type: 'voice.listen' }); }
      }} />
    </div>
  );
}

export function App() {
  const theme = useHud((s) => s.settings?.theme);
  useLayoutEffect(() => { // before the globe reads its colours
    const el = document.documentElement;
    if (theme && theme !== 'ion') el.setAttribute('data-theme', theme);
    else el.removeAttribute('data-theme');
  }, [theme]);
  return FLOATING ? <Float /> : <Window />;
}

function Window() {
  const view = useHud((s) => s.view);
  const setView = useHud((s) => s.setView);
  const agent = useHud((s) => s.agent);
  const onboarded = useHud((s) => s.settings?.onboarding_complete);
  const settingsLoaded = useHud((s) => s.settings !== null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!e.ctrlKey || e.altKey) return;
      const nav = NAV.find((n) => n.key === e.key);
      if (nav) { e.preventDefault(); setView(nav.id); }
      else if (e.key === '.') { e.preventDefault(); send({ type: 'run.cancel' }); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [setView]);
  useEffect(() => { if (view !== 'console') document.getElementById('view-root')?.focus({ preventScroll: true }); }, [view]);
  if (settingsLoaded && !onboarded) return <Onboarding />;

  return (
    <div className={`app app--${agent}${view === 'console' ? '' : ' app--calm'}`}>
      <Backdrop />
      <a className="skip" href="#view-root">Skip to content</a>
      <TitleBar />
      <ConnectionBanner />
      <div className="body">
        <Rail />
        <div id="view-root" className={`view-root${view === 'console' ? ' view-root--full' : ''}`} tabIndex={-1}>
          {view === 'console' ? <Console /> : view === 'desk' ? <DeskView /> : view === 'weather' ? <WeatherView /> : view === 'audit' ? <AuditView /> : view === 'repair' ? <RepairView /> : view === 'runs' ? <RunsView /> : <SettingsView />}
        </div>
      </div>
    </div>
  );
}
