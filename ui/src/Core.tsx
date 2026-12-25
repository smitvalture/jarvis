import { useEffect, useRef, type MouseEvent } from 'react';
import type { AgentState } from './protocol';
import { send } from './socket';
import { spokenName, useHud, waitsForMore, type HudState } from './store';

type Visual = AgentState | 'listening' | 'speaking' | 'offline';

const LABEL: Record<Visual, string> = {
  idle: 'READY', listening: 'LISTENING TO YOU', speaking: 'SPEAKING', thinking: 'THINKING', acting: 'WORKING',
  awaiting_approval: 'WAITING FOR YOU', error: 'SOMETHING WENT WRONG', offline: 'OFFLINE',
};

// Motion profile per state: rotation speed, cloud radius, turbulence, brightness.
const PROFILE: Record<Visual, { spin: number; radius: number; turb: number; glow: number }> = {
  idle: { spin: 0.14, radius: 0.86, turb: 0.025, glow: 0.92 },
  listening: { spin: 0.1, radius: 0.76, turb: 0.02, glow: 1.0 },
  speaking: { spin: 0.26, radius: 0.92, turb: 0.05, glow: 1.0 },
  thinking: { spin: 0.95, radius: 0.8, turb: 0.13, glow: 1.0 },
  acting: { spin: 1.5, radius: 0.9, turb: 0.07, glow: 1.0 },
  awaiting_approval: { spin: 0.05, radius: 0.84, turb: 0.01, glow: 0.95 },
  error: { spin: 0.25, radius: 0.9, turb: 0.3, glow: 0.85 },
  offline: { spin: 0.03, radius: 0.78, turb: 0.0, glow: 0.3 },
};

const POINTS = 2200; // drawn by default; avatar_particles can ask for fewer or more, up to MAX_POINTS
const MAX_POINTS = 6000;
const TAU = Math.PI * 2;

interface Cloud { x: Float32Array; y: Float32Array; z: Float32Array; r: Float32Array; phase: Float32Array }

// The figure the sphere can morph into: the same particles, re-homed onto a standing body.
const HEAD = 0, TORSO = 1, ARM_L = 2, ARM_R = 3, LEG_L = 4, LEG_R = 5;
interface Figure { x: Float32Array; y: Float32Array; z: Float32Array; part: Uint8Array }
const SHOULDER_R: [number, number] = [0.27, -0.52];
const SHOULDER_L: [number, number] = [-0.27, -0.52];

function buildFigure(): Figure {
  const f: Figure = { x: new Float32Array(MAX_POINTS), y: new Float32Array(MAX_POINTS), z: new Float32Array(MAX_POINTS), part: new Uint8Array(MAX_POINTS) };
  // A point near the surface of a unit ball (surface-weighted so limbs read as outlines of light).
  const ball = (): [number, number, number] => {
    const u = Math.random() * 2 - 1, th = Math.random() * TAU, r = Math.pow(Math.random(), 0.35), s = Math.sqrt(1 - u * u);
    return [r * s * Math.cos(th), r * u, r * s * Math.sin(th)];
  };
  const limb = (i: number, ax: number, ay: number, bx: number, by: number, radius: number) => {
    const u = Math.random(), [dx, dy, dz] = ball();
    f.x[i] = ax + (bx - ax) * u + dx * radius; f.y[i] = ay + (by - ay) * u + dy * radius * 0.6; f.z[i] = dz * radius;
  };
  for (let i = 0; i < MAX_POINTS; i++) {
    const pick = Math.random();
    if (pick < 0.15) { const [dx, dy, dz] = ball(); f.part[i] = HEAD; f.x[i] = dx * 0.16; f.y[i] = -0.8 + dy * 0.19; f.z[i] = dz * 0.16; }
    else if (pick < 0.47) { // torso tapers from the shoulders to the waist
      const [dx, dy, dz] = ball(); const taper = 1 - 0.22 * (dy * 0.5 + 0.5);
      f.part[i] = TORSO; f.x[i] = dx * 0.25 * taper; f.y[i] = -0.25 + dy * 0.36; f.z[i] = dz * 0.13;
    }
    else if (pick < 0.56) { f.part[i] = ARM_L; limb(i, SHOULDER_L[0], SHOULDER_L[1], -0.37, 0.04, 0.055); }
    else if (pick < 0.65) { f.part[i] = ARM_R; limb(i, SHOULDER_R[0], SHOULDER_R[1], 0.37, 0.04, 0.055); }
    else if (pick < 0.825) { f.part[i] = LEG_L; limb(i, -0.11, 0.1, -0.14, 0.96, 0.075); }
    else { f.part[i] = LEG_R; limb(i, 0.11, 0.1, 0.14, 0.96, 0.075); }
  }
  return f;
}

