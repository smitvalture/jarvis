import { describe, expect, it } from 'vitest';
import { aiOf, aiPatch, detectProvider, isValidName, parsePairs, splitCommand } from './text';
import { classifyInput } from './dictation';
import type { Panel, ServerMessage, ToolStatus } from './protocol';
import { exchangeOf, initialState, panelsOf, reduce, refreshAfter, waitsForMore, type HudState } from './store';

const base = { ...initialState, setView() {}, setConn() {}, setAuditLoading() {}, apply() {} } as unknown as HudState;
const run = (msgs: ServerMessage[], s: HudState = base) => msgs.reduce((acc, m) => ({ ...acc, ...reduce(acc, m) }), s);

describe('dictation burst detector', () => {
  it('arms on a dictated burst', () => expect(classifyInput(0, 24, 'insertText')).toBe('arm'));
  it('disarms while typing or deleting', () => {
    expect(classifyInput(24, 25, 'insertText')).toBe('disarm');
    expect(classifyInput(24, 20, 'deleteContentBackward')).toBe('disarm');
  });
  it('never auto-sends a manual paste', () => expect(classifyInput(0, 500, 'insertFromPaste')).toBe('disarm'));
  it('disarms when the field is emptied', () => expect(classifyInput(30, 0, undefined)).toBe('disarm'));
});

describe('MCP command parsing', () => {
  it('splits words and keeps quoted paths together', () => {
    expect(splitCommand('npx -y @scope/server "C:\\My Files\\data" --flag')).toEqual(['npx', '-y', '@scope/server', 'C:\\My Files\\data', '--flag']);
  });
});

describe('who answers', () => {
  it('puts the Claude plan first with the local model behind it, and takes it out again', () => {
    const on = aiPatch('claude', ['ollama', 'openai']) as { privacy_mode: string; routing: { mode: string; order: string[] } };
    expect(on).toEqual({ privacy_mode: 'hybrid', routing: { mode: 'auto', pins: {}, order: ['claude', 'ollama', 'openai'] } });
    expect(aiOf(on)).toBe('claude');
    const off = aiPatch('local', on.routing.order) as typeof on;
    expect(off.routing.order).toEqual(['ollama', 'openai']);
    expect(aiOf(off)).toBe('local');
    expect(aiOf({ ...off, privacy_mode: 'hybrid' })).toBe('other');
  });
});

describe('key handling helpers', () => {
  it('recognises provider keys by prefix, most specific first', () => {
    expect(detectProvider('sk-ant-api03-abcdefghijklmnop')).toBe('anthropic');
    expect(detectProvider('sk-or-v1-abcdefghijklmnop')).toBe('openrouter');
    expect(detectProvider('sk-proj-abcdefghijklmnopqrstuv')).toBe('openai');
    expect(detectProvider('nvapi-abcdefghijklmnop')).toBe('nvidia');
    expect(detectProvider('gsk_abcdefghijklmnop')).toBe('groq');
    expect(detectProvider('AIzaSyA1234567890abcdefghijklmnop')).toBe('gemini');
    expect(detectProvider('just-some-text')).toBeNull();
  });
  it('validates vault and provider names', () => {
    expect(isValidName('github_token')).toBe(true);
    for (const bad of ['Github', '1abc', 'has space', 'a-b', '']) expect(isValidName(bad)).toBe(false);
  });
  it('parses NAME=value lines and rejects malformed ones', () => {
    expect(parsePairs('Authorization=Bearer ${secret:x}\n\nX-Api-Key: abc=def')).toEqual({ Authorization: 'Bearer ${secret:x}', 'X-Api-Key': 'abc=def' });
    expect(parsePairs('')).toEqual({});
    expect(parsePairs('no separator here')).toBeNull();
    expect(parsePairs('bad name=1')).toBeNull();
  });
});

describe('models on this computer', () => {
  it('keeps the list while only the progress of a download arrives', () => {
    const list = { type: 'models', ollama: 'ok', computer: { memory: 16, graphics: 6, shared: false, free: 100 }, models: [], used: null, pull: null, error: '' } as ServerMessage;
    const pull = { name: 'qwen3.5:4b', title: 'Qwen 3.5 4B', percent: 12, size: 3.4 };
    expect(run([{ type: 'models', pull }]).models).toBeNull();
    expect(run([list, { type: 'models', pull }]).models).toMatchObject({ ollama: 'ok', used: null, pull });
    expect(run([list, { type: 'models', pull }, list]).models?.pull).toBeNull();
  });
});

