import { create } from 'zustand';
import type {
  AvatarState, ClientMessage, Connections, DeskSnapshot, WeatherReport,
  AgentState, ApprovalRequest, AuditItem, CalibrationItem, Fault, Integrations, LocalModels, Panel, ProviderStatus, Recovery, RunPage, ServerMessage, Settings, Telemetry, Tier, ToolStatus, UpdateState, VoiceTraining,
} from './protocol';

export type View = 'console' | 'desk' | 'weather' | 'audit' | 'repair' | 'settings' | 'runs';
export type Conn = 'connecting' | 'online' | 'offline' | 'rejected';

export type TranscriptItem =
  | { kind: 'user'; id: string; text: string }
  | { kind: 'assistant'; id: string; text: string; streaming: boolean; provider: string | null; model: string | null }
  | { kind: 'notice'; id: string; level: 'info' | 'warn' | 'error'; text: string };

export interface ToolRow {
  callId: string;
  tool: string;
  tier: Tier;
  summary: string;
  args: Record<string, unknown>;
  status: 'running' | 'waiting' | ToolStatus;
  durationMs: number | null;
  error: string | null;
  result: Record<string, unknown> | null; // sent only for steps whose card shows it
  panel: Panel | null; // the card that belongs to this step
}

const HISTORY = 60;

export interface HudState {
  conn: Conn;
  attempt: number;
  version: string;
  hasWindow: boolean;
  canBackground: boolean;
  hotkeys: { summon: string; kill: string };
  view: View;
  agent: AgentState;
  agentDetail: string;
  busy: boolean;
  settings: Settings | null;
  providers: ProviderStatus[];
  transcript: TranscriptItem[];
  old: number; // so many items were there before this window opened; they stand in the history only
  activity: ToolRow[]; // the steps of the current request: everything since the last user message
  approvals: ApprovalRequest[];
  runs: RunPage | null;
  telemetry: Telemetry | null;
  series: { down: number[]; up: number[] }; // network rates over the last minute
  audit: { items: AuditItem[]; hasMore: boolean; loading: boolean; loaded: boolean };
  focusTick: number;
  pulse: number; // increments on each finished tool call; drives the Core's shockwave
  integrations: Integrations | null;
  calibration: { state: 'idle' | 'listening' | 'done' | 'unavailable'; items: CalibrationItem[] };
  selfheal: { faults: Fault[]; repairs: Recovery[] };
  training: VoiceTraining | null;
  update: UpdateState | null;
  models: LocalModels | null; // the ones on this computer
  speaking: number | null; // how loud Jarvis's own voice is right now; null = silent
  // A spoken request in progress: Jarvis heard its name and is listening until the user finishes.
  voice: { active: boolean; text: string; level: number; startedAt: number; windowS: number };
  voiceCommand: { id: number; text: string } | null; // spoken after the wake word; the command bar sends it
  weather: { report: WeatherReport | null; error: string; loading: boolean };
  desk: DeskSnapshot | null;
  deskShow: { card: string; tab: string; tick: number } | null; // a card Jarvis was asked to bring forward
  connections: Connections | null;
  avatar: AvatarState | null; // how tools have asked the Core to look; null = the default look
  setWeatherLoading: () => void;
  setView: (v: View) => void;
  setConn: (c: Conn, attempt?: number) => void;
  setAuditLoading: () => void;
  apply: (m: ServerMessage) => void;
}

let seq = 0;
const nid = () => `i${++seq}`;
const push = (arr: number[], v: number) => [...arr.slice(-(HISTORY - 1)), v];

/** The assistant's name as it is spoken: "J.A.R.V.I.S" is said "JARVIS". */
export const spokenName = (s: HudState): string => s.settings?.assistant_name?.replace(/\./g, '').replace(/^JARVIS$/, 'Jarvis') || 'Jarvis';

