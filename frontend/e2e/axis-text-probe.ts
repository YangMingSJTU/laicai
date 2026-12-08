import type { ReadingWindow } from './long-history-probe';

export type AxisTextRect = {
  left: number;
  top: number;
  right: number;
  bottom: number;
  width: number;
  height: number;
};
export type AxisTextDraw = {
  seq: number;
  epoch: number;
  at: number;
  text: string;
  reading: ReadingWindow;
  font: string;
  align: CanvasTextAlign;
  baseline: CanvasTextBaseline;
  direction: CanvasDirection;
  fill_style: string;
  global_alpha: number;
  x: number;
  y: number;
  max_width: number | null;
  canvas_width: number;
  canvas_height: number;
  css_width: number;
  css_height: number;
  matrix: number[];
  metrics: { left: number; right: number; ascent: number; descent: number; width: number };
  backing_bounds: AxisTextRect | null;
  rejection: string | null;
};
export type AxisTextSnapshot = {
  canvas_id: string;
  seq: number;
  epoch: number;
  frame: {
    seq: number;
    epoch: number;
    at: number;
    complete: boolean;
    arguments: number[];
    matrix: number[];
    width: number;
    height: number;
    css_width: number;
    css_height: number;
    cleared_pixels: number;
    alpha_nonzero: number | null;
    reading: ReadingWindow;
  } | null;
  overflow: number;
  observation_errors: number;
  draws: AxisTextDraw[];
  inputs: { type: string; trusted: boolean; key: string | null; label: string; at: number }[];
};
export type AxisTextProbe = {
  snapshot(canvas: HTMLCanvasElement): AxisTextSnapshot;
  quiet(canvas: HTMLCanvasElement): Promise<{ milliseconds: number; frames: number }>;
  restore(): void;
};
export type AxisTextWindow = typeof window & { __axisText: AxisTextProbe };

