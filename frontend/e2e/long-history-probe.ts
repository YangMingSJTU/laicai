export type ReadingWindow = {
  start: string;
  end: string;
  count: number;
  total: number;
  mode: 'price' | 'index';
};
export const LONG_HISTORY_STROKE_COLORS = {
  // Installed ECharts states.js -> zrender liftColor: exact opaque colors only.
  price: [
    '#346df1',
    'rgb(52,109,241)',
    'rgba(52,109,241,1)',
    '#3977ff',
    'rgb(57,119,255)',
    'rgba(57,119,255,1)',
  ],
  ma5: [
    '#b58b39',
    'rgb(181,139,57)',
    'rgba(181,139,57,1)',
    '#c7983e',
    'rgb(199,152,62)',
    'rgba(199,152,62,1)',
  ],
  ma20: [
    '#8d74ad',
    'rgb(141,116,173)',
    'rgba(141,116,173,1)',
    '#9b7fbe',
    'rgb(155,127,190)',
    'rgba(155,127,190,1)',
  ],
};
export function classifyLongHistoryStroke(style: string) {
  const canonical = style.replace(/\s/g, '').toLowerCase();
  return (
    (Object.keys(LONG_HISTORY_STROKE_COLORS) as (keyof typeof LONG_HISTORY_STROKE_COLORS)[]).find(
      (kind) => LONG_HISTORY_STROKE_COLORS[kind].includes(canonical),
    ) ?? null
  );
}
export type StrokeObservation = {
  style: string;
  global_alpha: number;
  line_width: number;
  path: {
    moves: number;
    lines: number;
    arcs: number;
    curves: number;
    closed: boolean;
    unknown_path2d: boolean;
    x_span: number;
    y_span: number;
  };
};
export type PaintMark = {
  seq: number;
  at: number;
  reading: ReadingWindow | null;
  stroke?: StrokeObservation;
};
export function isLongHistoryPolyline(stroke: StrokeObservation) {
  const p = stroke.path;
  return (
    stroke.global_alpha === 1 &&
    Number.isFinite(stroke.line_width) &&
    stroke.line_width > 0 &&
    stroke.line_width <= 8 &&
    p.moves === 1 &&
    Number.isSafeInteger(p.lines) &&
    p.lines >= 2 &&
    p.arcs === 0 &&
    p.curves === 0 &&
    !p.closed &&
    !p.unknown_path2d &&
    Number.isFinite(p.x_span) &&
    p.x_span > 12 &&
    Number.isFinite(p.y_span) &&
    p.y_span >= 0
  );
}
export type PaintFrame = {
  token: string;
  canvas_id: string;
  at: number;
  dom_at: number | null;
  observed: ReadingWindow;
  price: PaintMark;
  ma5: PaintMark;
  ma20: PaintMark;
  texts: (PaintMark & { text: string; fill_style: string; font: string; global_alpha: number })[];
  target_blue: number;
};
export function isLongHistoryAxisText(draw: PaintFrame['texts'][number]) {
  const color = draw.fill_style.replace(/\s/g, '').toLowerCase();
  const name = draw.text === '价格指数';
  return (
    draw.global_alpha === 1 &&
    (name
      ? ['#54555a', 'rgb(84,85,90)', 'rgba(84,85,90,1)'].includes(color)
      : ['#66748a', 'rgb(102,116,138)', 'rgba(102,116,138,1)'].includes(color)) &&
    (name ? /(?:^|\s)12px(?:\s|\/|$)/ : /(?:^|\s)11px(?:\s|\/|$)/).test(draw.font)
  );
}
export type PaintExpectation = {
  token: string;
  canvas_id: string;
  input_at: number;
  input_trusted: boolean;
  verified_data_at: number;
  repaint_input_at: number;
  baseline_seq: number;
  before: ReadingWindow;
  expected: ReadingWindow;
  axis_text: string[];
};
export function compactLongHistoryAxes(
  draws: readonly PaintFrame['texts'][number][],
  labels: readonly string[],
  baseline: number,
) {
  const latest = new Map<string, PaintFrame['texts'][number]>();
  for (const draw of draws)
    if (
      labels.includes(draw.text) &&
      isLongHistoryAxisText(draw) &&
      draw.seq > baseline &&
      (!latest.has(draw.text) || draw.seq > latest.get(draw.text)!.seq)
    )
      latest.set(draw.text, draw);
  // Actual observations, never re-timestamped or filtered by desired reading.
  // A later old-window draw must displace an earlier good one and then fail.
  return labels.flatMap((label) => {
    const draw = latest.get(label);
    return draw ? [draw] : [];
  });
}