/** What the window shows below the globe: the last request and what came of it. */
export function exchangeOf(transcript: TranscriptItem[], old: number): TranscriptItem[] {
  const now = transcript.slice(old);
  const said = now.slice(Math.max(0, now.findLastIndex((i) => i.kind === 'user')));
  const answer = said.findLast((i) => i.kind === 'assistant'); // “Let me check” goes once the answer is there
  return said.filter((i) => i.kind !== 'assistant' || i === answer);
}

/** The cards that belong to the current request, each once, in the order they were first used. A failed step has none. */
export const panelsOf = (steps: ToolRow[]): Panel[] =>
  [...new Set(steps.filter((r) => r.status === 'running' || r.status === 'ok').map((r) => r.panel).filter((p): p is Panel => p !== null))];

/** What to ask the core for once a step has finished, so its card shows the result. Weather arrives by itself. */
export function refreshAfter(m: ServerMessage, steps: ToolRow[]): ClientMessage | null {
  if (m.type !== 'tool.end' || m.status !== 'ok') return null;
  const step = steps.find((r) => r.callId === m.call_id);
  switch (step?.panel) {
    case 'todos': case 'agenda': case 'inbox': case 'news':
      return { type: 'desk.get' };
    default:
      return null;
  }
}

/** Pure reducer for every server message. Exported for tests. */
export function reduce(s: HudState, m: ServerMessage): Partial<HudState> {
  switch (m.type) {
    case 'runs.page':
      return { runs: {
        tasks: m.tasks, saved: m.saved, schedules: m.schedules, detail: m.detail ?? s.runs?.detail ?? null,
        result: m.poll ? s.runs?.result ?? null : m.result,
        error: m.error ?? (m.poll ? s.runs?.error ?? null : null),
      } };
    case 'ready': {
      // A connection that was lost for a moment, or a new window: the last request stays in view while it is still about something.
      const mine = exchangeOf(s.transcript, s.old), kept = mine.filter((i) => i.kind === 'notice' || (m.busy && i.kind === 'assistant' && i.streaming));
      const current = m.busy || mine.some((i) => i.kind === 'user');
      return {
        version: m.version, hasWindow: m.has_window, canBackground: !!m.can_background, hotkeys: m.hotkeys, agent: m.state, busy: m.busy,
        settings: m.settings, providers: m.providers, approvals: m.approvals, integrations: m.integrations, avatar: m.avatar ?? null,
        activity: [], speaking: null,
        old: current ? Math.max(0, m.history.findLastIndex((h) => h.role === 'user')) : m.history.length,
        transcript: [...m.history.map((h) =>
          h.role === 'user'
            ? { kind: 'user' as const, id: nid(), text: h.text }
            : { kind: 'assistant' as const, id: nid(), text: h.text, streaming: false, provider: h.provider, model: h.model }), ...kept],
      };
    }
    case 'state':
      return { agent: m.state, agentDetail: m.detail, busy: m.state !== 'idle' && m.state !== 'error' };
    case 'telemetry': {
      const { type: _t, ...t } = m;
      return {
        telemetry: t,
        series: { down: push(s.series.down, t.net_down_kbps), up: push(s.series.up, t.net_up_kbps) },
      };
    }
    case 'providers':
      return { providers: m.providers };
    case 'history':
      return {
        activity: [], approvals: [], old: m.messages.length,
        transcript: m.messages.map((h) =>
          h.role === 'user'
            ? { kind: 'user' as const, id: nid(), text: h.text }
            : { kind: 'assistant' as const, id: nid(), text: h.text, streaming: false, provider: h.provider, model: h.model }),
      };
    case 'user.echo':
      return { transcript: [...s.transcript, { kind: 'user', id: nid(), text: m.text }], busy: true, ...(m.added ? {} : { activity: [] }) };
    case 'assistant.start':
      return {
        // An answer that is still open broke off: this one replaces it.
        transcript: [...s.transcript.filter((t) => t.kind !== 'assistant' || !t.streaming),
          { kind: 'assistant', id: nid(), text: '', streaming: true, provider: m.provider_label, model: m.model }],
      };
    case 'assistant.delta': {
      const t = s.transcript.slice();
      const last = t[t.length - 1];
      if (last && last.kind === 'assistant' && last.streaming) t[t.length - 1] = { ...last, text: last.text + m.text };
      else t.push({ kind: 'assistant', id: nid(), text: m.text, streaming: true, provider: null, model: null }); // its start was missed
      return { transcript: t };
    }
    case 'assistant.done': {
      const t = s.transcript.slice();
      const last = t[t.length - 1];
      if (last && last.kind === 'assistant' && last.streaming) {
        if (!last.text.trim()) t.pop(); // a turn that only called tools leaves no bubble
        else t[t.length - 1] = { ...last, streaming: false };
      }
      if (m.cancelled) t.push({ kind: 'notice', id: nid(), level: 'warn', text: 'Cancelled.' });
      return { transcript: t };
    }
    case 'tool.start':
      return {
        activity: [...s.activity.filter((r) => r.callId !== m.call_id), {
          callId: m.call_id, tool: m.tool, tier: m.tier, summary: m.summary, args: m.args, status: 'running' as const,
          durationMs: null, error: null, result: null, panel: m.panel ?? null,
        }].slice(-200),
      };
    case 'tool.end':
      return {
        pulse: s.pulse + 1,
        activity: s.activity.map((r) =>
          r.callId === m.call_id ? { ...r, status: m.status, durationMs: m.duration_ms, error: m.error, result: m.result ?? null } : r),
      };
    case 'approval.request': {
      const { type: _t, ...a } = m;
      return {
        approvals: [...s.approvals.filter((x) => x.approval_id !== a.approval_id), a],
        activity: s.activity.map((r) => (r.callId === a.call_id ? { ...r, status: 'waiting' as const } : r)),
      };
    }
    case 'approval.resolved': {
      const gone = s.approvals.find((a) => a.approval_id === m.approval_id);
      return {
        approvals: s.approvals.filter((a) => a.approval_id !== m.approval_id),
        activity: s.activity.map((r) =>
          gone && r.callId === gone.call_id && r.status === 'waiting' ? { ...r, status: 'running' as const } : r),
      };
    }
    case 'settings':
      return { settings: m.settings };
    case 'voice.session':
      if (m.state === 'listening') {
        const opening = !s.voice.active;
        return {
          view: m.follow || m.window_s === undefined ? s.view : 'console',
          voice: { ...s.voice, active: true, text: opening ? m.text : (m.text || s.voice.text),
            startedAt: opening ? Date.now() : s.voice.startedAt, windowS: m.window_s ?? s.voice.windowS },
        };
      }
      if (m.state === 'final') {
        return {
          view: 'console', // the command bar there sends it
          voice: { ...s.voice, active: false, text: '', level: 0 },
          voiceCommand: { id: (s.voiceCommand?.id ?? 0) + 1, text: m.text },
        };
      }
      return { voice: { ...s.voice, active: false, text: '', level: 0 } };
    case 'voice.level':
      return s.voice.active ? { voice: { ...s.voice, level: m.level } } : {};
    case 'voice.speaking':
      return { speaking: m.level };
    case 'voice.training': {
      const { type: _t, ...t } = m;
      return { training: t.state === 'cancelled' ? null : t };
    }
    case 'weather':
      return { weather: { report: m.report ?? s.weather.report, error: m.error, loading: false } };
    case 'desk': {
      const { type: _type, ...snapshot } = m;
      return { desk: snapshot, weather: snapshot.weather.report && !s.weather.report ? { report: snapshot.weather.report, error: '', loading: false } : s.weather };
    }
    case 'desk.show':
      return { deskShow: { card: m.card, tab: m.tab, tick: (s.deskShow?.tick ?? 0) + 1 }, view: m.card === 'weather' ? 'weather' : 'desk' };
    case 'connections': {
      const { type: _type, ...rest } = m;
      return { connections: rest };
    }
    case 'avatar': {
      const { type: _type, ...state } = m;
      return { avatar: state };
    }
    case 'update': {
      const { type: _type, ...update } = m;
      return { update };
    }
    case 'models': { // the whole list, or only the progress of a download
      const { type: _type, ...news } = m;
      return news.models ? { models: news as LocalModels } : s.models ? { models: { ...s.models, ...news } } : {};
    }
    case 'selfheal':
      return { selfheal: { faults: m.faults, repairs: m.repairs } };
    case 'wake.calibration':
      return { calibration: { state: m.state, items: m.items } };
    case 'integrations': {
      const { type: _t, ...rest } = m;
      return { integrations: rest };
    }
    case 'audit.page':
      return {
        audit: { items: m.append ? [...s.audit.items, ...m.items] : m.items, hasMore: m.has_more, loading: false, loaded: true },
      };
    case 'ui.focus': {
      const spoken = (m.text ?? '').trim();
      return {
        view: 'console', focusTick: s.focusTick + 1,
        pulse: m.reason === 'wake' ? s.pulse + 1 : s.pulse, // the Core answers the wake word with a shockwave
        voiceCommand: spoken ? { id: (s.voiceCommand?.id ?? 0) + 1, text: spoken } : s.voiceCommand,
      };
    }
    case 'notice':
      return { transcript: [...s.transcript, { kind: 'notice', id: nid(), level: m.level, text: m.message }] };
    case 'error': {
      const t = s.transcript.map((i) => (i.kind === 'assistant' && i.streaming ? { ...i, streaming: false } : i))
        .filter((i) => !(i.kind === 'assistant' && !i.text.trim()));
      return { transcript: [...t, { kind: 'notice', id: nid(), level: 'error', text: m.message }] };
    }
    default:
      return {};
  }
}