// How a mood asked for by a tool changes the resting Core (only while Jarvis is idle or listening).
const MOOD: Record<string, { spin?: number; radius?: number; turb?: number; glow?: number; tone?: 'ok' | 'amber' | 'danger' }> = {
  neutral: {}, thinking: { spin: 0.7, turb: 0.1 }, happy: { spin: 0.36, radius: 0.94, tone: 'ok' },
  concerned: { turb: 0.07, tone: 'amber' }, alert: { spin: 0.6, turb: 0.13, tone: 'danger' },
  focused: { radius: 0.76, spin: 0.22, turb: 0.012 }, listening: { spin: 0.34, radius: 0.98, turb: 0.05 },
  speaking: { spin: 0.3, radius: 0.92, turb: 0.06 }, sleeping: { spin: 0.04, radius: 0.8, glow: 0.45, turb: 0.008 },
};

function buildCloud(): Cloud {
  const c: Cloud = {
    x: new Float32Array(MAX_POINTS), y: new Float32Array(MAX_POINTS), z: new Float32Array(MAX_POINTS),
    r: new Float32Array(MAX_POINTS), phase: new Float32Array(MAX_POINTS),
  };
  const golden = Math.PI * (3 - Math.sqrt(5));
  // Evenly spread directions, stored in shuffled order so drawing any first N still covers the whole sphere.
  const order = Array.from({ length: MAX_POINTS }, (_, i) => i);
  for (let i = MAX_POINTS - 1; i > 0; i--) { const j = Math.floor(Math.random() * (i + 1)); [order[i], order[j]] = [order[j], order[i]]; }
  for (let i = 0; i < MAX_POINTS; i++) {
    const k = order[i];
    const yy = 1 - (k / (MAX_POINTS - 1)) * 2;
    const ring = Math.sqrt(1 - yy * yy);
    const theta = k * golden;
    c.x[i] = Math.cos(theta) * ring;
    c.y[i] = yy;
    c.z[i] = Math.sin(theta) * ring;
    // Two populations: a bright shell and a volume that thickens towards the centre.
    c.r[i] = i % 3 === 0 ? 0.92 + Math.random() * 0.08 : 0.25 + Math.pow(Math.random(), 0.7) * 0.7;
    c.phase[i] = Math.random() * TAU;
  }
  return c;
}

