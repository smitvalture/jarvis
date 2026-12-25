import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useHud } from './store';

const TAU = Math.PI * 2;
const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const reducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

/** Run a canvas draw loop that pauses while the window is hidden and handles device pixel ratio. */
function useCanvas(draw: (ctx: CanvasRenderingContext2D, w: number, h: number, now: number, dt: number) => void) {
  const ref = useRef<HTMLCanvasElement>(null);
  const fn = useRef(draw);
  fn.current = draw;
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;
    let raf = 0;
    let last = 0;
    const still = reducedMotion();
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop);
      if (now - last < (still ? 1000 : 30)) return; // the glass above it is blurred again with every picture
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      if (w && h) {
        if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
          canvas.width = Math.round(w * dpr);
          canvas.height = Math.round(h * dpr);
        }
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        fn.current(ctx, w, h, now, Math.min((now - last) / 1000, 0.1));
      }
      last = now;
    };
    const resume = () => { cancelAnimationFrame(raf); last = 0; raf = requestAnimationFrame(loop); };
    window.addEventListener('focus', resume);
    document.addEventListener('visibilitychange', resume);
    raf = requestAnimationFrame(loop);
    return () => { cancelAnimationFrame(raf); document.removeEventListener('visibilitychange', resume); window.removeEventListener('focus', resume); };
  }, []);
  return ref;
}

// ---- Backdrop: faint drifting depth grid and dust behind the whole HUD ---------------------------------

export function Backdrop() {
  const dust = useRef<{ x: number; y: number; z: number; s: number }[]>([]);
  const theme = useRef<{ name?: string; line: string; dust: string }>({ line: '', dust: '' });
  const ref = useCanvas((ctx, w, h, now, dt) => {
    const name = document.documentElement.dataset.theme ?? 'ion';
    if (theme.current.name !== name) theme.current = { name, line: css('--grid'), dust: css('--ion-bright') };
    if (dust.current.length === 0) {
      dust.current = Array.from({ length: 36 }, () => ({ x: Math.random(), y: Math.random(), z: 0.2 + Math.random() * 0.8, s: Math.random() * TAU }));
    }
    const still = reducedMotion();
    ctx.clearRect(0, 0, w, h);
    // Perspective floor grid receding to a horizon just below the centre.
    const horizon = h * 0.56;
    const t = still ? 0 : now / 1000;
    ctx.strokeStyle = theme.current.line;
    ctx.lineWidth = 1;
    for (let i = 0; i <= 14; i++) {
      const p = ((i + (t * 0.12) % 1) / 14);
      const y = horizon + Math.pow(p, 2.2) * (h - horizon);
      ctx.globalAlpha = 0.2 * p;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(w, y);
      ctx.stroke();
    }
    for (let i = -12; i <= 12; i++) {
      ctx.globalAlpha = 0.08;
      ctx.beginPath();
      ctx.moveTo(w / 2 + i * 26, horizon);
      ctx.lineTo(w / 2 + i * 190, h);
      ctx.stroke();
    }
    // Dust drifting upward at different depths.
    ctx.fillStyle = theme.current.dust;
    for (const d of dust.current) {
      if (!still) {
        d.y -= dt * 0.012 * d.z;
        d.x += Math.sin(t * 0.3 + d.s) * dt * 0.004;
        if (d.y < -0.02) { d.y = 1.02; d.x = Math.random(); }
      }
      ctx.globalAlpha = 0.05 + 0.18 * d.z * (0.6 + 0.4 * Math.sin(t * 1.3 + d.s));
      const s = 0.8 + d.z * 1.4;
      ctx.fillRect(d.x * w, d.y * h, s, s);
    }
    ctx.globalAlpha = 1;
  });
  return <canvas ref={ref} className="backdrop" aria-hidden="true" />;
}

// ---- Text and number motion ----------------------------------------------------------------------

const GLYPHS = 'ABCDEFGHJKLMNPQRSTUVWXYZ0123456789/<>-_';

