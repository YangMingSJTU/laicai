import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  summarizeFive,
  verifiedPaint,
  classifyLongHistoryStroke,
  compactLongHistoryAxes,
  type StrokeObservation,
  installLongHistoryProbe,
  isLongHistoryAxisText,
  type ProbeWindow,
  type PaintExpectation,
  type PaintFrame,
} from '../../e2e/long-history-probe';

afterEach(() => {
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

function specimen(): { expected: PaintExpectation; frame: PaintFrame } {
  const stroke = (style: string): StrokeObservation => ({
    style,
    global_alpha: 1,
    line_width: 2,
    path: {
      moves: 1,
      lines: 50,
      arcs: 0,
      curves: 0,
      closed: false,
      unknown_path2d: false,
      x_span: 180,
      y_span: 50,
    },
  });
  const window = {
    start: '2024-01-02',
    end: '2026-10-22',
    count: 700,
    total: 1300,
    mode: 'price' as const,
  };
  return {
    expected: {
      token: 'action-1',
      canvas_id: 'canvas-1',
      input_at: 100,
      input_trusted: true,
      verified_data_at: 130,
      repaint_input_at: 133,
      baseline_seq: 10,
      before: { ...window, start: '2021-01-01', count: 1300 },
      expected: window,
      axis_text: ['01-02', '10-22'],
    },
    frame: {
      token: 'action-1',
      canvas_id: 'canvas-1',
      at: 150,
      dom_at: 120,
      observed: { ...window },
      price: { seq: 14, at: 140, reading: window, stroke: stroke('#346df1') },
      ma5: { seq: 15, at: 141, reading: window, stroke: stroke('#b58b39') },
      ma20: { seq: 16, at: 142, reading: window, stroke: stroke('#8d74ad') },
      texts: [
        {
          text: '01-02',
          seq: 11,
          at: 136,
          reading: window,
          fill_style: '#66748a',
          font: '11px sans-serif',
          global_alpha: 1,
        },
        {
          text: '10-22',
          seq: 12,
          at: 137,
          reading: window,
          fill_style: '#66748a',
          font: '11px sans-serif',
          global_alpha: 1,
        },
      ],
      target_blue: 12,
    },
  };
}

describe('long-history joined native input / DOM / new paint witness', () => {
  it('accepts independently joined new-window paint', () => {
    const { expected, frame } = specimen();
    expect(verifiedPaint(expected, frame)).toBe(true);
  });
  it('does not accept an axisPointer full-date label as a real tick after the formatter change', () => {
    const { expected, frame } = specimen();
    expected.axis_text = ['2024-01-02'];
    frame.texts = [
      {
        ...frame.texts[0],
        text: '2024-01-02',
        fill_style: '#fff',
        font: '12px sans-serif',
        global_alpha: 1,
      },
    ];
    expect(verifiedPaint(expected, frame)).toBe(false);
  });
  it.each([
    [
      'old blue and a late old stroke without new axes',
      (e: PaintExpectation, f: PaintFrame) => {
        f.texts = f.texts.map((t) => ({ ...t, seq: e.baseline_seq, at: 90 }));
      },
    ],
    [
      'late post-input old drawing before the expected DOM',
      (e: PaintExpectation, f: PaintFrame) => {
        for (const mark of [f.price, f.ma5, f.ma20, ...f.texts]) {
          mark.at = 110;
          mark.reading = { ...e.before };
        }
      },
    ],
    [
      'frame before independent data witness',
      (e: PaintExpectation) => {
        e.verified_data_at = 151;
      },
    ],
    [
      'pre-certificate price paint',
      (e: PaintExpectation, f: PaintFrame) => {
        f.price.at = e.verified_data_at - 1;
      },
    ],
    [
      'frame before native follow-up input',
      (e: PaintExpectation) => {
        e.repaint_input_at = 151;
      },
    ],
    [
      'follow-up input before certificate',
      (e: PaintExpectation) => {
        e.repaint_input_at = 129;
      },
    ],
    [
      'late old-window strokes even after certificate',
      (e: PaintExpectation, f: PaintFrame) => {
        for (const mark of [f.price, f.ma5, f.ma20, ...f.texts]) {
          mark.at = 145;
          mark.reading = { ...e.before };
        }
      },
    ],
    [
      'new DOM but no new target pixels',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.target_blue = 0;
      },
    ],
    [
      'foreign canvas',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.canvas_id = 'canvas-2';
      },
    ],
    [
      'old token',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.token = 'action-0';
      },
    ],
    [
      'untrusted input',
      (e: PaintExpectation) => {
        e.input_trusted = false;
      },
    ],
    [
      'unchanged action',
      (e: PaintExpectation) => {
        e.before = { ...e.expected };
      },
    ],
    [
      'old window',
      (e: PaintExpectation, f: PaintFrame) => {
        f.observed = { ...e.before };
      },
    ],
    [
      'wrong scale',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.observed.mode = 'index';
      },
    ],
    [
      'missing DOM witness',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.dom_at = null;
      },
    ],
    [
      'DOM before input',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.dom_at = 99;
      },
    ],
    [
      'old price stroke',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.price.seq = 10;
      },
    ],
    [
      'stroke before input',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.price.at = 99;
      },
    ],
    [
      'missing prewarmed MA5 paint',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.ma5.seq = 10;
      },
    ],
    [
      'missing prewarmed MA20 paint',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.ma20.seq = 10;
      },
    ],
    [
      'missing expected axis label',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.texts.pop();
      },
    ],
    [
      'nonfinite frame',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.at = Number.NaN;
      },
    ],
    [
      'future paint',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.price.at = 151;
      },
    ],
    [
      'same-color hover circle',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.price.stroke!.path = { ...f.price.stroke!.path, lines: 0, arcs: 1 };
      },
    ],
    [
      'closed same-color symbol',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.price.stroke!.path.closed = true;
      },
    ],
    [
      'single crosshair segment',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.price.stroke!.path.lines = 1;
      },
    ],
    [
      'unknown Path2D payload',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.ma5.stroke!.path.unknown_path2d = true;
      },
    ],
    [
      'nonopaque MA path',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.ma20.stroke!.global_alpha = 0.1;
      },
    ],
    [
      'nonfinite path span',
      (_e: PaintExpectation, f: PaintFrame) => {
        f.ma20.stroke!.path.x_span = Number.NaN;
      },
    ],
  ] as const)('rejects %s', (_name, change) => {
    const { expected, frame } = specimen();
    change(expected, frame);
    expect(verifiedPaint(expected, frame)).toBe(false);
  });
  it('same linear normalized shape still needs new token, axes, MA and actual target paint', () => {
    const { expected, frame } = specimen();
    const before = structuredClone({ expected, frame });
    expect(verifiedPaint(expected, frame)).toBe(true);
    expect({ expected, frame }).toEqual(before);
  });
});

