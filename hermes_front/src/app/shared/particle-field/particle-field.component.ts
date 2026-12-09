import {
  ChangeDetectionStrategy,
  Component,
  DestroyRef,
  ElementRef,
  afterNextRender,
  inject,
  viewChild,
} from '@angular/core';

interface Dot {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
}

const LINK_PX = 130;
const SPEED = 0.22; // px per 60 Hz frame
const AREA_PER_DOT = 16000;
const MAX_DOTS = 90;

/** Decorative particle network filling its positioned parent. */
@Component({
  selector: 'app-particle-field',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<canvas #canvas aria-hidden="true"></canvas>`,
  styles: `
    :host {
      position: absolute;
      inset: 0;
      display: block;
      overflow: hidden;
      pointer-events: none;
    }
    canvas {
      display: block;
      width: 100%;
      height: 100%;
    }
  `,
})
export class ParticleFieldComponent {
  private readonly canvas = viewChild.required<ElementRef<HTMLCanvasElement>>('canvas');

  constructor() {
    const destroyRef = inject(DestroyRef);
    afterNextRender(() => destroyRef.onDestroy(animate(this.canvas().nativeElement)));
  }
}

/** Starts the animation; returns the cleanup. Static frame under prefers-reduced-motion, paused while the tab is hidden. */
function animate(canvas: HTMLCanvasElement): () => void {
  const ctx = canvas.getContext('2d');
  if (!ctx) return () => undefined;
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)');
  let w = 0;
  let h = 0;
  let frame = 0;
  let last = 0;
  let dots: Dot[] = [];

  const spawn = (): Dot => ({
    x: Math.random() * w,
    y: Math.random() * h,
    vx: (Math.random() - 0.5) * 2 * SPEED,
    vy: (Math.random() - 0.5) * 2 * SPEED,
    r: 0.8 + Math.random() * 1.4,
  });

  const draw = () => {
    ctx.clearRect(0, 0, w, h);
    ctx.lineWidth = 0.8;
    for (let i = 0; i < dots.length; i++) {
      for (let j = i + 1; j < dots.length; j++) {
        const dx = dots[i].x - dots[j].x;
        const dy = dots[i].y - dots[j].y;
        const d = Math.hypot(dx, dy);
        if (d < LINK_PX) {
          ctx.strokeStyle = `rgba(91, 33, 136, ${(1 - d / LINK_PX) * 0.16})`;
          ctx.beginPath();
          ctx.moveTo(dots[i].x, dots[i].y);
          ctx.lineTo(dots[j].x, dots[j].y);
          ctx.stroke();
        }
      }
    }
    ctx.fillStyle = 'rgba(70, 30, 120, 0.42)';
    for (const p of dots) {
      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r, 0, Math.PI * 2);
      ctx.fill();
    }
  };

  const resize = () => {
    const prevW = w || 1;
    const prevH = h || 1;
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = canvas.clientWidth;
    h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr);
    canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    for (const p of dots) {
      p.x *= w / prevW;
      p.y *= h / prevH;
    }
    const n = Math.min(MAX_DOTS, Math.round((w * h) / AREA_PER_DOT));
    dots = dots.slice(0, n);
    while (dots.length < n) dots.push(spawn());
    draw();
  };

  const step = (t: number) => {
    const k = last ? Math.min(t - last, 50) / 16.7 : 1; // frame-rate independent, no jump after a stall
    last = t;
    for (const p of dots) {
      p.x += p.vx * k;
      p.y += p.vy * k;
      if (p.x < 0) p.vx = Math.abs(p.vx);
      else if (p.x > w) p.vx = -Math.abs(p.vx);
      if (p.y < 0) p.vy = Math.abs(p.vy);
      else if (p.y > h) p.vy = -Math.abs(p.vy);
    }
    draw();
    frame = requestAnimationFrame(step);
  };

  const sync = () => {
    cancelAnimationFrame(frame);
    frame = 0;
    last = 0;
    if (!document.hidden && !reduced.matches) frame = requestAnimationFrame(step);
  };

  resize();
  sync();
  window.addEventListener('resize', resize);
  document.addEventListener('visibilitychange', sync);
  reduced.addEventListener('change', sync);
  return () => {
    cancelAnimationFrame(frame);
    window.removeEventListener('resize', resize);
    document.removeEventListener('visibilitychange', sync);
    reduced.removeEventListener('change', sync);
  };
}
