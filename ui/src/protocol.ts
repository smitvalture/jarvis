// WebSocket wire protocol (v1). Mirror of src/jarvis/protocol.py — change both together.
// A pytest (test_protocol_parity_with_typescript) asserts the `type: '…'` literals here match the core.

export type AgentState = 'idle' | 'thinking' | 'acting' | 'awaiting_approval' | 'error';
export type PrivacyMode = 'local' | 'hybrid' | 'cloud';
export type Tier = 0 | 1 | 2 | 3;

export type ThemeId = 'ion' | 'holographic' | 'sovereign' | 'hairline' | 'unslop' | 'terminal' | 'astryx' | 'liquid' | 'cosmic' | 'neonblade' | 'gold';

export interface Settings {
  onboarding_complete: boolean;
  assistant_name: string;
  privacy_mode: PrivacyMode;
  routing: {
    mode: 'auto' | 'manual' | 'best'; order: string[]; manual_provider: string | null;
    focus?: 'balanced' | 'fastest' | 'smartest' | 'latest';
    pins?: Record<string, { provider: string; model: string }>; // use case (or "*") -> a model asked for by name
  };
  models: Record<string, string | null>;
  voice: { speak: boolean; auto_send: boolean; quiet_ms: number; wake_word: boolean; wake_sensitivity: number; wake_keys: string;
    wake_ack: boolean; wake_reply: string; wake_aliases: string[];
    stt_model: string; corrections: Record<string, string>; trained_at: string | null; tts_voice: string; wake_listen: boolean;
    listen_window_s: number; listen_pause_s: number; converse?: boolean;
    stt_engine: string; stt_cloud_model: string; tts_engine: string; tts_cloud_model: string; tts_cloud_voice: string };
  background?: { keep_running: boolean; start_at_login: boolean; wake_when_closed?: boolean; floating_globe?: boolean; auto_update?: boolean; self_repair?: boolean };
  max_steps: number;
  autonomy: 'guarded' | 'trusted';
  theme: ThemeId;
  email: { address: string; imap_host: string; imap_port: number; smtp_host: string; smtp_port: number };
  mcp_servers: Record<string, McpServerConfig | null>;
  // local: the user's own machine on their own network (allowed in Local-only mode)
  custom_providers: Record<string, { label: string; base_url: string; needs_key?: boolean; local?: boolean } | null>;
}

export type McpServerConfig =
  | { command: string; args?: string[]; env?: Record<string, string> }
  | { url: string; headers?: Record<string, string> };

export interface TrainingResult {
  sentences: number; skipped: number; model: string; models: { name: string; accuracy: number }[];
  aliases: string[]; corrections: Record<string, string>; before: number; after: number;
  name_sentences?: number; name_recognised?: number; name_total?: number;
}

export interface VoiceTraining {
  state: 'reading' | 'evaluating' | 'done' | 'cancelled' | 'unavailable' | 'failed';
  index: number; total: number; sentence: string; heard?: string; note?: string; accepted?: boolean; result?: TrainingResult;
}

export interface UpdateState {
  state: 'idle' | 'checking' | 'current' | 'available' | 'downloading' | 'waiting' | 'ready' | 'signin' | 'failed';
  version?: string; notes?: string; size?: number; percent?: number; error?: string; path?: string;
}

export interface CalibrationItem { text: string; recognised: boolean; alias: string }

export interface ToolInfo { name: string; description: string; tier: Tier; module: string }

export interface Integrations {
  email: { configured: boolean; has_password: boolean };
  mcp: { name: string; state: 'connecting' | 'signin' | 'ready' | 'error'; error: string; tools: number; target: string }[];
  tool_count: number;
  /** The floating globe can be seen now (Windows). */
  floating?: boolean;
  tools?: ToolInfo[];
  wake: { state: 'off' | 'starting' | 'listening' | 'error'; error: string; device: string; wakes: number; silent: boolean;
    speech: 'off' | 'loading' | 'ready' | 'unavailable'; utterances: number; near_misses: string[]; voiceprint?: number };
  voices: { name: string; gender: string; language: string }[];
  default_voice: string;
  vault: string[];
  speech?: { stt: SpeechEngine[]; tts: SpeechEngine[] };
}