function hexToRgb(hex: string): [number, number, number] {
  const h = hex.slice(1);
  const n = parseInt(h.length === 3 ? h.replace(/./g, '$&$&') : h, 16); // the build shortens #ff00ff to #f0f
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
type Rgb = [number, number, number];
const blend = (a: Rgb, b: Rgb, share: number): Rgb => [0, 1, 2].map((i) => Math.round(a[i] + (b[i] - a[i]) * share)) as Rgb;
const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
/** The main band, as a share of the canvas. Leader lines start there. */
export const RING = 0.41;

/** The Core: a turning sphere of light points inside broken, ticked rings, the same drawing as mac/Sources/Jarvis/Globe.swift.
 *  Its motion shows what Jarvis is doing. A click makes Jarvis listen, or stop.
 *  `small`: the floating globe, with fewer points and a calmer pace because it is there all day. */
export function Core({ said, small = false, onPress }: { said: boolean; small?: boolean; onPress?: (e: MouseEvent) => void }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const agent = useHud((s) => s.agent);
  const conn = useHud((s) => s.conn);
  const detail = useHud((s) => s.agentDetail);
  const hearing = useHud((s) => s.voice.active && (s.approvals.length === 0 || s.voice.text !== ''));
  const more = useHud(waitsForMore);
  const speaking = useHud((s) => s.speaking !== null && s.approvals.length === 0);
  const wake = useHud((s) => s.integrations?.wake);
  const name = useHud(spokenName);
  const theme = useHud((s) => s.settings?.theme);
  const visual: Visual = conn !== 'online' ? 'offline' : hearing ? 'listening' : speaking ? 'speaking' : agent;
  const live = useRef({
    visual, pulse: useHud.getState().pulse, pulseAt: 0, voice: 0,
    mood: 'neutral', intensity: 1, pose: 'idle', human: false, morphMs: 1500, count: POINTS, speed: 1,
    primary: null as [number, number, number] | null, secondary: null as [number, number, number] | null,
  });
  live.current.visual = visual;

  useEffect(() => {
    const sync = (s: HudState) => {
      if (s.pulse !== live.current.pulse) { live.current.pulse = s.pulse; live.current.pulseAt = performance.now(); }
      // the microphone while it listens, Jarvis's own voice while it speaks
      live.current.voice = s.voice.active ? s.voice.level : s.speaking ?? 0;
      const a = s.avatar;
      live.current.mood = a?.mood ?? 'neutral';
      live.current.intensity = a?.mood_intensity ?? 1;
      live.current.pose = a?.pose ?? 'idle';
      live.current.human = a?.form === 'human';
      live.current.morphMs = a?.transition_ms ?? 1500;
      live.current.count = Math.max(600, Math.min(MAX_POINTS, Math.round(a?.particles ?? POINTS)));
      if (small) live.current.count = 700;
      live.current.speed = Math.max(0.1, Math.min(5, a?.animation_speed ?? 1));
      const custom = !!a?.custom_colors && /^#[0-9a-f]{6}$/i.test(a.colorway.primary) && /^#[0-9a-f]{6}$/i.test(a.colorway.secondary);
      live.current.primary = custom && a ? hexToRgb(a.colorway.primary) : null;
      live.current.secondary = custom && a ? hexToRgb(a.colorway.secondary) : null;
    };
    sync(useHud.getState());
    return useHud.subscribe(sync);
  }, [small]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
    const col = {
      ion: hexToRgb(css('--core')), bright: hexToRgb(css('--core-bright')), amber: hexToRgb(css('--amber')),
      danger: hexToRgb(css('--danger')), ok: hexToRgb(css('--ok')), faint: hexToRgb(css('--text-faint')),
      mark: hexToRgb(css('--mark')), pale: hexToRgb('#fff0cc'), // the few marks that matter stand out in the other colour
    };
    const cloud = buildCloud();
    const figure = buildFigure();
    let morph = 0; // 0 = sphere, 1 = human figure
    let arm = 0; // right-arm angle for the current gesture, eased
    const cur = { ...PROFILE.idle };
    let voice = 0; // smoothed loudness of whoever is speaking
    let closed = 0; // 1 = the broken band has closed to a full circle
    // 0..1: the user is talking, and Jarvis is talking. The two must never look alike: gold and inwards, blue and outwards.
    let hear = 0, tell = 0;
    const heard = new Array<number>(48).fill(0); // the last two seconds of the user's voice, newest first
    let heardAt = 0;
    let waves: { age: number; strength: number }[] = []; // what Jarvis's voice sends out
    let waveAt = 0;
    let angle = 0;
    const turns = [0, 0, 0, 0]; // band, dashes, ticks, tilted lines; neighbours turn opposite ways
    const lean = [0, 0]; // the rings shift a little with the mouse, the far ones less than the near ones
    let pointer: [number, number] | null = null;
    let last = performance.now();
    let raf = 0;
    let intro = 0.35; // assembly animation on mount; never starts from nothing, so a stalled frame still shows the Core

    const draw = (now: number) => {
      // 30 frames a second are plenty at rest; the small globe needs even less, and nothing while it is put away.
      const rest = live.current.visual === 'idle';
      const away = small && useHud.getState().integrations?.floating === false;
      if (now - last < (away ? 500 : small ? (rest ? 95 : 30) : rest ? 30 : 0)) { raf = requestAnimationFrame(draw); return; }
      if (away) { last = now; raf = requestAnimationFrame(draw); return; }
      const dt = Math.min((now - last) / 1000, 0.1);
      last = now;
      const still = reduced.matches;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const size = canvas.clientWidth;
      if (size === 0) { raf = requestAnimationFrame(draw); return; }
      if (canvas.width !== Math.round(size * dpr)) canvas.width = canvas.height = Math.round(size * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, size, size);

      const v = live.current.visual;
      // A mood set by a tool shapes the Core only at rest: working states always show through.
      const resting = v === 'idle' || v === 'listening' || v === 'speaking';
      const mood = resting ? MOOD[live.current.mood] ?? MOOD.neutral : MOOD.neutral;
      const weight = Math.max(0, Math.min(1, live.current.intensity));
      const base = PROFILE[v];
      const mix = (from: number, to: number | undefined) => (to === undefined ? from : from + (to - from) * weight);
      const target = { spin: mix(base.spin, mood.spin), radius: mix(base.radius, mood.radius), turb: mix(base.turb, mood.turb), glow: mix(base.glow, mood.glow) };
      const k = Math.min(dt * 3, 1);
      const wantMorph = live.current.human ? 1 : 0;
      morph = still ? wantMorph : morph + Math.sign(wantMorph - morph) * Math.min(Math.abs(wantMorph - morph), dt / Math.max(0.2, live.current.morphMs / 1000));
      const shape = morph * morph * (3 - 2 * morph); // eased
      const pose = live.current.pose;
      cur.spin += (target.spin - cur.spin) * k;
      cur.radius += (target.radius - cur.radius) * k;
      cur.turb += (target.turb - cur.turb) * k;
      cur.glow += (target.glow - cur.glow) * k;
      intro = still ? 1 : Math.min(1, intro + dt / 1.4);
      const ease = 1 - Math.pow(1 - intro, 3);
      const pace = live.current.speed;
      if (!still) {
        angle += cur.spin * dt * pace;
        const hurry = v === 'awaiting_approval' ? 0 : v === 'listening' ? 0.4 : 0.8 + cur.spin * 1.6;
        [0.16, -0.1, 0.045, -0.26].forEach((rate, i) => { turns[i] += rate * hurry * dt * pace; });
        for (const i of [0, 1]) lean[i] += ((pointer?.[i] ?? 0) - lean[i]) * Math.min(dt * 3, 1);
      }
      closed += ((v === 'awaiting_approval' ? 1 : 0) - closed) * (still ? 1 : Math.min(dt * 5, 1));
      // A quiet microphone must move the picture too, so soft sounds are lifted.
      const loud = v === 'listening' ? Math.min(1, Math.max(0, Math.sqrt(live.current.voice) * 1.2 - 0.05)) : v === 'speaking' ? live.current.voice : 0;
      voice += (loud - voice) * Math.min(dt * (loud > voice ? 25 : 6), 1); // up at once, down softly, like a needle
      const settle = (value: number, on: boolean) => value + ((on ? 1 : 0) - value) * (still ? 1 : Math.min(dt * (on ? 10 : 5), 1));
      hear = settle(hear, v === 'listening'); tell = settle(tell, v === 'speaking');
      const flare = Math.max(hear, tell);
      if (still) heard.fill(voice);
      else {
        for (heardAt += dt; heardAt > 0.04; heardAt -= 0.04) { heard.pop(); heard.unshift(v === 'listening' ? voice : 0); }
        waveAt += dt;
        if (v === 'speaking' && voice > 0.12 && waveAt > 0.24) { waveAt = 0; waves.push({ age: 0, strength: voice }); }
        waves = waves.map((w) => ({ ...w, age: w.age + dt / 1.2 })).filter((w) => w.age < 1);
      }
      const c = size / 2;
      const R = size * RING;
      const tone = mood.tone && weight > 0.3 ? col[mood.tone] : null;
      const rgb = v === 'awaiting_approval' ? col.amber : v === 'error' ? col.danger : v === 'offline' ? col.faint : tone ?? (resting || v === 'thinking' || v === 'acting' ? live.current.primary : null) ?? col.ion;
      const hot = v === 'awaiting_approval' ? col.amber : v === 'error' ? col.danger : tone ?? (v !== 'offline' ? live.current.secondary : null) ?? col.bright;
      const stroke = (a: number, cc = rgb) => `rgba(${cc[0]},${cc[1]},${cc[2]},${a})`;
      const t = now / 1000;

      // ---- core glow -----------------------------------------------------------------------
      const talk = resting && live.current.mood === 'speaking' && !still ? 0.05 * weight * Math.abs(Math.sin(now / 1000 * 7)) : 0;
      const sphereR = Math.max(1, R * 0.7 * cur.radius * ease * (1 + 0.08 * tell + (0.2 * tell + 0.05 * hear) * voice + talk));
      const breathe = still ? 0.5 : 0.5 + 0.5 * Math.sin(t * (v === 'idle' ? 0.8 : 2.4));
      const glow = ctx.createRadialGradient(c, c, 0, c, c, sphereR * 1.5);
      const boost = 1 + 0.9 * tell + 0.3 * hear + 0.8 * voice; // the sphere visibly brightens the instant the name is heard
      glow.addColorStop(0, stroke(Math.min(1, 0.55 * cur.glow * boost), hot));
      glow.addColorStop(0.18, stroke(Math.min(1, 0.3 * cur.glow * boost)));
      glow.addColorStop(0.6, stroke(Math.min(0.6, 0.07 * cur.glow * boost * 1.6)));
      glow.addColorStop(1, stroke(0));
      ctx.fillStyle = glow;
      ctx.beginPath();
      ctx.arc(c, c, sphereR * 1.5, 0, TAU);
      ctx.fill();

      // ---- particle sphere -----------------------------------------------------------------
      ctx.globalCompositeOperation = 'lighter';
      // As the figure forms, the spin gives way to a slow sway so the body faces the viewer.
      const facing = angle * (1 - shape) + (still ? 0 : 0.32 * Math.sin(t * 0.5)) * shape;
      const cosA = Math.cos(facing);
      const sinA = Math.sin(facing);
      const tilt = 0.38 * (1 - shape);
      const cosT = Math.cos(tilt);
      const sinT = Math.sin(tilt);
      // Gestures: the right arm swings from the shoulder; the head nods or turns.
      const wave = still ? 0 : Math.sin(t * 6);
      const wantArm = pose === 'waving' || pose === 'greeting' ? -2.35 + 0.3 * wave : pose === 'pointing' ? -1.5 : pose === 'presenting' ? -1.15 + 0.05 * wave : pose === 'typing' ? -0.5 + 0.04 * wave : 0;
      arm += (wantArm - arm) * Math.min(dt * 6, 1);
      const cosArm = Math.cos(arm), sinArm = Math.sin(arm);
      const nod = pose === 'nodding' && !still ? 0.035 * Math.sin(t * 5) : 0;
      const turn = pose === 'shaking_head' && !still ? 0.05 * Math.sin(t * 6) : 0;
      const body = 1.28; // the figure stands a little taller than the sphere is wide
      const count = live.current.count;
      const fine = Math.min(1, Math.max(0.55, size / 320)); // smaller points on a small globe
      for (let i = 0; i < count; i++) {
        const wob = 1 + cur.turb * Math.sin(t * 3.1 + cloud.phase[i])
          + (still ? 0 : 0.04 * hear * Math.sin(t * 6 + cloud.r[i] * 9) + 0.09 * tell * voice * Math.sin(t * 9 - cloud.r[i] * 9)); // inwards, outwards
        const rr = cloud.r[i] * wob;
        let x0 = cloud.x[i] * rr;
        let y0 = cloud.y[i] * rr;
        let z0 = cloud.z[i] * rr;
        if (shape > 0.001) {
          let fx = figure.x[i], fy = figure.y[i];
          const part = figure.part[i];
          if (part === ARM_R && arm !== 0) {
            const ax = fx - SHOULDER_R[0], ay = fy - SHOULDER_R[1];
            fx = SHOULDER_R[0] + ax * cosArm - ay * sinArm;
            fy = SHOULDER_R[1] + ax * sinArm + ay * cosArm;
          } else if (part === ARM_L && pose === 'typing') {
            const ax = fx - SHOULDER_L[0], ay = fy - SHOULDER_L[1];
            fx = SHOULDER_L[0] + ax * cosArm + ay * sinArm;
            fy = SHOULDER_L[1] - ax * sinArm + ay * cosArm;
          } else if (part === HEAD) { fy += nod; fx += turn; }
          const shimmer = 1 + cur.turb * 0.5 * Math.sin(t * 3.1 + cloud.phase[i]);
          x0 += (fx * body * shimmer - x0) * shape;
          y0 += (fy * body * shimmer - y0) * shape;
          z0 += (figure.z[i] * body * shimmer - z0) * shape;
        }
        const x1 = x0 * cosA + z0 * sinA;
        const z1 = -x0 * sinA + z0 * cosA;
        const y2 = y0 * cosT - z1 * sinT;
        const z2 = y0 * sinT + z1 * cosT;
        const depth = (z2 + 1) / 2; // 0 back … 1 front
        const persp = 0.82 + depth * 0.3;
        const px = c + x1 * sphereR * persp;
        const py = c + y2 * sphereR * persp;
        const inner = 1 - cloud.r[i];
        const twinkle = 0.55 + 0.45 * Math.sin(t * 1.7 + cloud.phase[i]);
        const alpha = (0.2 + depth * 0.8) * cur.glow * twinkle;
        const star = i % 37 === 0; // a few larger points give the cloud sparkle and depth cues
        const s = (0.9 + depth * 1.5) * (inner > 0.5 ? 1.3 : 1) * (star ? 2.1 : 1) * fine;
        ctx.fillStyle = star ? `rgba(255,255,255,${Math.min(1, alpha * 1.4)})` : inner > 0.45 ? stroke(Math.min(1, alpha * 1.3), hot) : stroke(alpha);
        ctx.fillRect(px - s / 2, py - s / 2, s, s);
      }
      // bright nucleus
      const nucleus = ctx.createRadialGradient(c, c, 0, c, c, sphereR * 0.42);
      const heart = 1 - 0.85 * shape; // the nucleus dims as the particles leave it to form the body
      nucleus.addColorStop(0, `rgba(255,255,255,${0.95 * cur.glow * (0.8 + 0.2 * breathe) * heart})`);
      nucleus.addColorStop(0.12, `rgba(255,255,255,${0.7 * cur.glow * heart})`);
      nucleus.addColorStop(0.4, stroke(0.45 * cur.glow * heart, hot));
      nucleus.addColorStop(1, stroke(0));
      ctx.fillStyle = nucleus;
      ctx.beginPath();
      ctx.arc(c, c, sphereR * 0.42, 0, TAU);
      ctx.fill();
      ctx.globalCompositeOperation = 'source-over';

      // ---- rings, from the inside out; each layer leans towards the mouse a little more than the one below it ----
      const mark = v === 'awaiting_approval' ? col.amber : v === 'offline' ? col.faint : col.mark;
      // while the user talks the rings are theirs, in the other colour
      const rim = blend(rgb, mark, hear), rimHot = blend(hot, col.pale, hear);
      const g = cur.glow;
      const at = (a: number, r: number): [number, number] => [c + Math.cos(a) * r, c + Math.sin(a) * r];
      const arc = (r: number, from: number, length: number, style: string, width: number) => {
        ctx.strokeStyle = style; ctx.lineWidth = width;
        ctx.beginPath(); ctx.arc(c, c, r, from, from + length); ctx.stroke();
      };
      const layer = (depth: number, paint: () => void) => {
        ctx.save(); ctx.translate(lean[0] * depth, lean[1] * depth); ctx.globalCompositeOperation = 'lighter'; ctx.lineCap = 'butt';
        paint(); ctx.restore();
      };

      layer(2, () => { // two thin circles seen at an angle, like the frame of a gyroscope
        [0.32, -0.5].forEach((slant, i) => {
          const r = R * (0.66 + 0.03 * i), flat = 0.34 + 0.1 * i, turn = slant + turns[3] * (i ? -0.7 : 1), spark = turns[3] * 5;
          ctx.strokeStyle = stroke(0.3 * g, rim); ctx.lineWidth = 1;
          ctx.beginPath(); ctx.ellipse(c, c, r, r * flat, turn, 0, TAU * ease); ctx.stroke();
          const x = r * Math.cos(spark), y = r * flat * Math.sin(spark);
          ctx.fillStyle = stroke(g, i ? hot : mark);
          ctx.beginPath(); ctx.arc(c + x * Math.cos(turn) - y * Math.sin(turn), c + x * Math.sin(turn) + y * Math.cos(turn), 1.8, 0, TAU); ctx.fill();
        });
      });
      if (hear > 0.01) layer(5, () => { // the user's voice: a line of bars that starts at the top and runs down both sides
        ctx.lineCap = 'round';
        heard.forEach((level, i) => {
          const h = R * (0.007 + 0.1 * level) * ease;
          ctx.strokeStyle = stroke(hear * (0.45 + 0.55 * Math.min(1, level * 2)), level > 0.55 ? rimHot : rim); ctx.lineWidth = Math.max(2, R * 0.018);
          ctx.beginPath();
          for (const side of [-1, 1]) { const a = -Math.PI / 2 + side * (i + 0.5) / heard.length * Math.PI; ctx.moveTo(...at(a, R * 0.86 - h)); ctx.lineTo(...at(a, R * 0.86 + h)); }
          ctx.stroke();
        });
        if (!still) for (let k = 0; k < 3; k++) { // and rings that close in
          const way = (t * 0.6 + k / 3) % 1, from = R * 0.73, to = sphereR * 0.8;
          arc(from + (to - from) * way, 0, TAU, stroke(hear * Math.sin(way * Math.PI) * (0.12 + 0.6 * voice), rim), 1.5);
        }
      });
      for (const w of waves) { // Jarvis's voice: a wave leaves the globe with every loud syllable
        const way = 1 - Math.pow(1 - w.age, 2);
        arc(sphereR * 0.9 + (R * 1.2 - sphereR * 0.9) * way, 0, TAU, stroke((1 - w.age) * (0.5 + 0.5 * w.strength) * tell, hot), (1 + 4 * w.strength * (1 - w.age)) * fine);
      }
      layer(3, () => { // the scale; its marks grow with Jarvis's voice
        const marks = [new Path2D(), new Path2D()];
        for (let i = 0; i < 120; i++) {
          const a = (i / 120) * TAU - Math.PI / 2 + turns[2], big = i % 10 === 0;
          const beat = 0.35 + 0.65 * Math.abs(Math.sin(t * (4 + (i % 7)) + i * 1.7));
          const length = Math.min(0.12, (big ? 0.05 : 0.025) * ease + (still ? 0.12 : 0.24 * beat) * voice * tell);
          marks[+big].moveTo(...at(a, R * 0.75)); marks[+big].lineTo(...at(a, R * (0.75 + length)));
        }
        ctx.lineWidth = 1; ctx.strokeStyle = stroke((0.4 + 0.5 * flare) * g, rim); ctx.stroke(marks[0]);
        ctx.lineWidth = 1.5; ctx.strokeStyle = stroke(0.95 * g, rimHot); ctx.stroke(marks[1]);
      });
      layer(5, () => { // dashes of many lengths that travel round, a few of them in the other colour
        for (let i = 0, a = 0; i < 26; i++) {
          const length = 0.05 + 0.17 * ((i * 7 + 3) % 5) / 4;
          if (a + length >= TAU * ease) break;
          const special = i % 9 === 4;
          arc(R * 0.86, a + turns[1], length, stroke((special ? 0.95 : 0.42) * g * (1 - hear), special ? mark : rgb), Math.max(1.5, R * (special ? 0.016 : 0.012)));
          a += length + 0.045 + 0.07 * ((i * 5 + 1) % 4) / 3;
        }
      });
      layer(8, () => { // the main band: three broken pieces with teeth, closed to a full circle while Jarvis waits for an answer
        [[0, 2.15], [2.62, 1.35], [4.42, 1.3]].forEach(([begin, long], i) => {
          const from = begin + ((i * TAU) / 3 - begin) * closed + turns[0], length = (long + (TAU / 3 - 0.02 - long) * closed) * ease;
          const broken = v === 'error' && i === 1, tint = broken ? col.danger : rim;
          arc(R, from, length, stroke((broken ? 0.7 : 0.22) * g, tint), R * 0.07);
          for (const edge of [0.963, 1.037]) arc(R * edge, from, length, stroke(0.95 * g, tint), 1.2);
          ctx.strokeStyle = stroke(0.5 * g, rimHot); ctx.lineWidth = 1; ctx.beginPath();
          for (let k = 1; k < length / 0.075 - 1; k++) { ctx.moveTo(...at(from + k * 0.075, R * 0.975)); ctx.lineTo(...at(from + k * 0.075, R * (k % 4 === 0 ? 1.03 : 1.005))); }
          ctx.stroke();
          arc(R, from, 0.07 * ease, stroke(g, i === 0 ? mark : tint), R * 0.07); // a solid block closes one end
          const tip = from + length - 0.12; // and one short arm reaches out
          ctx.strokeStyle = stroke(0.7 * g * (1 - closed), rimHot); ctx.lineWidth = 1;
          ctx.beginPath(); ctx.moveTo(...at(tip, R * 1.05)); ctx.lineTo(...at(tip, R * 1.13)); ctx.lineTo(...at(tip + 0.06, R * 1.17)); ctx.stroke();
        });
        arc(R * 1.1, -turns[0] * 0.6 + 0.5, 1.1 * ease, stroke(0.85 * g, mark), 1.4);
        arc(R * 1.1, -turns[0] * 0.6 + 3.4, 0.7 * ease, stroke(0.6 * g, rim), 1.2);
      });

      if ((v === 'thinking' || v === 'acting') && !still) { // a sweep runs round between the rings
        for (let i = 0; i < 14; i++) arc(R * 0.93, t * 3.2 - i * 0.09, 0.085, stroke(0.85 * (1 - i / 14), hot), 2);
      }
      const age = (now - live.current.pulseAt) / 800;
      if (live.current.pulseAt && age < 1 && !still) arc(sphereR * 0.4 + (R * 1.15 - sphereR * 0.4) * (1 - Math.pow(1 - age, 3)), 0, TAU, stroke(1 - age, mark), 2);
      raf = requestAnimationFrame(draw);
    };

    // Restart on focus/visibility as a second line of defence, and so `dt` does not jump after a pause.
    const resume = () => { cancelAnimationFrame(raf); last = performance.now(); raf = requestAnimationFrame(draw); };
    const move = (e: PointerEvent) => { const b = canvas.getBoundingClientRect(); pointer = [((e.clientX - b.left) / b.width) * 2 - 1, ((e.clientY - b.top) / b.height) * 2 - 1]; };
    const leave = () => { pointer = null; };
    canvas.addEventListener('pointermove', move);
    canvas.addEventListener('pointerleave', leave);
    window.addEventListener('focus', resume);
    document.addEventListener('visibilitychange', resume);
    raf = requestAnimationFrame(draw);
    return () => { cancelAnimationFrame(raf); document.removeEventListener('visibilitychange', resume); window.removeEventListener('focus', resume); canvas.removeEventListener('pointermove', move); canvas.removeEventListener('pointerleave', leave); };
  }, [theme, small]); // the colours are read once per theme

  const deaf = visual === 'idle' && !!wake && (wake.silent || wake.state === 'error');
  const word = deaf ? (wake.silent ? 'MICROPHONE SILENT' : 'MICROPHONE NOT WORKING')
    : visual === 'idle' && wake?.state === 'listening' ? `SAY “HEY ${name.toUpperCase()}”` : visual === 'speaking' ? `${name.toUpperCase()} IS SPEAKING`
    : visual === 'listening' && more ? 'LISTENING · SAY “STOP” TO END' : LABEL[visual];

  // At rest the line goes once there is something to read below the globe.
  const quiet = said && visual === 'idle' && !deaf;
  return (
    <div className={`core core--${visual}`}>
      <button className="core__touch" onClick={onPress ?? (() => send({ type: 'voice.listen' }))} disabled={conn !== 'online'} aria-label={`Talk to ${name}`}
        title={small ? 'Click to talk or to stop. Double-click to open. Drag to move.' : 'Click to talk or to stop'}>
        <canvas ref={canvasRef} className="core__canvas" aria-hidden="true" />
      </button>
      <div className="core__readout" role="status" aria-live="polite">
        {!quiet && word && <span className={`core__label${deaf ? ' core__label--deaf' : ''}`}>{word}</span>}
        {visual === 'acting' && detail && <span className="core__detail">{detail}</span>}
      </div>
    </div>
  );
}