/** Observations only: old pixels or a late stroke cannot stand in for this window. */
export function verifiedPaint(expected: PaintExpectation, frame: PaintFrame): boolean {
  const same = (a: ReadingWindow, b: ReadingWindow) =>
    a.start === b.start &&
    a.end === b.end &&
    a.count === b.count &&
    a.total === b.total &&
    a.mode === b.mode;
  const fresh = (mark: PaintMark) =>
    Number.isSafeInteger(mark.seq) &&
    mark.seq > expected.baseline_seq &&
    Number.isFinite(mark.at) &&
    mark.at >= expected.repaint_input_at &&
    mark.at <= frame.at &&
    mark.reading !== null &&
    same(mark.reading, expected.expected);
  return (
    expected.input_trusted === true &&
    Number.isFinite(expected.input_at) &&
    Number.isFinite(expected.verified_data_at) &&
    expected.verified_data_at >= expected.input_at &&
    Number.isFinite(expected.repaint_input_at) &&
    expected.repaint_input_at >= expected.verified_data_at &&
    expected.repaint_input_at <= frame.at &&
    Number.isFinite(frame.at) &&
    frame.at >= expected.input_at &&
    frame.dom_at !== null &&
    Number.isFinite(frame.dom_at) &&
    frame.dom_at >= expected.input_at &&
    frame.dom_at <= frame.at &&
    expected.token === frame.token &&
    expected.canvas_id === frame.canvas_id &&
    !same(expected.before, expected.expected) &&
    same(frame.observed, expected.expected) &&
    fresh(frame.price) &&
    fresh(frame.ma5) &&
    fresh(frame.ma20) &&
    (
      [
        ['price', frame.price],
        ['ma5', frame.ma5],
        ['ma20', frame.ma20],
      ] as const
    ).every(
      ([role, mark]) =>
        mark.stroke !== undefined &&
        classifyLongHistoryStroke(mark.stroke.style) === role &&
        isLongHistoryPolyline(mark.stroke),
    ) &&
    expected.axis_text.length > 0 &&
    compactLongHistoryAxes(frame.texts, expected.axis_text, expected.baseline_seq).length ===
      expected.axis_text.length &&
    compactLongHistoryAxes(frame.texts, expected.axis_text, expected.baseline_seq).every(fresh) &&
    Number.isFinite(frame.target_blue) &&
    frame.target_blue > 5
  );
}

export function summarizeFive(values: number[]) {
  if (
    values.length !== 5 ||
    values.some((value) => typeof value !== 'number' || !Number.isFinite(value) || value < 0)
  )
    throw new Error('INVALID_FIVE_SAMPLES');
  const sorted = [...values].sort((a, b) => a - b);
  return { count: 5, median_ms: sorted[2], p95_rank: 5, p95_ms: sorted[4] };
}

export type ProbeInput = {
  type: string;
  key: string | null;
  pointer: string | null;
  trusted: boolean;
  at: number;
};
export type ProbeResult = {
  token: string;
  canvas_id: string;
  before: ReadingWindow;
  baseline_seq: number;
  input: ProbeInput | null;
  frames: PaintFrame[];
  previous_canvas_id: string;
  replacement_observed: boolean;
  verified_data_at: number | null;
  hover: ProbeInput | null;
  repaint_input: (ProbeInput & { canvas_id: string }) | null;
};
export type BrowserProbe = {
  canvas(canvas: HTMLCanvasElement): { id: string; seq: number };
  observations(canvas: HTMLCanvasElement): {
    strokes: number;
    accepted: { role: string; stroke: StrokeObservation; at: number }[];
    unclassified_styles: Record<string, number>;
    unclassified_style_overflow: number;
    rejected_paths: number;
  };
  quiet(canvas: HTMLCanvasElement): Promise<{ milliseconds: number; frames: number }>;
  arm(
    token: string,
    control: HTMLElement,
    expected: ReadingWindow,
    point: { x: number; y: number },
    replaceCanvas?: boolean,
  ): void;
  snapshot(): ProbeResult;
  stop(): ProbeResult;
  certify(at: number): void;
  longtasks(): { supported: boolean; entries: { at: number; duration: number }[] };
  restore(): void;
};
export type ProbeWindow = typeof window & { __longHistory: BrowserProbe };