export interface ProviderStatus {
  id: string;
  label: string;
  local: boolean;
  needs_key: boolean;
  has_key: boolean;
  key_help: string;
  state: 'ok' | 'no_key' | 'unreachable' | 'error' | 'no_model' | 'blocked' | 'testing' | 'unknown';
  detail: string;
  latency_ms: number | null;
  models: string[];
  model: string | null; // used for demanding requests
  fast_model: string | null; // used for short, simple requests
  auto: boolean; // chosen by Jarvis from live tests
  alternates: string[]; // fallback models, best first
  bench: ModelBench[];
  bench_at: number | null;
  picks?: Record<string, string>; // use case -> the model chosen for it
  pick_scores?: Record<string, number>;
  new_models?: string[]; // appeared since the previous check
}

export interface ModelBench {
  model: string;
  ok: boolean;
  tool_ok: boolean;
  latency_ms: number;
  error: string;
}

export interface HistoryItem {
  role: 'user' | 'assistant';
  text: string;
  provider: string | null;
  model: string | null;
  ts: string | null;
}

export interface Telemetry {
  cpu_percent: number;
  ram_percent: number;
  ram_used_gb: number;
  ram_total_gb: number;
  gpu: { name: string; percent: number; vram_used_gb: number; vram_total_gb: number; temp_c: number | null } | null;
  disks: { mount: string; free_gb: number; total_gb: number; percent: number }[];
  net_down_kbps: number;
  net_up_kbps: number;
  battery: { percent: number; plugged: boolean } | null;
  top: { name: string; mem_mb: number; cpu_percent: number; count: number }[];
  wake?: { level: number; score: number } | null; // microphone level and recent best match while listening
}

export interface ApprovalRequest {
  approval_id: string;
  run_id: string;
  call_id: string;
  tool: string;
  summary: string;
  args: Record<string, unknown>;
  tier: Tier;
  reason: string;
  can_remember: boolean;
  by_word: boolean; // one typed or spoken "yes" is enough, else it takes "yes, go ahead"; "no" always is
  timeout_s: number;
}

export interface AuditItem {
  id: number;
  ts: string;
  run_id: string;
  tool: string;
  args: Record<string, unknown>;
  tier: Tier;
  decision: string;
  decided_by: string;
  status: string;
  duration_ms: number;
  error: string | null;
}

export type ToolStatus = 'ok' | 'error' | 'denied' | 'refused' | 'cancelled';

// ---- core → HUD -------------------------------------------------------------------------------
export interface RunSummary {
  id: string; name: string; goal: string; status: string; progress: number; error: string | null;
}

export interface RunDetail extends RunSummary {
  steps: { id: number; description: string; status: string }[];
  result: unknown;
}
export interface SavedWorkflow {
  id: string; name: string; version: number;
  inputs: { left: string; right: string; keys: string[]; left_sheet: string | null; right_sheet: string | null; metric?: string | null; export_workbook?: boolean };
}
export interface RunPage {
  tasks: RunSummary[]; saved: SavedWorkflow[];
  schedules: { id: string; name: string; schedule: string; status: string; next_run_at: string | null }[];
  detail: RunDetail | null;
  result: Record<string, unknown> | null; error: string | null;
}