/** Decode-in effect for headings: characters resolve left to right once, on mount. */
export function Scramble({ text, delay = 0 }: { text: string; delay?: number }) {
  const [shown, setShown] = useState(reducedMotion() ? text : '');
  useEffect(() => {
    if (reducedMotion()) { setShown(text); return; }
    let raf = 0;
    const start = performance.now() + delay;
    const tick = (now: number) => {
      const p = Math.max(0, (now - start) / 550);
      const solid = Math.floor(p * text.length);
      if (p >= 1) { setShown(text); return; }
      let out = text.slice(0, solid);
      for (let i = solid; i < Math.min(text.length, solid + 4); i++) out += text[i] === ' ' ? ' ' : GLYPHS[Math.floor(Math.random() * GLYPHS.length)];
      setShown(now < start ? '' : out);
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [text, delay]);
  return <span aria-label={text}><span aria-hidden="true">{shown}</span></span>;
}

/** Smoothly animate a number towards its latest value. */
export function useTween(value: number, ms = 500): number {
  const [shown, setShown] = useState(value);
  const from = useRef(value);
  useEffect(() => {
    if (reducedMotion()) { setShown(value); return; }
    const start = performance.now();
    const origin = from.current;
    let raf = 0;
    const tick = (now: number) => {
      const p = Math.min(1, (now - start) / ms);
      const v = origin + (value - origin) * (1 - Math.pow(1 - p, 3));
      from.current = v;
      setShown(v);
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [value, ms]);
  return shown;
}

export function Num({ value, digits = 0, suffix = '' }: { value: number; digits?: number; suffix?: string }) {
  return <>{useTween(value).toFixed(digits)}{suffix}</>;
}

export function Block({ title, children, className = '', delay = 0, aside }: {
  title: string; children: ReactNode; className?: string; delay?: number; aside?: ReactNode;
}) {
  return (
    <section className={`block ${className}`} style={{ animationDelay: `${delay}ms` }} aria-label={title}>
      <h2 className="block__title"><i aria-hidden="true" /><Scramble text={title} delay={delay} />{aside && <span className="block__aside">{aside}</span>}</h2>
      {children}
    </section>
  );
}

// ---- Minimal, safe Markdown for assistant replies (no HTML injection) ------------------------------

function inline(text: string, key: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*([^*]+)\*\*|`([^`]+)`)/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let i = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(m[2] !== undefined ? <strong key={`${key}b${i++}`}>{m[2]}</strong> : <code key={`${key}c${i++}`}>{m[3]}</code>);
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function Markdown({ text }: { text: string }) {
  const blocks: ReactNode[] = [];
  let list: { ordered: boolean; items: string[] } | null = null;
  const flush = () => {
    if (!list) return;
    const items = list.items.map((it, i) => <li key={i}>{inline(it, `l${blocks.length}-${i}`)}</li>);
    blocks.push(list.ordered ? <ol key={blocks.length}>{items}</ol> : <ul key={blocks.length}>{items}</ul>);
    list = null;
  };
  for (const raw of text.split('\n')) {
    const line = raw.trimEnd();
    const ordered = /^\s*\d+[.)]\s+(.*)$/.exec(line);
    const bullet = /^\s*[-*•]\s+(.*)$/.exec(line);
    if (ordered || bullet) {
      const isOrdered = !!ordered;
      if (!list || list.ordered !== isOrdered) { flush(); list = { ordered: isOrdered, items: [] }; }
      list.items.push((ordered ?? bullet)![1]);
      continue;
    }
    flush();
    if (!line.trim()) continue;
    const heading = /^#{1,4}\s+(.*)$/.exec(line);
    blocks.push(heading
      ? <p key={blocks.length} className="md__h">{inline(heading[1], `h${blocks.length}`)}</p>
      : <p key={blocks.length}>{inline(line, `p${blocks.length}`)}</p>);
  }
  flush();
  return <div className="md">{blocks}</div>;
}

// ---- What Jarvis hears, live, while it takes a spoken request ----------------------------------------

export function VoiceOverlay() {
  const voice = useHud((s) => s.voice);
  return (
    <div className="voice" role="status" aria-live="polite">
      <p className={`voice__text${voice.text ? '' : ' voice__text--waiting'}`}>{voice.text || 'Say what you need'}</p>
      {voice.windowS > 0 && <div className="voice__timer" aria-hidden="true"><i key={voice.startedAt} style={{ animationDuration: `${voice.windowS}s` }} /></div>}
    </div>
  );
}