describe('store reducer', () => {
  it('streams an assistant turn', () => {
    const s = run([
      { type: 'user.echo', text: 'hi', run_id: 'r' },
      { type: 'assistant.start', run_id: 'r', provider: 'x', provider_label: 'X', model: 'm' },
      { type: 'assistant.delta', run_id: 'r', text: 'Hel' },
      { type: 'assistant.delta', run_id: 'r', text: 'lo' },
      { type: 'assistant.done', run_id: 'r', cancelled: false, has_tools: false },
    ]);
    expect(s.transcript.map((t) => t.kind)).toEqual(['user', 'assistant']);
    expect(s.transcript[1]).toMatchObject({ text: 'Hello', streaming: false });
  });

  it('replaces an answer that broke off', () => {
    const start: ServerMessage = { type: 'assistant.start', run_id: 'r', provider: 'x', provider_label: 'X', model: 'm' };
    const s = run([start, { type: 'assistant.delta', run_id: 'r', text: '_call_placeholder' }, start, start, { type: 'assistant.delta', run_id: 'r', text: 'Done.' },
      { type: 'assistant.done', run_id: 'r', cancelled: false, has_tools: false }]);
    expect(s.transcript.map((t) => t.text)).toEqual(['Done.']);
  });

  it('keeps the current request in view when the connection comes back, and nothing older', () => {
    const past = [{ role: 'user', text: 'old', provider: null, model: null }, { role: 'assistant', text: 'older answer', provider: null, model: null }];
    const ready = (history: unknown[], busy: boolean) => ({ type: 'ready', history, busy, approvals: [] }) as unknown as ServerMessage;
    const seen = (s: HudState) => exchangeOf(s.transcript, s.old).map((i) => i.text);
    expect(seen(run([ready(past, false), ready(past, false)]))).toEqual([]);
    const asked = [...past, { role: 'user', text: 'new', provider: null, model: null }];
    const more: ServerMessage = { type: 'assistant.delta', run_id: 'r', text: ' rest' };
    expect(seen(run([ready(asked, true), more]))).toEqual(['new', ' rest']); // a window opened in the middle of an answer
    const half = run([ready(past, false), { type: 'user.echo', text: 'new', run_id: 'r' }, { type: 'assistant.start', run_id: 'r', provider: 'x', provider_label: 'X', model: 'm' },
      { type: 'assistant.delta', run_id: 'r', text: 'The' }]);
    expect(seen(run([ready(asked, true), more], half))).toEqual(['new', 'The rest']);
    expect(seen(run([{ type: 'error', message: 'down', code: 'provider' }, ready(asked, false)], half))).toEqual(['new', 'down']);
  });

  it('drops an empty tool-only turn', () => {
    const s = run([
      { type: 'assistant.start', run_id: 'r', provider: 'x', provider_label: 'X', model: 'm' },
      { type: 'assistant.done', run_id: 'r', cancelled: false, has_tools: true },
    ]);
    expect(s.transcript).toHaveLength(0);
  });

  it('tracks a tool call through approval to completion', () => {
    const approval = { approval_id: 'a', run_id: 'r', call_id: 'c', tool: 'shell_run', summary: 'Run', args: {}, tier: 2 as const, reason: 'x', can_remember: true, by_word: false, timeout_s: 120 };
    let s = run([
      { type: 'tool.start', run_id: 'r', call_id: 'c', tool: 'shell_run', tier: 2, summary: 'Run', args: {} },
      { type: 'approval.request', ...approval },
    ]);
    expect(s.activity[0].status).toBe('waiting');
    expect(s.approvals).toHaveLength(1);
    s = run([{ type: 'approval.resolved', approval_id: 'a', decision: 'allow' }, { type: 'tool.end', call_id: 'c', status: 'ok', duration_ms: 12, error: null }], s);
    expect(s.approvals).toHaveLength(0);
    expect(s.activity[0]).toMatchObject({ status: 'ok', durationMs: 12 });
    expect(s.pulse).toBe(1);
  });

  it('closes a streaming bubble and shows the error', () => {
    const s = run([
      { type: 'assistant.start', run_id: 'r', provider: 'x', provider_label: 'X', model: 'm' },
      { type: 'error', message: 'down', code: 'provider' },
    ]);
    expect(s.transcript).toEqual([expect.objectContaining({ kind: 'notice', level: 'error', text: 'down' })]);
  });

  it('opens a listening session on the wake word and turns the finished request into a command', () => {
    let s = run([{ type: 'voice.session', state: 'listening', text: '' }]);
    expect(s.voice.active).toBe(true);
    s = run([{ type: 'voice.level', level: 0.5 }, { type: 'voice.session', state: 'listening', text: 'open the' }], s);
    expect(s.voice).toMatchObject({ active: true, text: 'open the', level: 0.5 });
    s = run([{ type: 'voice.session', state: 'final', text: 'open the calculator' }], s);
    expect(s.voice.active).toBe(false);
    expect(s.voiceCommand).toMatchObject({ text: 'open the calculator' });
    // The conversation goes on: whatever page is open stays, until there is something to send.
    s = run([{ type: 'voice.session', state: 'listening', text: '', window_s: 0, follow: true }], { ...s, view: 'settings' });
    expect(s.view).toBe('settings'); expect(waitsForMore(s)).toBe(true);
    s = run([{ type: 'voice.session', state: 'listening', text: 'and' }], s);
    expect(waitsForMore(s)).toBe(false);
    expect(run([{ type: 'voice.session', state: 'final', text: 'and Safari' }], s).view).toBe('console');
  });

  it('closes the listening session quietly when nothing was asked, and ignores stray levels', () => {
    let s = run([{ type: 'voice.session', state: 'listening', text: '' }, { type: 'voice.session', state: 'ended', text: '' }]);
    expect(s.voice.active).toBe(false);
    expect(s.voiceCommand).toBeNull();
    s = run([{ type: 'voice.level', level: 0.9 }], s);
    expect(s.voice.level).toBe(0);
  });

  it('keeps 60 telemetry samples', () => {
    const t = { type: 'telemetry' as const, cpu_percent: 5, ram_percent: 6, ram_used_gb: 1, ram_total_gb: 16, gpu: null, disks: [], net_down_kbps: 0, net_up_kbps: 0, battery: null, top: [] };
    const s = run(Array.from({ length: 70 }, () => t));
    expect(s.series.down).toHaveLength(60);
  });
});