// ---- Weather, Desk and avatar ------------------------------------------------------------------
export interface WeatherHour {
  time: string; temperature: number | null; feels_like: number | null; precip_chance: number | null;
  uv_index: number | null; humidity?: number | null; us_aqi?: number | null; pm2_5?: number | null;
  condition?: string; wind_speed?: number | null;
}
export interface WeatherDay {
  date: string; condition: string; code: number | null; high: number | null; low: number | null;
  precip_chance: number | null; precip_sum: number | null; sunrise: string | null; sunset: string | null;
  daylight_hours: number | null; uv_max: number | null; wind_max: number | null; gust_max: number | null; wind_compass: string;
}
export interface WeatherAir {
  us_aqi: number | null; category: string; advice: string; european_aqi: number | null; european_category: string;
  dominant: string; peak_24h: number | null; low_24h: number | null;
  pollutants: { key: string; label: string; value: number | null; unit: string; us_aqi: number | null; in_aqi?: number | null }[];
  scales?: { id: 'in' | 'us' | 'eu'; label: string; value: number | null; category: string; estimated: boolean }[];
  primary_scale?: 'in' | 'us' | 'eu';
  primary?: { id: string; label: string; value: number | null; category: string; advice: string; dominant: string; estimated?: boolean };
  source?: { provider: string; kind: 'station' | 'model'; station: string | null; distance_km: number | null; observed_at: string | null };
}
export interface WeatherReport {
  place: { name: string; lat: number; lon: number; source: string; country_code?: string };
  units: { temperature: string; wind: string; precipitation: string; pressure: string; visibility: string };
  current: {
    time: string; is_day: boolean; condition: string; temperature: number | null; feels_like: number | null;
    humidity: number | null; dew_point: number | null; pressure: number | null; cloud_cover: number | null;
    visibility_km: number | null; precipitation: number | null; wind_speed: number | null; wind_direction: number | null;
    wind_compass: string; wind_gusts: number | null; uv_index: number | null; uv_category: string;
  };
  hourly: WeatherHour[]; today: WeatherHour[]; daily: WeatherDay[]; air: WeatherAir | null;
  advisories: { level: 'info' | 'caution' | 'warning'; title: string; text: string }[];
  alerts?: { title: string; severity: string; starts: string | null; ends: string | null; source: string; description: string }[];
  providers?: { forecast: string; air: string | null; alerts: string | null };
  summary: string; fetched_at: string; source: string;
}
export type DeskWidgetKind = 'stat' | 'line_chart' | 'bar_chart' | 'pie_chart' | 'gauge' | 'list' | 'heatmap';
export interface DeskWidget {
  id: string; title: string; type: DeskWidgetKind;
  tab: 'home' | 'life' | 'comms' | 'work' | 'you'; config?: Record<string, unknown>;
  data: { value: number | string | null; series: { label?: unknown; value?: unknown }[]; label: string; trend: string; timestamp: string } | null;
}
export interface HealthReading { value: number; unit: string; source: string; estimated: boolean }
export interface HealthSource { region_note?: string; id: string; label: string; kind: 'live' | 'push' | 'import' | 'manual'; connected: boolean; verified: boolean; needs: string; last_sync: string | null; error: string }
export interface HealthSummary {
  connected: string[]; last_sync: string | null;
  today: Record<string, HealthReading>; last_night: Record<string, HealthReading>;
  week: Record<string, unknown>[]; sources: HealthSource[];
}
export interface TrafficItem {
  id: string; kind: string; road: string; description: string; delay_min: number | null; severity: 'info' | 'caution' | 'warning';
  lat: number; lon: number; geometry: [number, number][];
}
export interface TrafficReport {
  configured: boolean; place: string; center: [number, number]; bbox: [number, number, number, number];
  congestion_pct: number | null; incidents: number; closures: number; jams: number;
  slowest: { road: string; speed_kmh: number; free_flow_kmh: number } | null;
  roads: { name: string; speed_kmh: number; free_flow_kmh: number; delay_pct: number }[];
  items: TrafficItem[]; summary: string; fetched_at: string; error: string;
  providers_used?: Record<string, string>;
}
export interface ProviderRow { id: string; label: string; kind: string; configured: boolean; verified: boolean; regions: string[]; keys: string[]; help: string; note: string; error: string }
export interface Connections {
  providers: { weather: ProviderRow[]; news: ProviderRow[]; calls: ProviderRow[] };
  country: string;
  health: HealthSource[];
  maps: { id: string; label: string; configured: boolean; verified: boolean; capabilities: string[]; key_name: string | null; key_names?: string[]; key_help: string; error: string; note?: string; recommended?: boolean; regions?: string[] }[];
  channels: { id: string; label: string; configured: boolean; verified: boolean; needs: string; last_sync: string | null; error: string; kind?: string }[];
  calendar: { feeds: number; errors: string[]; last_sync: string | null; needs: string };
  phone: { enabled: boolean; running: boolean; url: string | null; error?: string; devices: { id: string; name: string; kind?: string; paired_at: string; last_seen: string | null }[]; pairing: { active: boolean; expires_in: number; code?: string } };
  health_push_help: string;
  push_token?: { token: string; url: string; name: string }; // shown once, right after it is created
}
export interface DeskSnapshot {
  now: string; greeting: string; briefing: string;
  weather: { report: WeatherReport | null; error: string };
  todos: { count: number; overdue: number; due_today: number; done: { id: string; title: string; done_at: string }[];
    items: { id: string; title: string; due: string; priority: 'high' | 'normal' | 'low'; state: 'overdue' | 'today' | 'upcoming' | 'none'; noticed_in?: string; noticed_detail?: string }[] };
  waiting: { kind: 'todo' | 'message'; id: string; title: string; label: string; urgent: boolean }[];
  traffic: TrafficReport | null;
  calendar: { feeds: number; errors: string[] };
  agenda: { kind: string; title: string; time: string }[];
  inbox: {
    counts: { unread_by_channel: Record<string, number>; total_unread: number; urgent_unread: number; total_messages: number };
    latest: { id: string; channel: string; sender: string; subject: string; preview: string; priority: string; read: boolean; time: string }[];
    sources: string[];
  };
  news: { feeds: number; by_severity: Record<string, number>; by_kind: Record<string, number>; by_hour: { hour: string; count: number }[];
    freshness: { label: string; count: number }[]; recurring: { topic: string; count: number }[];
    items: { id: string; title: string; source: string; severity: 'info' | 'caution' | 'warning'; kind: string; time: string; url: string }[];
    feed_list?: { id: string; name: string; items: number; error?: string }[] };
  memos: { recording: boolean; seconds: number; items: { id: string; title: string; duration: number; word_count: number; created: string }[] };
  health: HealthSummary;
  widgets: DeskWidget[];
}
export interface AvatarState {
  mood: string; pose: string; form: 'sphere' | 'human' | 'transitioning';
  colorway: { primary: string; secondary: string; accent: string }; custom_colors?: boolean;
  particles: number; animation_speed: number; mood_intensity?: number; transition_ms?: number;
}