describe('installed line emphasis colors, not approximate color tolerance', () => {
  it.each([
    ['#3977ff', 'price'],
    ['rgba(199,152,62,1)', 'ma5'],
    ['#9b7fbe', 'ma20'],
  ])('accepts exact installed emphasis %s as %s', (style, role) => {
    expect(classifyLongHistoryStroke(style)).toBe(role);
  });
  it.each(['#3977fe', 'rgba(199,152,62,0.5)', '#9b7fbf', '#dfe5ed'])(
    'rejects unrelated %s',
    (style) => {
      expect(classifyLongHistoryStroke(style)).toBeNull();
    },
  );
});

describe('compact actual axis observations, not synthesized timestamps', () => {
  it('does not let a same-date hover label replace a real axis tick', () => {
    const { expected, frame } = specimen();
    frame.texts.push({
      ...frame.texts[0],
      seq: 31,
      at: 145,
      fill_style: '#fff',
      font: '12px sans-serif',
    });
    expect(
      compactLongHistoryAxes(frame.texts, expected.axis_text, expected.baseline_seq),
    ).toHaveLength(2);
    expect(verifiedPaint(expected, frame)).toBe(true);
  });
  it('keeps the actual separate default name style, not the 11px tick requirement', () => {
    const { frame } = specimen();
    const name = {
      ...frame.texts[0],
      text: '价格指数',
      fill_style: '#54555a',
      font: '12px sans-serif',
    };
    expect(isLongHistoryAxisText(name)).toBe(true);
    expect(isLongHistoryAxisText({ ...name, font: '11px sans-serif' })).toBe(false);
    expect(isLongHistoryAxisText({ ...name, fill_style: '#fff' })).toBe(false);
    expect(isLongHistoryAxisText({ ...frame.texts[0], font: '12px sans-serif' })).toBe(false);
  });
  it('keeps only the latest actual draw per required label with full-oracle equivalence', () => {
    const { expected, frame } = specimen();
    const full = [
      { ...frame.texts[0], seq: 10, at: 90 },
      ...Array.from({ length: 40 }, (_, i) => ({
        ...frame.texts[0],
        text: 'unneeded-' + i,
        seq: 20 + i,
      })),
      ...frame.texts,
    ];
    const compact = compactLongHistoryAxes(full, expected.axis_text, expected.baseline_seq);
    expect(compact).toEqual(frame.texts);
    expect(compact).toHaveLength(2);
    expect(compact[0]).toBe(frame.texts[0]);
    expect(verifiedPaint(expected, { ...frame, texts: full })).toBe(
      verifiedPaint(expected, { ...frame, texts: compact }),
    );
  });
  it('does not borrow an older good label after the latest actual draw belongs to an old window', () => {
    const { expected, frame } = specimen();
    frame.texts.push({ ...frame.texts[0], seq: 30, at: 145, reading: { ...expected.before } });
    expect(verifiedPaint(expected, frame)).toBe(false);
    expect(
      verifiedPaint(expected, {
        ...frame,
        texts: compactLongHistoryAxes(frame.texts, expected.axis_text, expected.baseline_seq),
      }),
    ).toBe(false);
  });
  it('missing required labels remain missing after compaction', () => {
    const { expected, frame } = specimen();
    const texts = [frame.texts[0]];
    expect(verifiedPaint(expected, { ...frame, texts })).toBe(false);
    expect(
      verifiedPaint(expected, {
        ...frame,
        texts: compactLongHistoryAxes(texts, expected.axis_text, expected.baseline_seq),
      }),
    ).toBe(false);
  });
  it('never lends a pre-input/baseline label a new timestamp', () => {
    const { expected, frame } = specimen();
    const texts = frame.texts.map((t) => ({ ...t, seq: expected.baseline_seq, at: 90 }));
    const before = structuredClone(texts);
    expect(verifiedPaint(expected, { ...frame, texts })).toBe(false);
    expect(
      verifiedPaint(expected, {
        ...frame,
        texts: compactLongHistoryAxes(texts, expected.axis_text, expected.baseline_seq),
      }),
    ).toBe(false);
    expect(texts).toEqual(before);
  });
});