export const initialState = {
  conn: 'connecting' as Conn, attempt: 0, version: '', hasWindow: false, canBackground: false,
  hotkeys: { summon: 'Ctrl+Alt+J', kill: 'Ctrl+Alt+Backspace' },
  view: 'console' as View, agent: 'idle' as AgentState, agentDetail: '', busy: false, settings: null, providers: [],
  transcript: [], old: 0, activity: [], approvals: [], telemetry: null, runs: null,
  series: { down: [], up: [] },
  audit: { items: [], hasMore: false, loading: false, loaded: false }, focusTick: 0, pulse: 0,
  integrations: null,
  voiceCommand: null,
  weather: { report: null as WeatherReport | null, error: '', loading: false },
  desk: null as DeskSnapshot | null,
  deskShow: null as { card: string; tab: string; tick: number } | null,
  connections: null as Connections | null,
  avatar: null as AvatarState | null,
  calibration: { state: 'idle' as const, items: [] as CalibrationItem[] },
  selfheal: { faults: [] as Fault[], repairs: [] as Recovery[] },
  training: null,
  update: null as UpdateState | null,
  models: null as LocalModels | null,
  speaking: null as number | null,
  voice: { active: false, text: '', level: 0, startedAt: 0, windowS: 10 },
};

/** Listening again after an answer, and nothing has been said yet. */
export const waitsForMore = (s: HudState) => s.voice.active && s.voice.windowS === 0 && !s.voice.text;

export const useHud = create<HudState>((set) => ({
  ...initialState,
  setView: (view) => set({ view }),
  setConn: (conn, attempt = 0) => set({ conn, attempt }),
  setAuditLoading: () => set((s) => ({ audit: { ...s.audit, loading: true } })),
  setWeatherLoading: () => set((s) => ({ weather: { ...s.weather, loading: true } })),
  apply: (m) => set((s) => reduce(s, m)),
}));