/** Passed directly to addInitScript: native delegates, bounded observations, no ECharts API. */
export function installLongHistoryProbe(
  colors: typeof LONG_HISTORY_STROKE_COLORS = LONG_HISTORY_STROKE_COLORS,
) {
  type CanvasState = {
    id: string;
    seq: number;
    price: PaintMark;
    ma5: PaintMark;
    ma20: PaintMark;
    texts: PaintFrame['texts'];
    observations: ReturnType<BrowserProbe['observations']>;
  };
  const states = new WeakMap<HTMLCanvasElement, CanvasState>();
  let counter = 0,
    active:
      | (ProbeResult & {
          control: HTMLElement;
          expected: ReadingWindow;
          point: { x: number; y: number };
          dom_at: number | null;
          original_canvas: HTMLCanvasElement;
          plot: Element;
          replace_canvas: boolean;
        })
      | null = null;
  let raf = 0;
  const state = (canvas: HTMLCanvasElement) => {
    let value = states.get(canvas);
    if (!value) {
      value = {
        id: `canvas-${++counter}`,
        seq: 0,
        price: { seq: 0, at: 0, reading: null },
        ma5: { seq: 0, at: 0, reading: null },
        ma20: { seq: 0, at: 0, reading: null },
        texts: [],
        observations: {
          strokes: 0,
          accepted: [],
          unclassified_styles: {},
          unclassified_style_overflow: 0,
          rejected_paths: 0,
        },
      };
      states.set(canvas, value);
    }
    return value;
  };
  const reading = (): ReadingWindow => {
    const group = document.querySelector('.chart-window');
    const times = group?.querySelectorAll('.chart-window-heading p time');
    const counts = group
      ?.querySelector('.chart-window-heading p small')
      ?.textContent?.match(/(\d+)\s*\/\s*(\d+)/);
    return {
      start: times?.[0]?.getAttribute('datetime') ?? '',
      end: times?.[1]?.getAttribute('datetime') ?? '',
      count: Number(counts?.[1]),
      total: Number(counts?.[2]),
      mode:
        group?.querySelector('.chart-price-scale [aria-pressed="true"]')?.textContent === '价格指数'
          ? 'index'
          : 'price',
    };
  };
  const originalStroke = CanvasRenderingContext2D.prototype.stroke;
  const originalText = CanvasRenderingContext2D.prototype.fillText;
  type PathState = {
    moves: number;
    lines: number;
    arcs: number;
    curves: number;
    closed: boolean;
    invalid: boolean;
    minX: number;
    maxX: number;
    minY: number;
    maxY: number;
  };
  const paths = new WeakMap<CanvasRenderingContext2D, PathState>();
  const emptyPath = (): PathState => ({
    moves: 0,
    lines: 0,
    arcs: 0,
    curves: 0,
    closed: false,
    invalid: false,
    minX: Infinity,
    maxX: -Infinity,
    minY: Infinity,
    maxY: -Infinity,
  });
  const pathMethods = new Map<string, { original: unknown; wrapper: unknown }>();
  const prototype = CanvasRenderingContext2D.prototype as unknown as Record<string, unknown>;
  for (const name of [
    'beginPath',
    'moveTo',
    'lineTo',
    'closePath',
    'arc',
    'arcTo',
    'ellipse',
    'bezierCurveTo',
    'quadraticCurveTo',
    'rect',
    'roundRect',
  ]) {
    const original = prototype[name];
    if (typeof original !== 'function') continue;
    const wrapper = function (this: CanvasRenderingContext2D, ...args: unknown[]) {
      const result = Reflect.apply(original, this, args);
      if (this.canvas.closest('.price-chart')) {
        if (name === 'beginPath') paths.set(this, emptyPath());
        else {
          const path = paths.get(this) ?? { ...emptyPath(), invalid: true };
          paths.set(this, path);
          if (name === 'moveTo' || name === 'lineTo') {
            const [x, y] = args;
            if (
              typeof x !== 'number' ||
              typeof y !== 'number' ||
              !Number.isFinite(x) ||
              !Number.isFinite(y)
            )
              path.invalid = true;
            else {
              path.minX = Math.min(path.minX, x);
              path.maxX = Math.max(path.maxX, x);
              path.minY = Math.min(path.minY, y);
              path.maxY = Math.max(path.maxY, y);
            }
            if (name === 'moveTo') path.moves++;
            else path.lines++;
          } else if (name === 'closePath') path.closed = true;
          else if (['arc', 'arcTo', 'ellipse'].includes(name)) path.arcs++;
          else if (['bezierCurveTo', 'quadraticCurveTo'].includes(name)) path.curves++;
          else path.invalid = true;
        }
      }
      return result;
    };
    prototype[name] = wrapper;
    pathMethods.set(name, { original, wrapper });
  }
  const stroke: CanvasRenderingContext2D['stroke'] = function (
    this: CanvasRenderingContext2D,
    ...args: [] | [Path2D]
  ) {
    const result = Reflect.apply(originalStroke, this, args);
    if (this.canvas.closest('.price-chart')) {
      const value = state(this.canvas),
        color = String(this.strokeStyle).replace(/\s/g, '').toLowerCase();
      const path = paths.get(this);
      const observation: StrokeObservation = {
        style: color,
        global_alpha: this.globalAlpha,
        line_width: this.lineWidth,
        path: {
          moves: path?.moves ?? 0,
          lines: path?.lines ?? 0,
          arcs: path?.arcs ?? 0,
          curves: path?.curves ?? 0,
          closed: path?.closed ?? false,
          unknown_path2d: args.length !== 0 || !path || path.invalid,
          x_span: path ? path.maxX - path.minX : NaN,
          y_span: path ? path.maxY - path.minY : NaN,
        },
      };
      const mark = {
        seq: ++value.seq,
        at: performance.now(),
        reading: reading(),
        stroke: observation,
      };
      const role = (Object.keys(colors) as (keyof typeof colors)[]).find((kind) =>
        colors[kind].includes(color),
      );
      value.observations.strokes++;
      // Same closed predicate as the pure oracle, applied before overwriting any
      // series mark: hover symbols/crosshairs cannot hide the last actual line.
      const p = observation.path;
      const polyline =
        observation.global_alpha === 1 &&
        Number.isFinite(observation.line_width) &&
        observation.line_width > 0 &&
        observation.line_width <= 8 &&
        p.moves === 1 &&
        Number.isSafeInteger(p.lines) &&
        p.lines >= 2 &&
        p.arcs === 0 &&
        p.curves === 0 &&
        !p.closed &&
        !p.unknown_path2d &&
        Number.isFinite(p.x_span) &&
        p.x_span > 12 &&
        Number.isFinite(p.y_span) &&
        p.y_span >= 0;
      if (role && polyline) {
        value[role] = mark;
        if (value.observations.accepted.length >= 24) value.observations.accepted.shift();
        value.observations.accepted.push({ role, stroke: observation, at: mark.at });
      } else if (role) value.observations.rejected_paths++;
      else {
        const key = color.length <= 80 ? color : '[non-css-style]';
        if (
          key in value.observations.unclassified_styles ||
          Object.keys(value.observations.unclassified_styles).length < 24
        )
          value.observations.unclassified_styles[key] =
            (value.observations.unclassified_styles[key] ?? 0) + 1;
        else value.observations.unclassified_style_overflow++;
      }
    }
    return result;
  };
  const fillText: CanvasRenderingContext2D['fillText'] = function (
    this: CanvasRenderingContext2D,
    ...args: Parameters<CanvasRenderingContext2D['fillText']>
  ) {
    const result = Reflect.apply(originalText, this, args);
    if (this.canvas.closest('.price-chart')) {
      const value = state(this.canvas);
      value.texts.push({
        text: args[0],
        fill_style: String(this.fillStyle),
        font: this.font,
        global_alpha: this.globalAlpha,
        seq: ++value.seq,
        at: performance.now(),
        reading: reading(),
      });
      if (value.texts.length > 512) value.texts.shift();
    }
    return result;
  };
  CanvasRenderingContext2D.prototype.stroke = stroke;
  CanvasRenderingContext2D.prototype.fillText = fillText;
  const input = (event: Event) => {
    if (event.type === 'pointermove') {
      if (
        active?.input &&
        event.isTrusted &&
        event.target instanceof HTMLCanvasElement &&
        event.target.closest('.price-chart') === active.plot
      ) {
        const pointer = {
          type: event.type,
          trusted: true,
          at: performance.now(),
          key: null,
          pointer: event instanceof PointerEvent ? event.pointerType : null,
        };
        if (!active.hover) active.hover = pointer;
        if (active.verified_data_at !== null && !active.repaint_input)
          active.repaint_input = { ...pointer, canvas_id: state(event.target).id };
      }
      // Moving over a button is not its activation and cannot start this measurement.
      return;
    }
    if (
      !active ||
      active.input ||
      !event.isTrusted ||
      !(event.target instanceof Node) ||
      !active.control.contains(event.target)
    )
      return;
    active.input = {
      type: event.type,
      trusted: event.isTrusted,
      at: performance.now(),
      key: event instanceof KeyboardEvent ? event.key : null,
      pointer: event instanceof PointerEvent ? event.pointerType : null,
    };
  };
  const eventTypes = ['pointerdown', 'keydown', 'input', 'click', 'pointermove'];
  for (const name of eventTypes)
    window.addEventListener(name, input, { capture: true, passive: true });
  const tasks: { at: number; duration: number }[] = [];
  const supported =
    typeof PerformanceObserver !== 'undefined' &&
    PerformanceObserver.supportedEntryTypes.includes('longtask');
  const taskObserver = supported
    ? new PerformanceObserver((list) => {
        for (const item of list.getEntries())
          if (item.duration > 50 && tasks.length < 512)
            tasks.push({ at: item.startTime, duration: item.duration });
      })
    : null;
  taskObserver?.observe({ type: 'longtask', buffered: true });
  const frame = () => {
    if (!active) return;
    const canvases = document.querySelectorAll('.price-chart canvas');
    const canvas = canvases[0] as HTMLCanvasElement | undefined;
    if (
      active.input &&
      canvases.length === 1 &&
      canvas?.closest('.price-chart') === active.plot &&
      active.plot.isConnected &&
      active.frames.length < 512
    ) {
      const value = state(canvas),
        observed = reading(),
        now = performance.now();
      if (canvas !== active.original_canvas && !active.replacement_observed) {
        if (
          active.replace_canvas &&
          active.before.mode !== active.expected.mode &&
          !active.original_canvas.isConnected &&
          canvas.closest('.price-chart') === active.plot &&
          document.querySelectorAll('.price-chart canvas').length === 1 &&
          JSON.stringify(observed) === JSON.stringify(active.expected)
        ) {
          active.canvas_id = value.id;
          active.baseline_seq = 0;
          active.replacement_observed = true;
        }
      }
      if (active.dom_at === null && JSON.stringify(observed) === JSON.stringify(active.expected))
        active.dom_at = now;
      const box = canvas.getBoundingClientRect(),
        ratio = canvas.width / box.width;
      let blue = 0;
      if (box.width > 0 && box.height > 0) {
        const x = Math.max(0, Math.round((active.point.x - 6) * ratio)),
          y = Math.max(0, Math.round((active.point.y - 6) * ratio));
        const width = Math.min(canvas.width - x, Math.max(1, Math.round(12 * ratio))),
          height = Math.min(canvas.height - y, Math.max(1, Math.round(12 * ratio)));
        if (width > 0 && height > 0) {
          const pixels = canvas.getContext('2d')!.getImageData(x, y, width, height).data;
          for (let i = 0; i < pixels.length; i += 4)
            if (
              pixels[i + 3] > 100 &&
              pixels[i + 2] > 150 &&
              pixels[i + 2] > pixels[i] + 60 &&
              pixels[i + 1] < 180
            )
              blue++;
        }
      }
      const requiredLabels = [
        active.expected.start.slice(0, 4) !== active.expected.end.slice(0, 4)
          ? active.expected.start
          : active.expected.start.slice(5),
        ...(active.expected.mode === 'index' ? ['价格指数'] : []),
      ];
      const latestTexts = new Map<string, PaintFrame['texts'][number]>();
      for (const draw of value.texts)
        if (
          requiredLabels.includes(draw.text) &&
          draw.global_alpha === 1 &&
          (draw.text === '价格指数'
            ? ['#54555a', 'rgb(84,85,90)', 'rgba(84,85,90,1)'].includes(
                draw.fill_style.replace(/\s/g, '').toLowerCase(),
              ) && /(?:^|\s)12px(?:\s|\/|$)/.test(draw.font)
            : ['#66748a', 'rgb(102,116,138)', 'rgba(102,116,138,1)'].includes(
                draw.fill_style.replace(/\s/g, '').toLowerCase(),
              ) && /(?:^|\s)11px(?:\s|\/|$)/.test(draw.font)) &&
          draw.seq > active.baseline_seq &&
          (!latestTexts.has(draw.text) || draw.seq > latestTexts.get(draw.text)!.seq)
        )
          latestTexts.set(draw.text, draw);
      active.frames.push({
        token: active.token,
        canvas_id: value.id,
        at: now,
        dom_at: active.dom_at,
        observed,
        price: { ...value.price },
        ma5: { ...value.ma5 },
        ma20: { ...value.ma20 },
        texts: requiredLabels.flatMap((label) => {
          const draw = latestTexts.get(label);
          return draw ? [{ ...draw, reading: draw.reading && { ...draw.reading } }] : [];
        }),
        target_blue: blue,
      });
    }
    raf = requestAnimationFrame(frame);
  };
  const snapshot = (): ProbeResult => {
    if (!active) throw new Error('NO_ACTIVE_ACTION');
    return {
      token: active.token,
      canvas_id: active.canvas_id,
      before: { ...active.before },
      baseline_seq: active.baseline_seq,
      input: active.input && { ...active.input },
      frames: active.frames,
      previous_canvas_id: active.previous_canvas_id,
      replacement_observed: active.replacement_observed,
      verified_data_at: active.verified_data_at,
      hover: active.hover,
      repaint_input: active.repaint_input,
    };
  };
  (window as ProbeWindow).__longHistory = {
    canvas(canvas) {
      const value = state(canvas);
      return { id: value.id, seq: value.seq };
    },
    observations(canvas) {
      return structuredClone(state(canvas).observations);
    },
    quiet(canvas) {
      const start = performance.now();
      let previous = state(canvas).seq,
        stable = 0,
        frames = 0;
      return new Promise((resolve, reject) => {
        const tick = () => {
          frames++;
          const next = state(canvas).seq;
          stable = next === previous ? stable + 1 : 0;
          previous = next;
          if (stable >= 3) resolve({ milliseconds: performance.now() - start, frames });
          else if (performance.now() - start > 6000)
            reject(new Error('NATIVE_PAINT_DID_NOT_QUIET'));
          else requestAnimationFrame(tick);
        };
        requestAnimationFrame(tick);
      });
    },
    arm(token, control, expected, point, replaceCanvas = false) {
      cancelAnimationFrame(raf);
      const canvases = document.querySelectorAll('.price-chart canvas');
      if (canvases.length !== 1) throw new Error('AMBIGUOUS_CHART');
      const originalCanvas = canvases[0] as HTMLCanvasElement;
      const value = state(originalCanvas);
      const before = reading();
      if (replaceCanvas && before.mode === expected.mode)
        throw new Error('INVALID_RENDERER_REPLACEMENT');
      active = {
        token,
        control,
        expected,
        point,
        canvas_id: value.id,
        baseline_seq: value.seq,
        before,
        input: null,
        frames: [],
        dom_at: null,
        original_canvas: originalCanvas,
        plot: originalCanvas.closest('.price-chart')!,
        replace_canvas: replaceCanvas,
        previous_canvas_id: value.id,
        replacement_observed: false,
        verified_data_at: null,
        hover: null,
        repaint_input: null,
      };
      raf = requestAnimationFrame(frame);
    },
    snapshot,
    certify(at) {
      if (
        !active?.input ||
        active.verified_data_at !== null ||
        !Number.isFinite(at) ||
        at < active.input.at ||
        at > performance.now()
      )
        throw new Error('INVALID_DATA_WITNESS');
      active.verified_data_at = at;
    },
    stop() {
      const result = snapshot();
      active = null;
      cancelAnimationFrame(raf);
      return result;
    },
    longtasks() {
      return { supported, entries: tasks.map((task) => ({ ...task })) };
    },
    restore() {
      active = null;
      cancelAnimationFrame(raf);
      taskObserver?.disconnect();
      for (const name of eventTypes) window.removeEventListener(name, input, true);
      for (const [name, method] of pathMethods)
        if (prototype[name] === method.wrapper) prototype[name] = method.original;
      if (CanvasRenderingContext2D.prototype.stroke === stroke)
        CanvasRenderingContext2D.prototype.stroke = originalStroke;
      if (CanvasRenderingContext2D.prototype.fillText === fillText)
        CanvasRenderingContext2D.prototype.fillText = originalText;
    },
  };
}
