// The voice orb: a glowing shape drawn on a <canvas>, about 60 times a second.
//
// It shows the call's state at a glance:
//   idle       slow breathing, teal
//   listening  follows YOUR voice, cyan
//   thinking   swirls, with sparks circling it, violet
//   speaking   follows the BOT's voice, pink
// The "voice" comes from the browser's AnalyserNode: a loudness level (0 to 1) and the
// strength of each pitch band, which becomes the ring of bars around the orb.
//
// Everything eases toward its target a little each frame, so changes are smooth.

const PALETTE = {
  idle: [[94, 234, 212], [59, 130, 246]],
  connecting: [[148, 163, 184], [100, 116, 139]],
  listening: [[34, 211, 238], [14, 165, 233]],
  thinking: [[167, 139, 250], [99, 102, 241]],
  speaking: [[244, 114, 182], [168, 85, 247]],
};

const TAU = Math.PI * 2;
const rgba = (c, a) => `rgba(${c[0] | 0},${c[1] | 0},${c[2] | 0},${a})`;

export class Orb {
  constructor(canvas) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.state = "idle";
    this.level = 0;          // how loud, smoothed (0 to 1)
    this.targetLevel = 0;
    this.bands = null;       // strength of each pitch band (0 to 255), or null
    this.think = 0;          // 0 to 1: how much of the "thinking" look to show
    this.spin = 0;
    this.time = 0;
    this.colors = PALETTE.idle.map((c) => [...c]);
    this.still = matchMedia("(prefers-reduced-motion: reduce)").matches;
    new ResizeObserver(() => this.resize()).observe(canvas);
    this.resize();
    requestAnimationFrame((now) => this.frame(now));
  }

  setState(state) { this.state = state; }

  setSound(level, bands) {
    this.targetLevel = Math.min(1, level);
    this.bands = bands;
  }

  resize() {
    const box = this.canvas.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;  // sharp on high-resolution screens
    this.canvas.width = Math.max(1, box.width * dpr);
    this.canvas.height = Math.max(1, box.height * dpr);
    this.w = box.width;
    this.h = box.height;
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }

  frame(now) {
    const dt = Math.min(0.05, (now - (this.last ?? now)) / 1000);
    this.last = now;
    this.time += this.still ? 0 : dt;

    // Ease toward the targets: rise fast (feels responsive), fall slowly (feels calm).
    const rising = this.targetLevel > this.level;
    this.level += (this.targetLevel - this.level) * (rising ? 0.35 : 0.08);
    this.think += ((this.state === "thinking" ? 1 : 0) - this.think) * 0.06;
    const goal = PALETTE[this.state] ?? PALETTE.idle;
    this.colors.forEach((c, i) => c.forEach((v, k) => { c[k] = v + (goal[i][k] - v) * 0.06; }));
    this.spin += this.still ? 0 : dt * (0.3 + this.think * 2.4);

    this.draw();
    requestAnimationFrame((next) => this.frame(next));
  }

  draw() {
    const { ctx, w, h, level, think } = this;
    const [a, b] = this.colors;
    const cx = w / 2, cy = h / 2;
    const R = Math.min(w, h) * 0.25;
    const t = this.time;
    ctx.clearRect(0, 0, w, h);

    // 1. A soft halo behind everything, brighter when there's sound.
    const halo = ctx.createRadialGradient(cx, cy, R * 0.3, cx, cy, R * 2.3);
    halo.addColorStop(0, rgba(a, 0.28 + level * 0.3));
    halo.addColorStop(1, rgba(b, 0));
    ctx.fillStyle = halo;
    ctx.fillRect(0, 0, w, h);

    // 2. A ring of bars, one per pitch band (low pitches at the top, mirrored left/right).
    if (this.bands && level > 0.02) {
      const n = 96;
      ctx.lineCap = "round";
      ctx.lineWidth = Math.max(1.5, R * 0.018);
      for (let i = 0; i < n; i++) {
        const mirrored = i < n / 2 ? i : n - i;
        const band = this.bands[2 + Math.floor(mirrored * 1.4)] / 255;
        const angle = (i / n) * TAU - Math.PI / 2;
        const inner = R * 1.24;
        const length = R * (0.04 + band * band * 0.7 * Math.min(1, level * 2.5));
        ctx.strokeStyle = rgba(i % 2 ? a : b, 0.25 + band * 0.75);
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(angle) * inner, cy + Math.sin(angle) * inner);
        ctx.lineTo(cx + Math.cos(angle) * (inner + length), cy + Math.sin(angle) * (inner + length));
        ctx.stroke();
      }
    }

    // 3. Two thin dashed rings, turning slowly (fast while thinking).
    for (const [size, direction, dash, alpha] of [[1.14, 1, [3, 9], 0.4], [1.55, -0.6, [1, 15], 0.28]]) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(this.spin * direction);
      ctx.setLineDash(dash);
      ctx.lineWidth = 1.2;
      ctx.strokeStyle = rgba(a, alpha);
      ctx.beginPath();
      ctx.arc(0, 0, R * size, 0, TAU);
      ctx.stroke();
      ctx.restore();
    }
    ctx.setLineDash([]);

    // 4. Thinking: sparks circling the orb, each leaving a short fading trail.
    if (think > 0.01) {
      for (let i = 0; i < 12; i++) {
        const base = this.spin * (1 + (i % 3) * 0.15) + (i / 12) * TAU;
        const radius = R * (1.32 + 0.07 * Math.sin(t * 3 + i));
        for (let tail = 0; tail < 6; tail++) {
          const angle = base - tail * 0.06;
          ctx.fillStyle = rgba(i % 2 ? a : b, think * (1 - tail / 6) * 0.9);
          ctx.beginPath();
          ctx.arc(cx + Math.cos(angle) * radius, cy + Math.sin(angle) * radius,
                  (2.6 - tail * 0.35) * (R / 110), 0, TAU);
          ctx.fill();
        }
      }
    }

    // 5. The orb: three wobbling layers blended together ("screen" makes overlaps glow
    //    without washing out to white). Each layer's edge is a circle pushed in and out
    //    by a few sine waves.
    ctx.globalCompositeOperation = "screen";
    for (let layer = 0; layer < 3; layer++) {
      const wobble = 0.03 + level * (0.16 + layer * 0.05) + think * 0.05;
      const phase = layer * 2.1;
      ctx.beginPath();
      for (let i = 0; i <= 140; i++) {
        const th = (i / 140) * TAU;
        const wave = Math.sin(3 * th + t * 1.4 + phase) * 0.5
                   + Math.sin(5 * th - t * 1.9 + phase * 1.3) * 0.3
                   + Math.sin(2 * th + t * 0.7 - phase) * 0.2;
        const r = R * (0.93 + 0.025 * Math.sin(t * 1.3) + wobble * wave) * (1 - layer * 0.07);
        const x = cx + Math.cos(th) * r, y = cy + Math.sin(th) * r;
        if (i) ctx.lineTo(x, y); else ctx.moveTo(x, y);
      }
      ctx.closePath();
      const fill = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.4, R * 0.05, cx, cy, R * 1.15);
      const inner = layer === 1 ? b : a, outer = layer === 1 ? a : b;
      fill.addColorStop(0, rgba(layer ? inner : [235, 245, 255], layer ? 0.5 : 0.55));
      fill.addColorStop(0.45, rgba(inner, 0.55));
      fill.addColorStop(1, rgba(outer, 0.35));
      ctx.fillStyle = fill;
      ctx.shadowColor = rgba(a, 0.8);
      ctx.shadowBlur = 20 + level * 50;
      ctx.fill();
    }
    ctx.globalCompositeOperation = "source-over";
    ctx.shadowBlur = 0;

    // 6. A small glassy highlight, top left.
    const shine = ctx.createRadialGradient(cx - R * 0.35, cy - R * 0.42, 0, cx - R * 0.35, cy - R * 0.42, R * 0.45);
    shine.addColorStop(0, "rgba(255,255,255,0.35)");
    shine.addColorStop(1, "rgba(255,255,255,0)");
    ctx.fillStyle = shine;
    ctx.beginPath();
    ctx.arc(cx - R * 0.35, cy - R * 0.42, R * 0.45, 0, TAU);
    ctx.fill();
  }
}