describe('five original samples, never drop the slowest', () => {
  it('nearest-rank P95 of five is the maximum, not a population stability claim', () => {
    const values = [500, 10, 50, 20, 30];
    expect(summarizeFive(values)).toEqual({ count: 5, median_ms: 30, p95_rank: 5, p95_ms: 500 });
    expect(values).toEqual([500, 10, 50, 20, 30]);
  });
  it.each(
    [
      [1, 2, 3, 4],
      [1, 2, 3, 4, 5, 6],
      [1, 2, 3, 4, Number.NaN],
      [1, 2, 3, 4, -1],
    ].map((values) => ({ values })),
  )('rejects invalid or incomplete samples $values', ({ values }) => {
    expect(() => summarizeFive(values)).toThrow('INVALID_FIVE_SAMPLES');
  });
});

describe('test-only native Canvas2D delegation', () => {
  it('records exact emphasis multi-point native paths, never same-color symbols or Path2D', () => {
    const calls: unknown[] = [];
    class Context {
      canvas: HTMLCanvasElement;
      strokeStyle = '#c7983e';
      globalAlpha = 1;
      lineWidth = 1.3;
      constructor(canvas: HTMLCanvasElement) {
        this.canvas = canvas;
      }
      beginPath() {
        calls.push(['begin', this]);
        return 11;
      }
      moveTo(...args: number[]) {
        calls.push(['move', this, args]);
        return 12;
      }
      lineTo(...args: number[]) {
        calls.push(['line', this, args]);
        return 13;
      }
      arc(...args: number[]) {
        calls.push(['arc', this, args]);
      }
      closePath() {
        calls.push(['close', this]);
      }
      stroke(...args: unknown[]) {
        calls.push(['stroke', this, args]);
        return 14;
      }
      fillText() {}
    }
    vi.stubGlobal('CanvasRenderingContext2D', Context);
    const original = {
      beginPath: Context.prototype.beginPath,
      moveTo: Context.prototype.moveTo,
      lineTo: Context.prototype.lineTo,
      arc: Context.prototype.arc,
      closePath: Context.prototype.closePath,
    };
    const root = document.createElement('div');
    root.className = 'price-chart';
    const canvas = document.createElement('canvas');
    root.append(canvas);
    document.body.append(root);
    installLongHistoryProbe();
    const context = new Context(canvas),
      probe = (window as ProbeWindow).__longHistory;
    const path = () => {
      context.beginPath();
      context.moveTo(10, 50);
      context.lineTo(40, 20);
      context.lineTo(80, 45);
    };
    try {
      path();
      expect(context.stroke()).toBe(14);
      expect(probe.observations(canvas).accepted).toEqual([
        expect.objectContaining({
          role: 'ma5',
          stroke: {
            style: '#c7983e',
            global_alpha: 1,
            line_width: 1.3,
            path: {
              moves: 1,
              lines: 2,
              arcs: 0,
              curves: 0,
              closed: false,
              unknown_path2d: false,
              x_span: 70,
              y_span: 30,
            },
          },
        }),
      ]);
      context.beginPath();
      context.arc(20, 20, 5, 0, 6);
      context.stroke();
      path();
      context.closePath();
      context.stroke();
      path();
      context.stroke({ unknownPath2D: true });
      path();
      context.globalAlpha = 0.1;
      context.stroke();
      expect(probe.observations(canvas).accepted).toHaveLength(1);
      expect(probe.observations(canvas).rejected_paths).toBe(4);
      expect(calls.slice(0, 5)).toEqual([
        ['begin', context],
        ['move', context, [10, 50]],
        ['line', context, [40, 20]],
        ['line', context, [80, 45]],
        ['stroke', context, []],
      ]);
      const foreign = document.createElement('canvas');
      document.body.append(foreign);
      new Context(foreign).stroke();
      expect(probe.observations(foreign).strokes).toBe(0);
    } finally {
      probe.restore();
    }
    for (const name of Object.keys(original) as (keyof typeof original)[])
      expect(Context.prototype[name]).toBe(original[name]);
  });

  it('bounds unclassified style observations and delegates native path exceptions', () => {
    const failure = new Error('NATIVE_PATH_EXCEPTION');
    class Context {
      canvas: HTMLCanvasElement;
      strokeStyle = '#000000';
      globalAlpha = 1;
      lineWidth = 1;
      constructor(canvas: HTMLCanvasElement) {
        this.canvas = canvas;
      }
      beginPath() {}
      lineTo() {
        throw failure;
      }
      stroke() {}
      fillText() {}
    }
    vi.stubGlobal('CanvasRenderingContext2D', Context);
    const root = document.createElement('div');
    root.className = 'price-chart';
    const canvas = document.createElement('canvas');
    root.append(canvas);
    document.body.append(root);
    installLongHistoryProbe();
    const context = new Context(canvas),
      probe = (window as ProbeWindow).__longHistory;
    try {
      expect(() => context.lineTo()).toThrow(failure);
      for (let i = 0; i < 30; i++) {
        context.strokeStyle = '#' + i.toString(16).padStart(6, '0');
        context.stroke();
      }
      expect(Object.keys(probe.observations(canvas).unclassified_styles)).toHaveLength(24);
      expect(probe.observations(canvas).unclassified_style_overflow).toBe(6);
      expect(probe.observations(canvas).accepted).toEqual([]);
    } finally {
      probe.restore();
    }
  });

  it('delegates this, arguments and result exactly once and restores both methods', () => {
    const calls: unknown[] = [];
    class Context {
      canvas: HTMLCanvasElement;
      strokeStyle = '#346df1';
      constructor(canvas: HTMLCanvasElement) {
        this.canvas = canvas;
      }
      stroke(...args: unknown[]) {
        calls.push(['stroke', this, args]);
        return 7;
      }
      fillText(...args: unknown[]) {
        calls.push(['text', this, args]);
        return 9;
      }
    }
    vi.stubGlobal('CanvasRenderingContext2D', Context);
    const nativeStroke = Context.prototype.stroke,
      nativeText = Context.prototype.fillText;
    const root = document.createElement('div');
    root.className = 'price-chart';
    const canvas = document.createElement('canvas');
    root.append(canvas);
    document.body.append(root);
    installLongHistoryProbe();
    const context = new Context(canvas);
    try {
      expect(context.stroke('unchanged')).toBe(7);
      expect(context.fillText('01-02', 54, 100)).toBe(9);
      expect(calls).toEqual([
        ['stroke', context, ['unchanged']],
        ['text', context, ['01-02', 54, 100]],
      ]);
      expect((window as ProbeWindow).__longHistory.canvas(canvas).seq).toBe(2);
      const other = document.createElement('canvas');
      document.body.append(other);
      new Context(other).stroke();
      expect((window as ProbeWindow).__longHistory.canvas(other).seq).toBe(0);
    } finally {
      (window as ProbeWindow).__longHistory.restore();
    }
    expect(Context.prototype.stroke).toBe(nativeStroke);
    expect(Context.prototype.fillText).toBe(nativeText);
  });
  it('does not swallow or replace a native draw exception', () => {
    const error = new Error('NATIVE_TEST_EXCEPTION');
    class Context {
      canvas = document.createElement('canvas');
      stroke() {
        throw error;
      }
      fillText() {
        throw error;
      }
    }
    vi.stubGlobal('CanvasRenderingContext2D', Context);
    installLongHistoryProbe();
    try {
      expect(() => new Context().stroke()).toThrow(error);
      expect(() => new Context().fillText()).toThrow(error);
    } finally {
      (window as ProbeWindow).__longHistory.restore();
    }
  });
});