/** The card that belongs to a step. The core decides (PANELS in orchestrator.py). */
export type Panel = 'load' | 'processes' | 'network' | 'weather' | 'todos' | 'agenda' | 'inbox' | 'news';

export type ServerMessage =
  | { type: 'weather'; report: WeatherReport | null; error: string }
  | ({ type: 'desk' } & DeskSnapshot)
  | ({ type: 'avatar' } & AvatarState)
  | { type: 'desk.show'; card: string; tab: string }
  | { type: 'screen.marks'; marks: { x: number; y: number; w: number; h: number; note: string }[] } // drawn by the Mac app; on Windows by the core
  | ({ type: 'connections' } & Connections)
  | ({ type: 'runs.page'; poll: boolean } & RunPage)
  | {
      type: 'ready';
      v: number;
      version: string;
      state: AgentState;
      settings: Settings;
      providers: ProviderStatus[];
      history: HistoryItem[];
      approvals: ApprovalRequest[];
      hotkeys: { summon: string; kill: string };
      busy: boolean;
      has_window: boolean;
      can_background?: boolean;
      integrations: Integrations;
      avatar?: AvatarState;
    }
  | { type: 'state'; state: AgentState; detail: string }
  | ({ type: 'telemetry' } & Telemetry)
  | { type: 'providers'; providers: ProviderStatus[] }
  | { type: 'history'; messages: HistoryItem[] }
  | { type: 'user.echo'; text: string; run_id: string; added?: boolean } // added: a word in between, the request goes on
  | { type: 'assistant.start'; run_id: string; provider: string; provider_label: string; model: string }
  | { type: 'assistant.delta'; run_id: string; text: string }
  | { type: 'assistant.done'; run_id: string; cancelled: boolean; has_tools?: boolean; input_tokens?: number; output_tokens?: number }
  | { type: 'tool.start'; run_id: string; call_id: string; tool: string; tier: Tier; summary: string; args: Record<string, unknown>; panel?: Panel | null }
  | { type: 'tool.end'; call_id: string; status: ToolStatus; duration_ms: number; error: string | null; result?: Record<string, unknown> | null }
  | ({ type: 'approval.request' } & ApprovalRequest)
  | { type: 'approval.resolved'; approval_id: string; decision: 'allow' | 'deny' | 'timeout' }
  | { type: 'settings'; settings: Settings }
  | { type: 'audit.page'; items: AuditItem[]; has_more: boolean; append: boolean }
  | { type: 'ui.focus'; reason?: 'hotkey' | 'wake'; text?: string } // text: command spoken after the wake word
  | ({ type: 'integrations' } & Integrations)
  | { type: 'selfheal'; faults: Fault[]; repairs: Recovery[] }
  | ({ type: 'models' } & Partial<LocalModels>) // only the progress while a model is downloaded
  | ({ type: 'update' } & UpdateState)
  | { type: 'wake.calibration'; state: 'listening' | 'done' | 'unavailable'; items: CalibrationItem[] }
  | ({ type: 'voice.training' } & VoiceTraining)
  /** `follow`: the conversation goes on after an answer. window_s 0: no end in sight. */
  | { type: 'voice.session'; state: 'listening' | 'final' | 'ended'; text: string; window_s?: number; follow?: boolean }
  | { type: 'voice.level'; level: number }
  | { type: 'voice.speaking'; level: number | null }
  | { type: 'notice'; level: 'info' | 'warn'; message: string }
  | { type: 'error'; message: string; code: string; run_id?: string }
  | { type: 'memory.update'; id: string; op: string; [k: string]: unknown }
  | { type: 'schedule.fire'; name: string; [k: string]: unknown }
  | { type: 'agent.update'; agent_id: string; status: string; [k: string]: unknown }
  | { type: 'clipboard.new'; id: number; text: string; app: string }
  | { type: 'screen.capture'; text: string; app: string }
  | { type: 'telegram.message'; chat_id: string; text: string }
  | { type: 'ha.state'; entity_id: string; state: string; [k: string]: unknown }
  | { type: 'bg_task.update'; task_id: string; status: string; progress: number; name: string }
  | { type: 'bg_task.step'; [k: string]: unknown }
  | { type: 'research.progress'; [k: string]: unknown }
  | { type: 'research.done'; [k: string]: unknown }
  | { type: 'routine.fire'; [k: string]: unknown }
  | { type: 'routine.result'; [k: string]: unknown }
  | { type: 'undo.pushed'; [k: string]: unknown }
  | { type: 'verify.result'; [k: string]: unknown }
  | { type: 'ladder.stats'; [k: string]: unknown };

