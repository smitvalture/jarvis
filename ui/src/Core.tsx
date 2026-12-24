import { useEffect, useRef } from 'react';
import type { AgentState } from './protocol';
import { useHud } from './store';

type Visual = AgentState | 'listening' | 'offline';

const LABEL: Record<Visual, string> = {
  idle: 'STANDING BY', listening: 'LISTENING', thinking: 'THINKING', acting: 'EXECUTING',
  awaiting_approval: 'AWAITING APPROVAL', error: 'FAULT', offline: 'CORE OFFLINE',
};

// Motion profile per state: rotation speed, cloud radius, turbulence, brightness.
const PROFILE: Record<Visual, { spin: number; radius: number; turb: number; glow: number }> = {
  idle: { spin: 0.14, radius: 0.86, turb: 0.025, glow: 0.92 },
  listening: { spin: 0.34, radius: 0.98, turb: 0.05, glow: 1.0 },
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
  const n = parseInt(hex.replace('#', ''), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
const fmtRate = (kbps: number) => (kbps >= 1000 ? `${(kbps / 1000).toFixed(1)}M` : `${Math.round(kbps)}k`);

/** The Core: a rotating particle sphere inside instrument rings. Motion encodes agent state; the ring
 *  markers and arcs show live CPU, memory, GPU and network readings. Nothing here is decorative data. */
export function Core({ listening, compact }: { listening: boolean; compact: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const agent = useHud((s) => s.agent);
  const conn = useHud((s) => s.conn);
  const detail = useHud((s) => s.agentDetail);
  const hearing = useHud((s) => s.voice.active);
  const visual: Visual = conn !== 'online' ? 'offline' : hearing ? 'listening' : agent; // only when the microphone is really used
  const live = useRef({
    visual, cpu: 0, ram: 0, gpu: 0, net: 0, hasGpu: false, pulse: 0, pulseAt: 0, hearing: false, voice: 0,
    mood: 'neutral', intensity: 1, pose: 'idle', human: false, morphMs: 1500, count: POINTS, speed: 1,
    primary: null as [number, number, number] | null, secondary: null as [number, number, number] | null,
  });
  live.current.visual = visual;

  useEffect(() => useHud.subscribe((s) => {
    const t = s.telemetry;
    live.current.cpu = t?.cpu_percent ?? 0;
    live.current.ram = t?.ram_percent ?? 0;
    live.current.gpu = t?.gpu?.percent ?? 0;
    live.current.hasGpu = !!t?.gpu;
    live.current.net = (t?.net_down_kbps ?? 0) + (t?.net_up_kbps ?? 0);
    if (s.pulse !== live.current.pulse) { live.current.pulse = s.pulse; live.current.pulseAt = performance.now(); }
    live.current.hearing = s.voice.active;
    live.current.voice = s.voice.active ? s.voice.level : 0;
    const a = s.avatar;
    live.current.mood = a?.mood ?? 'neutral';
    live.current.intensity = a?.mood_intensity ?? 1;
    live.current.pose = a?.pose ?? 'idle';
    live.current.human = a?.form === 'human';
    live.current.morphMs = a?.transition_ms ?? 1500;
    live.current.count = Math.max(600, Math.min(MAX_POINTS, Math.round(a?.particles ?? POINTS)));
    live.current.speed = Math.max(0.1, Math.min(5, a?.animation_speed ?? 1));
    const custom = !!a?.custom_colors && /^#[0-9a-f]{6}$/i.test(a.colorway.primary) && /^#[0-9a-f]{6}$/i.test(a.colorway.secondary);
    live.current.primary = custom && a ? hexToRgb(a.colorway.primary) : null;
    live.current.secondary = custom && a ? hexToRgb(a.colorway.secondary) : null;
  }), []);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
    const col = {
      ion: hexToRgb(css('--ion')), bright: hexToRgb(css('--ion-bright')), amber: hexToRgb(css('--amber')),
      danger: hexToRgb(css('--danger')), ok: hexToRgb(css('--ok')), faint: hexToRgb(css('--text-faint')),
      line: css('--line-strong'), text: css('--text-dim'),
    };
    const cloud = buildCloud();
    const figure = buildFigure();
    let morph = 0; // 0 = sphere, 1 = human figure
    let arm = 0; // right-arm angle for the current gesture, eased
    const cur = { ...PROFILE.idle };
    const shown = { cpu: 0, ram: 0, gpu: 0 };
    let voice = 0; // smoothed microphone level while a spoken request is being heard
    let flare = 0; // 0..1 glow boost that snaps on when the name is heard and eases off afterwards
    let angle = 0;
    let ringA = 0;
    let ringB = 0;
    let last = performance.now();
    let raf = 0;
    let intro = 0.35; // assembly animation on mount; never starts from nothing, so a stalled frame still shows the Core

    const draw = (now: number) => {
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
      const resting = v === 'idle' || v === 'listening';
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
      if (!still) { angle += cur.spin * dt * pace; ringA += (0.1 + cur.spin * 0.25) * dt * pace; ringB -= (0.06 + cur.spin * 0.18) * dt * pace; }
      shown.cpu += (live.current.cpu - shown.cpu) * Math.min(dt * 4, 1);
      shown.ram += (live.current.ram - shown.ram) * Math.min(dt * 4, 1);
      shown.gpu += (live.current.gpu - shown.gpu) * Math.min(dt * 4, 1);

      voice += (live.current.voice - voice) * Math.min(dt * 14, 1);
      flare += ((live.current.hearing ? 1 : 0) - flare) * Math.min(dt * (live.current.hearing ? 12 : 3), 1);
      const c = size / 2;
      const R = size * 0.5 - 30; // leave room for marker labels
      const tone = mood.tone && weight > 0.3 ? col[mood.tone] : null;
      const rgb = v === 'awaiting_approval' ? col.amber : v === 'error' ? col.danger : v === 'offline' ? col.faint : tone ?? (resting || v === 'thinking' || v === 'acting' ? live.current.primary : null) ?? col.ion;
      const hot = v === 'awaiting_approval' ? col.amber : v === 'error' ? col.danger : tone ?? (v !== 'offline' ? live.current.secondary : null) ?? col.bright;
      const stroke = (a: number, cc = rgb) => `rgba(${cc[0]},${cc[1]},${cc[2]},${a})`;
      const t = now / 1000;

      // ---- core glow -----------------------------------------------------------------------
      const talk = resting && live.current.mood === 'speaking' && !still ? 0.05 * weight * Math.abs(Math.sin(now / 1000 * 7)) : 0;
      const sphereR = R * 0.7 * cur.radius * ease * (1 + 0.1 * flare + 0.16 * voice + talk);
      const breathe = still ? 0.5 : 0.5 + 0.5 * Math.sin(t * (v === 'idle' ? 0.8 : 2.4));
      const glow = ctx.createRadialGradient(c, c, 0, c, c, sphereR * 1.5);
      const boost = 1 + 0.9 * flare + 0.8 * voice; // the sphere visibly brightens the instant the name is heard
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
      for (let i = 0; i < count; i++) {
        const wob = 1 + cur.turb * Math.sin(t * 3.1 + cloud.phase[i]) + (v === 'listening' ? 0.05 * Math.sin(t * 6 - cloud.r[i] * 9) : 0);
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
        const s = (0.9 + depth * 1.5) * (inner > 0.5 ? 1.3 : 1) * (star ? 2.1 : 1);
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

      // ---- rings ---------------------------------------------------------------------------
      const rInner = R * 0.74;
      const rDots = R * 0.86;
      const rOuter = R * 0.96;
      ctx.lineCap = 'butt';
      // thin full ring
      ctx.strokeStyle = stroke(0.35);
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.arc(c, c, rInner, 0, TAU * ease);
      ctx.stroke();
      // heavy rotating arcs
      ctx.lineWidth = 3;
      ctx.strokeStyle = stroke(0.95);
      const arcs = v === 'error' ? [[0.2, 0.7], [2.4, 0.5], [4.3, 0.8]] : [[0, 1.9], [Math.PI * 0.95, 1.2]];
      for (const [start, len] of arcs) {
        ctx.beginPath();
        ctx.arc(c, c, rInner + 5, ringA + start, ringA + start + len * ease);
        ctx.stroke();
      }
      ctx.lineWidth = 1.5;
      ctx.strokeStyle = stroke(0.6);
      ctx.beginPath();
      ctx.arc(c, c, rInner - 6, ringB + 1.2, ringB + 1.2 + 2.6 * ease);
      ctx.stroke();
      // dotted ring
      ctx.fillStyle = stroke(0.75, hot);
      const dots = 96;
      for (let i = 0; i < dots * ease; i++) {
        const a = ringB * 0.6 + (i / dots) * TAU;
        const big = i % 8 === 0;
        ctx.beginPath();
        ctx.arc(c + Math.cos(a) * rDots, c + Math.sin(a) * rDots, big ? 1.6 : 0.9, 0, TAU);
        ctx.fill();
      }
      // tick ring
      for (let i = 0; i < 120; i++) {
        const a = (i / 120) * TAU - Math.PI / 2;
        const major = i % 10 === 0;
        ctx.strokeStyle = stroke(major ? 0.9 : 0.3);
        ctx.lineWidth = major ? 1.5 : 1;
        const len = (major ? 9 : 4) * ease;
        ctx.beginPath();
        ctx.moveTo(c + Math.cos(a) * rOuter, c + Math.sin(a) * rOuter);
        ctx.lineTo(c + Math.cos(a) * (rOuter + len), c + Math.sin(a) * (rOuter + len));
        ctx.stroke();
      }

      // ---- live load arcs on the outer ring (CPU left, memory right) ------------------------
      const loadArc = (value: number, from: number, dir: 1 | -1) => {
        const span = Math.PI * 0.42;
        ctx.lineWidth = 4;
        ctx.strokeStyle = stroke(0.16);
        ctx.beginPath();
        ctx.arc(c, c, rOuter - 7, from, from + dir * span, dir < 0);
        ctx.stroke();
        const high = value >= 85;
        ctx.strokeStyle = high ? stroke(1, col.amber) : stroke(1, hot);
        ctx.beginPath();
        ctx.arc(c, c, rOuter - 7, from, from + dir * span * Math.max(0.01, (value / 100) * ease), dir < 0);
        ctx.stroke();
      };
      loadArc(shown.cpu, Math.PI * 0.79, 1);
      loadArc(shown.ram, Math.PI * 0.21, -1);

      // ---- ring markers with live readings --------------------------------------------------
      ctx.font = `500 ${size < 300 ? 9 : 10}px "JetBrains Mono", monospace`;
      ctx.textBaseline = 'middle';
      const marker = (a: number, label: string, value: string, warn: boolean) => {
        const x1 = c + Math.cos(a) * (rOuter + 12);
        const y1 = c + Math.sin(a) * (rOuter + 12);
        const right = Math.cos(a) >= 0;
        ctx.fillStyle = warn ? stroke(1, col.amber) : stroke(1, hot);
        ctx.fillRect(x1 - 3, y1 - 3, 6, 6);
        ctx.globalAlpha = ease;
        ctx.textAlign = right ? 'left' : 'right';
        ctx.fillStyle = col.text;
        ctx.fillText(label, x1 + (right ? 9 : -9), y1 - 6);
        ctx.fillStyle = warn ? stroke(1, col.amber) : '#ffffff';
        ctx.fillText(value, x1 + (right ? 9 : -9), y1 + 6);
        ctx.globalAlpha = 1;
      };
      if (size >= 240) {
        marker(Math.PI * 1.13, 'CPU', `${Math.round(shown.cpu)}%`, shown.cpu >= 85);
        marker(Math.PI * 1.87, 'MEM', `${Math.round(shown.ram)}%`, shown.ram >= 85);
        marker(Math.PI * 0.87, 'GPU', live.current.hasGpu ? `${Math.round(shown.gpu)}%` : 'N/A', shown.gpu >= 85);
        marker(Math.PI * 0.13, 'NET', fmtRate(live.current.net), false);
      }

      // ---- voice ring: bars around the sphere that follow the speaker's voice ----------------------
      if (flare > 0.02) {
        const bars = 64;
        const base = sphereR * 1.12;
        ctx.lineCap = 'round';
        ctx.lineWidth = Math.max(2, size / 150);
        for (let i = 0; i < bars; i++) {
          const a = (i / bars) * TAU - Math.PI / 2;
          // Each bar has its own rhythm so the ring looks like sound, scaled by the real level.
          const wave = 0.35 + 0.65 * Math.abs(Math.sin(t * (5 + (i % 7)) + i * 1.7));
          const len = (3 + (R * 0.2) * voice * wave + 2 * Math.sin(t * 2 + i)) * flare;
          ctx.strokeStyle = stroke(Math.min(1, 0.35 + 0.65 * voice) * flare, hot);
          ctx.beginPath();
          ctx.moveTo(c + Math.cos(a) * base, c + Math.sin(a) * base);
          ctx.lineTo(c + Math.cos(a) * (base + Math.max(1, len)), c + Math.sin(a) * (base + Math.max(1, len)));
          ctx.stroke();
        }
        ctx.lineCap = 'butt';
      }

      // ---- state effects -------------------------------------------------------------------
      if (v === 'awaiting_approval' && !still) {
        const a = (t * 1.6) % TAU;
        ctx.strokeStyle = stroke(1, col.amber);
        ctx.lineWidth = 3;
        ctx.beginPath();
        ctx.arc(c, c, rDots, a, a + 0.9);
        ctx.stroke();
      }
      if (v === 'thinking' && !still) {
        for (let i = 0; i < 3; i++) {
          const a = t * (1.4 + i * 0.5) + i * 2.1;
          ctx.strokeStyle = stroke(0.8, hot);
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(c, c, sphereR * (1.08 + i * 0.07), a, a + 0.7);
          ctx.stroke();
        }
      }
      const age = (now - live.current.pulseAt) / 800;
      if (live.current.pulseAt && age < 1 && !still) {
        ctx.strokeStyle = stroke(1 - age, col.ok);
        ctx.lineWidth = 2.5;
        ctx.beginPath();
        ctx.arc(c, c, sphereR * 0.4 + (rOuter - sphereR * 0.4) * (1 - Math.pow(1 - age, 3)), 0, TAU);
        ctx.stroke();
      }
      raf = requestAnimationFrame(draw);
    };

    // Restart on focus/visibility as a second line of defence, and so `dt` does not jump after a pause.
    const resume = () => { cancelAnimationFrame(raf); last = performance.now(); raf = requestAnimationFrame(draw); };
    window.addEventListener('focus', resume);
    document.addEventListener('visibilitychange', resume);
    raf = requestAnimationFrame(draw);
    return () => { cancelAnimationFrame(raf); document.removeEventListener('visibilitychange', resume); window.removeEventListener('focus', resume); };
  }, []);

  return (
    <div className={`core core--${visual}${compact && !hearing ? ' core--compact' : ''}${hearing ? ' core--hearing' : ''}`}>
      <canvas ref={canvasRef} className="core__canvas" aria-hidden="true" />
      <div className="core__readout" role="status" aria-live="polite">
        <span className="core__label">{visual === 'idle' && listening ? 'READY' : LABEL[visual]}</span>
        {(visual === 'acting' || visual === 'awaiting_approval') && detail && <span className="core__detail">{detail}</span>}
      </div>
    </div>
  );
}