/** Geometry-only instrumentation. Never installed in the 160 interaction samples. */
export function installAxisTextProbe() {
  const originalFillText = CanvasRenderingContext2D.prototype.fillText;
  const originalClearRect = CanvasRenderingContext2D.prototype.clearRect;
  const originalGetImageData = CanvasRenderingContext2D.prototype.getImageData;
  const originalMeasureText = CanvasRenderingContext2D.prototype.measureText;
  const originalGetTransform = CanvasRenderingContext2D.prototype.getTransform;
  const states = new WeakMap<
    HTMLCanvasElement,
    Omit<AxisTextSnapshot, 'inputs' | 'observation_errors'>
  >();
  let observationErrors = 0;
  const inputs: AxisTextSnapshot['inputs'] = [];
  const observeInput = (event: Event) => {
    try {
      if (!(event.target instanceof Element)) return;
      const control = event.target.closest('.chart-window button, .chart-window input');
      if (!control) return;
      inputs.push({
        type: event.type,
        trusted: event.isTrusted,
        key: event instanceof KeyboardEvent ? event.key : null,
        label: control.getAttribute('aria-label') ?? control.textContent ?? '',
        at: performance.now(),
      });
      if (inputs.length > 128) inputs.shift();
    } catch {
      observationErrors++;
    }
  };
  const inputTypes = ['pointerdown', 'keydown', 'input', 'click'];
  for (const type of inputTypes)
    window.addEventListener(type, observeInput, { capture: true, passive: true });
  let counter = 0;
  const state = (canvas: HTMLCanvasElement) => {
    let value = states.get(canvas);
    if (!value) {
      value = {
        canvas_id: `axis-canvas-${++counter}`,
        seq: 0,
        epoch: 0,
        frame: null,
        overflow: 0,
        draws: [],
      };
      states.set(canvas, value);
    }
    return value;
  };
  const reading = (): ReadingWindow => {
    const group = document.querySelector('.chart-window');
    const dates = group?.querySelectorAll('.chart-window-heading p time');
    const counts = group
      ?.querySelector('.chart-window-heading p small')
      ?.textContent?.match(/(\d+)\s*\/\s*(\d+)/);
    return {
      start: dates?.[0]?.getAttribute('datetime') ?? '',
      end: dates?.[1]?.getAttribute('datetime') ?? '',
      count: Number(counts?.[1]),
      total: Number(counts?.[2]),
      mode:
        group?.querySelector('.chart-price-scale [aria-pressed="true"]')?.textContent === '价格指数'
          ? 'index'
          : 'price',
    };
  };
  const observedFillText: CanvasRenderingContext2D['fillText'] = function (
    this: CanvasRenderingContext2D,
    ...args: Parameters<CanvasRenderingContext2D['fillText']>
  ) {
    // Preserve the native call, return and exception before collecting evidence.
    const result = Reflect.apply(originalFillText, this, args);
    try {
      if (!this.canvas.closest('.price-chart')) return result;
      const [text, x, y, maxWidth] = args;
      const measured = Reflect.apply(originalMeasureText, this, [text]) as TextMetrics;
      const transform = Reflect.apply(originalGetTransform, this, []) as DOMMatrix;
      const matrix = [transform.a, transform.b, transform.c, transform.d, transform.e, transform.f];
      const metrics = {
        left: measured.actualBoundingBoxLeft,
        right: measured.actualBoundingBoxRight,
        ascent: measured.actualBoundingBoxAscent,
        descent: measured.actualBoundingBoxDescent,
        width: measured.width,
      };
      let rejection =
        maxWidth !== undefined
          ? 'MAX_WIDTH_NOT_SUPPORTED'
          : ![x, y, ...matrix, ...Object.values(metrics)].every(Number.isFinite)
            ? 'INVALID_NATIVE_METRICS'
            : null;
      let bounds: AxisTextRect | null = null;
      if (!rejection) {
        const points = [
          [x - metrics.left, y - metrics.ascent],
          [x + metrics.right, y - metrics.ascent],
          [x - metrics.left, y + metrics.descent],
          [x + metrics.right, y + metrics.descent],
        ].map(([px, py]) => ({
          x: transform.a * px + transform.c * py + transform.e,
          y: transform.b * px + transform.d * py + transform.f,
        }));
        const left = Math.min(...points.map((point) => point.x));
        const right = Math.max(...points.map((point) => point.x));
        const top = Math.min(...points.map((point) => point.y));
        const bottom = Math.max(...points.map((point) => point.y));
        bounds = { left, right, top, bottom, width: right - left, height: bottom - top };
        if (
          !points.every((point) => Number.isFinite(point.x) && Number.isFinite(point.y)) ||
          !Object.values(bounds).every(Number.isFinite)
        ) {
          rejection = 'NONFINITE_TRANSFORMED_BOUNDS';
          bounds = null;
        } else if (bounds.width <= 0 || bounds.height <= 0) {
          rejection = 'EMPTY_NATIVE_GLYPH';
          bounds = null;
        }
      }
      const value = state(this.canvas);
      const css = this.canvas.getBoundingClientRect();
      value.draws.push({
        seq: ++value.seq,
        epoch: value.epoch,
        at: performance.now(),
        text,
        reading: reading(),
        font: this.font,
        align: this.textAlign,
        baseline: this.textBaseline,
        direction: this.direction,
        fill_style: String(this.fillStyle),
        global_alpha: this.globalAlpha,
        x,
        y,
        max_width: maxWidth ?? null,
        canvas_width: this.canvas.width,
        canvas_height: this.canvas.height,
        css_width: css.width,
        css_height: css.height,
        matrix,
        metrics,
        backing_bounds: bounds,
        rejection,
      });
      if (value.draws.length > 4096) {
        value.draws.shift();
        value.overflow++;
      }
    } catch {
      // A QA observation failure must not replace a successful native return.
      // It remains globally visible, including after a renderer is replaced.
      observationErrors++;
    }
    return result;
  };
  const observedClearRect: CanvasRenderingContext2D['clearRect'] = function (
    this: CanvasRenderingContext2D,
    ...args: Parameters<CanvasRenderingContext2D['clearRect']>
  ) {
    const result = Reflect.apply(originalClearRect, this, args);
    try {
      if (!this.canvas.closest('.price-chart')) return result;
      const value = state(this.canvas);
      value.seq++;
      value.epoch++;
      value.draws = [];
      value.frame = null;
      const transform = Reflect.apply(originalGetTransform, this, []) as DOMMatrix;
      const matrix = [transform.a, transform.b, transform.c, transform.d, transform.e, transform.f];
      const [x, y, width, height] = args;
      const xs = [transform.a * x + transform.e, transform.a * (x + width) + transform.e];
      const ys = [transform.d * y + transform.f, transform.d * (y + height) + transform.f];
      const canvas = this.canvas;
      const rect = canvas.getBoundingClientRect();
      const full =
        [x, y, width, height, ...matrix, ...xs, ...ys, rect.width, rect.height].every(
          Number.isFinite,
        ) &&
        transform.b === 0 &&
        transform.c === 0 &&
        canvas.width > 0 &&
        canvas.height > 0 &&
        rect.width > 0 &&
        rect.height > 0 &&
        Math.min(...xs) <= 0 &&
        Math.max(...xs) >= canvas.width &&
        Math.min(...ys) <= 0 &&
        Math.max(...ys) >= canvas.height;
      let alphaNonzero: number | null = null;
      let clearedPixels = 0;
      if (full) {
        const pixels = Reflect.apply(originalGetImageData, this, [
          0,
          0,
          canvas.width,
          canvas.height,
        ]) as ImageData;
        clearedPixels = pixels.data.length / 4;
        alphaNonzero = 0;
        for (let i = 3; i < pixels.data.length; i += 4) if (pixels.data[i] !== 0) alphaNonzero++;
      }
      value.frame = {
        seq: value.seq,
        epoch: value.epoch,
        at: performance.now(),
        complete: full && clearedPixels === canvas.width * canvas.height && alphaNonzero === 0,
        arguments: [...args],
        matrix,
        width: canvas.width,
        height: canvas.height,
        css_width: rect.width,
        css_height: rect.height,
        cleared_pixels: clearedPixels,
        alpha_nonzero: alphaNonzero,
        reading: reading(),
      };
    } catch {
      observationErrors++;
    }
    return result;
  };
  CanvasRenderingContext2D.prototype.fillText = observedFillText;
  CanvasRenderingContext2D.prototype.clearRect = observedClearRect;
  (window as AxisTextWindow).__axisText = {
    snapshot(canvas) {
      return structuredClone({ ...state(canvas), inputs, observation_errors: observationErrors });
    },
    quiet(canvas) {
      const started = performance.now();
      let previous = state(canvas).seq;
      let stable = 0;
      let frames = 0;
      return new Promise((resolve, reject) => {
        const tick = () => {
          frames++;
          const next = state(canvas).seq;
          stable = next === previous ? stable + 1 : 0;
          previous = next;
          if (stable >= 3) resolve({ milliseconds: performance.now() - started, frames });
          else if (performance.now() - started > 6000)
            reject(new Error('NATIVE_AXIS_TEXT_DID_NOT_QUIET'));
          else requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      });
    },
    restore() {
      for (const type of inputTypes) window.removeEventListener(type, observeInput, true);
      if (CanvasRenderingContext2D.prototype.fillText === observedFillText)
        CanvasRenderingContext2D.prototype.fillText = originalFillText;
      if (CanvasRenderingContext2D.prototype.clearRect === observedClearRect)
        CanvasRenderingContext2D.prototype.clearRect = originalClearRect;
    },
  };
}