// ---- HUD → core -------------------------------------------------------------------------------
export type ClientMessage =
  | { type: 'runs.action'; action: 'list' | 'detail' | 'cancel' | 'reconcile' | 'save' | 'run' | 'schedule' | 'test'
      | 'health' | 'pause_schedule' | 'resume_schedule' | 'handover' | 'revise';
      id?: string; name?: string; schedule?: string; inputs?: Record<string, unknown>; poll?: boolean }
  | { type: 'hello'; token: string; v: number }
  | { type: 'weather.get'; location?: string; units?: 'metric' | 'imperial'; fresh?: boolean }
  | { type: 'desk.get'; fresh?: boolean }
  | { type: 'connections.get' }
  | { type: 'phone.action'; action: 'enable' | 'disable' | 'pair' | 'cancel_pairing' | 'revoke' | 'revoke_all' | 'push_token'; id?: string }
  | { type: 'health.action'; action: 'sync' | 'import'; path?: string }
  | { type: 'models.action'; action: 'list' | 'pull' | 'cancel' | 'delete' | 'reset'; name?: string }
  | { type: 'update.action'; action: 'check' | 'install' | 'page' }
  | { type: 'desk.action'; action: 'todo_done' | 'todo_add' | 'inbox_read' | 'inbox_archive' | 'inbox_sync'
      | 'feeds_refresh' | 'feeds_add_local' | 'memo_start' | 'memo_stop' | 'memo_delete'; id?: string; text?: string }
  | { type: 'user.message'; text: string }
  | { type: 'run.cancel' }
  | { type: 'voice.listen' }
  | { type: 'window.open' }
  | { type: 'approval.respond'; approval_id: string; decision: 'allow' | 'deny'; remember: boolean }
  | { type: 'conversation.new' }
  | { type: 'settings.set'; patch: Partial<Settings> | Record<string, unknown> }
  | { type: 'secret.set'; provider: string; value: string }
  | { type: 'providers.refresh'; retest?: boolean }
  | { type: 'audit.query'; before_id?: number | null; tool?: string | null; min_tier?: number | null; limit?: number }
  | { type: 'window.control'; action: 'minimize' | 'toggle_maximize' | 'close' }
  | { type: 'wake.calibrate' }
  | { type: 'voice.train'; action: 'start' | 'skip' | 'cancel' }
  | { type: 'voice.preview'; voice: string }
  | { type: 'selfheal.action'; action: 'list' | 'propose' | 'apply' | 'rollback' | 'dismiss'; fault_id?: string }
  | { type: 'client.error'; message: string; stack?: string };

/** A model that runs on this computer. Sizes and memory in GB (10^9). */
export interface LocalModel { name: string; title: string; maker: string; size: number; about: string; fit: 'good' | 'tight' | 'no'; best: boolean; installed: boolean }
export interface ModelPull { name: string; title: string; percent: number; size: number }
export interface LocalModels {
  ollama: 'ok' | 'stopped' | 'missing'; computer: { memory: number; graphics: number | null; shared: boolean; free: number | null };
  models: LocalModel[]; used: string | null; pull: ModelPull | null; error: string;
}
export interface SpeechEngine { id: string; label: string; note: string; model: string; voice: string; ready: boolean; selectable: boolean }
export interface Fault {
  id: string; source: 'core' | 'display'; kind: string; message: string; traceback: string; file: string; line: number;
  count: number; first: string; last: string; diagnosis: string; diff: string; check: string; note: string;
  status: 'open' | 'diagnosing' | 'checking' | 'proposed' | 'applied' | 'rolled_back' | 'dismissed';
}
export interface Recovery { at: string; what: string; detail: string; ok: boolean }

export const PROTOCOL_VERSION = 1;