describe('what the window shows below the globe', () => {
  const item = (id: number, kind: 'user' | 'assistant', text: string) => ({ id: `${id}`, kind, text }) as HudState['transcript'][number];
  const talk = [item(1, 'user', 'old'), item(2, 'assistant', 'old answer'), item(3, 'user', 'ping?'), item(4, 'assistant', 'Let me check'), item(5, 'assistant', '8 ms')];
  it('shows the last question and its last answer only', () => expect(exchangeOf(talk, 0).map((i) => i.text)).toEqual(['ping?', '8 ms']));
  it('leaves talk from before the window opened to the history', () => {
    expect(exchangeOf(talk.slice(0, 2), 2)).toEqual([]);
    expect(exchangeOf(talk, 2).map((i) => i.text)).toEqual(['ping?', '8 ms']);
  });
  it('follows the loudness of the voice until it stops', () => {
    expect(run([{ type: 'voice.speaking', level: 0.4 }]).speaking).toBe(0.4);
    expect(run([{ type: 'voice.speaking', level: 0.4 }, { type: 'voice.speaking', level: null }]).speaking).toBeNull();
  });
});

describe('the current request', () => {
  const step = (call_id: string, panel?: Panel | null, args = {}): ServerMessage =>
    ({ type: 'tool.start', run_id: 'r', call_id, tool: 't', tier: 0, summary: 's', args, panel });
  const ended = (call_id: string, status: ToolStatus = 'ok') => ({ type: 'tool.end' as const, call_id, status, duration_ms: 1, error: null });
  const card = { approval_id: 'a', run_id: 'r', call_id: 'c', tool: 't', summary: 's', args: {}, tier: 3 as const, reason: 'x', can_remember: false, by_word: false, timeout_s: 120 };

  it('shows each card once, in the order of use, and skips steps without one or that failed', () => {
    const s = run([step('1', 'weather'), step('2'), step('3', 'load'), step('4', null), step('5', 'weather'), step('6', 'news'), ended('6', 'error')]);
    expect(panelsOf(s.activity)).toEqual(['weather', 'load']);
    expect(s.activity).toHaveLength(6);
  });

  it('starts empty after a new message, a new conversation and a reconnect', () => {
    const used = run([step('1', 'load')]);
    expect(run([{ type: 'user.echo', text: 'next', run_id: 'r2' }], used).activity).toEqual([]);
    expect(run([{ type: 'user.echo', text: 'on the right', run_id: 'r', added: true }], used).activity).toHaveLength(1); // a word in between
    expect(run([{ type: 'history', messages: [] }], used).activity).toEqual([]);
    expect(run([{ type: 'ready', history: [], approvals: [] } as unknown as ServerMessage], used).activity).toEqual([]);
  });

  it('keeps a waiting approval until it is answered, whatever else is said', () => {
    const asked = run([step('c', 'processes'), { type: 'approval.request', ...card }, { type: 'user.echo', text: 'next', run_id: 'r2' }]);
    expect(asked.approvals).toEqual([card]);
    expect(run([{ type: 'approval.resolved', approval_id: 'a', decision: 'timeout' }], asked).approvals).toEqual([]);
  });

  it('asks once for fresh data when a desk step went well, and for nothing else', () => {
    const { activity } = run([step('w', 'weather', { location: 'Paris' }), step('t', 'todos'), step('l', 'load'), step('n')]);
    expect(refreshAfter(ended('t'), activity)).toEqual({ type: 'desk.get' });
    // not weather: the core sends that report itself, and asking again would show home instead of Paris
    for (const m of [ended('w'), ended('l'), ended('n'), ended('gone'), ended('t', 'error'), step('t', 'todos')]) expect(refreshAfter(m, activity)).toBeNull();
  });
});
