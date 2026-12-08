import { afterEach, describe, expect, it, vi } from 'vitest';
import { installAxisTextProbe, type AxisTextWindow } from '../../e2e/axis-text-probe';

afterEach(() => {
  document.body.replaceChildren();
  vi.unstubAllGlobals();
});

function harness(
  matrix = [1, 0, 0, 1, 0, 0],
  metricOverrides: Partial<{
    actualBoundingBoxLeft: number;
    actualBoundingBoxRight: number;
    actualBoundingBoxAscent: number;
    actualBoundingBoxDescent: number;
    width: number;
  }> = {},
) {
  const calls: unknown[] = [];
  const nativeFailure = new Error('NATIVE_FILL_FAILURE');
  const observerFailure = new Error('DO_NOT_RENDER_OBSERVER_FAILURE');
  class Context {
    canvas: HTMLCanvasElement;
    font = '11px sans-serif';
    textAlign = 'center' as const;
    textBaseline = 'alphabetic' as const;
    direction = 'ltr' as const;
    fillStyle = '#66748a';
    globalAlpha = 1;
    shouldThrow = false;
    measureThrows = false;
    transformThrows = false;
    pixelThrows = false;
    unclearedInk = false;
    constructor(canvas: HTMLCanvasElement) {
      this.canvas = canvas;
    }
    fillText(...args: unknown[]) {
      calls.push(['fillText', this, args]);
      if (this.shouldThrow) throw nativeFailure;
      return 17;
    }
    measureText(...args: unknown[]) {
      calls.push(['measureText', this, args]);
      if (this.measureThrows) throw observerFailure;
      return {
        actualBoundingBoxLeft: 3,
        actualBoundingBoxRight: 17,
        actualBoundingBoxAscent: 8,
        actualBoundingBoxDescent: 2,
        width: 23,
        ...metricOverrides,
      };
    }
    getTransform() {
      if (this.transformThrows) throw observerFailure;
      const [a, b, c, d, e, f] = matrix;
      return { a, b, c, d, e, f };
    }
    clearRect(...args: unknown[]) {
      calls.push(['clearRect', this, args]);
      if (this.shouldThrow) throw nativeFailure;
      return 29;
    }
    getImageData(_x: number, _y: number, width: number, height: number) {
      if (this.pixelThrows) throw observerFailure;
      const data = new Uint8ClampedArray(width * height * 4);
      if (this.unclearedInk) data[3] = 255;
      return { data };
    }
  }
  vi.stubGlobal('CanvasRenderingContext2D', Context);
  const root = document.createElement('div');
  root.className = 'price-chart';
  const canvas = document.createElement('canvas');
  canvas.width = 600;
  canvas.height = 400;
  vi.spyOn(canvas, 'getBoundingClientRect').mockReturnValue({
    left: 0,
    top: 0,
    right: 300,
    bottom: 200,
    width: 300,
    height: 200,
  } as DOMRect);
  root.append(canvas);
  document.body.append(root);
  const original = Context.prototype.fillText;
  const originalClear = Context.prototype.clearRect;
  installAxisTextProbe();
  const probe = (window as AxisTextWindow).__axisText;
  return { Context, canvas, calls, nativeFailure, original, originalClear, probe };
}

describe('axis-only transparent native text geometry', () => {
  it('delegates once with original this/arguments/result before native glyph metrics', () => {
    const value = harness();
    const context = new value.Context(value.canvas);
    try {
      expect(context.fillText('2021-10-22', 10, 20)).toBe(17);
      expect(value.calls).toEqual([
        ['fillText', context, ['2021-10-22', 10, 20]],
        ['measureText', context, ['2021-10-22']],
      ]);
      const observation = value.probe.snapshot(value.canvas);
      expect(observation.seq).toBe(1);
      expect(observation.draws[0]).toMatchObject({
        text: '2021-10-22',
        font: '11px sans-serif',
        align: 'center',
        baseline: 'alphabetic',
        metrics: { left: 3, right: 17, ascent: 8, descent: 2, width: 23 },
        backing_bounds: { left: 7, right: 27, top: 12, bottom: 22, width: 20, height: 10 },
        rejection: null,
      });
      observation.draws[0].text = 'MUTATED_COPY';
      expect(value.probe.snapshot(value.canvas).draws[0].text).toBe('2021-10-22');
    } finally {
      value.probe.restore();
    }
    expect(value.Context.prototype.fillText).toBe(value.original);
  });

  it.each([
    ['scaled DPR and translation', [2, 0, 0, 2, 4, 6], [18, 58, 30, 50]],
    ['90 degree rotation', [0, 1, -1, 0, 100, 0], [78, 88, 7, 27]],
    ['shear requiring all four glyph corners', [1, 1, -1, 1, 100, 0], [85, 115, 19, 49]],
    ['mirrored coordinates', [-1, 0, 0, -2, 100, 60], [73, 93, 16, 36]],
  ])('%s uses transformed complete actual glyph bounds', (_name, matrix, expected) => {
    const value = harness(matrix);
    try {
      new value.Context(value.canvas).fillText('2021-10-22', 10, 20);
      const bounds = value.probe.snapshot(value.canvas).draws[0].backing_bounds!;
      expect([bounds.left, bounds.right, bounds.top, bounds.bottom]).toEqual(expected);
    } finally {
      value.probe.restore();
    }
  });

  it('records but rejects maxWidth rather than claiming uncompressed complete glyphs', () => {
    const value = harness();
    try {
      expect(new value.Context(value.canvas).fillText('2021-10-22', 10, 20, 12)).toBe(17);
      expect(value.probe.snapshot(value.canvas).draws[0]).toMatchObject({
        max_width: 12,
        backing_bounds: null,
        rejection: 'MAX_WIDTH_NOT_SUPPORTED',
      });
    } finally {
      value.probe.restore();
    }
  });

  it.each([
    ['nonfinite native transform', [Infinity, 0, 0, 1, 0, 0], {}, 'INVALID_NATIVE_METRICS'],
    [
      'nonfinite native glyph metric',
      [1, 0, 0, 1, 0, 0],
      { actualBoundingBoxAscent: NaN },
      'INVALID_NATIVE_METRICS',
    ],
    [
      'empty glyph width',
      [1, 0, 0, 1, 0, 0],
      { actualBoundingBoxLeft: 0, actualBoundingBoxRight: 0 },
      'EMPTY_NATIVE_GLYPH',
    ],
    [
      'empty glyph height',
      [1, 0, 0, 1, 0, 0],
      { actualBoundingBoxAscent: 0, actualBoundingBoxDescent: 0 },
      'EMPTY_NATIVE_GLYPH',
    ],
  ])('rejects %s without substituting advance width', (_name, matrix, overrides, reason) => {
    const value = harness(matrix, overrides);
    try {
      expect(new value.Context(value.canvas).fillText('2021-10-22', 10, 20)).toBe(17);
      expect(value.probe.snapshot(value.canvas).draws[0]).toMatchObject({
        backing_bounds: null,
        rejection: reason,
      });
    } finally {
      value.probe.restore();
    }
  });

  it('preserves native exceptions without recording a successful draw', () => {
    const value = harness();
    const context = new value.Context(value.canvas);
    context.shouldThrow = true;
    try {
      expect(() => context.fillText('01-02', 10, 20)).toThrow(value.nativeFailure);
      expect(value.probe.snapshot(value.canvas).draws).toEqual([]);
      expect(value.calls).toEqual([['fillText', context, ['01-02', 10, 20]]]);
    } finally {
      value.probe.restore();
    }
  });

  it('does not inspect foreign canvases or replace a later owner on restore', () => {
    const value = harness();
    const foreign = document.createElement('canvas');
    document.body.append(foreign);
    try {
      expect(new value.Context(foreign).fillText('not an axis', 10, 20)).toBe(17);
      expect(value.probe.snapshot(foreign).draws).toEqual([]);
      expect(value.calls).toHaveLength(1);
      const laterOwner = () => 27;
      value.Context.prototype.fillText = laterOwner;
      value.probe.restore();
      expect(value.Context.prototype.fillText).toBe(laterOwner);
    } finally {
      value.Context.prototype.fillText = value.original;
    }
  });

  it('bounds observations and reports discarded observations explicitly', () => {
    const value = harness();
    try {
      const context = new value.Context(value.canvas);
      for (let i = 0; i < 4100; i++) context.fillText(String(i), 10, 20);
      const snapshot = value.probe.snapshot(value.canvas);
      expect(snapshot.seq).toBe(4100);
      expect(snapshot.draws).toHaveLength(4096);
      expect(snapshot.overflow).toBe(4);
      expect(snapshot.draws[0].text).toBe('4');
    } finally {
      value.probe.restore();
    }
  });

  it('records original untrusted controls as untrusted and removes its input listener', () => {
    const value = harness();
    const group = document.createElement('div');
    group.className = 'chart-window';
    const control = document.createElement('button');
    control.setAttribute('aria-label', '放大日线图');
    group.append(control);
    document.body.append(group);
    try {
      control.click();
      expect(value.probe.snapshot(value.canvas).inputs).toEqual([
        expect.objectContaining({ type: 'click', label: '放大日线图', trusted: false, key: null }),
      ]);
      value.probe.restore();
      control.click();
      expect(value.probe.snapshot(value.canvas).inputs).toHaveLength(1);
    } finally {
      value.probe.restore();
    }
  });

  it.each(['measureThrows', 'transformThrows'] as const)(
    'does not replace a successful native return when %s in the observer',
    (flag) => {
      const value = harness();
      const context = new value.Context(value.canvas);
      context[flag] = true;
      try {
        expect(context.fillText('2021-10-22', 10, 20)).toBe(17);
        expect(value.probe.snapshot(value.canvas).observation_errors).toBe(1);
        const replacement = document.createElement('canvas');
        expect(value.probe.snapshot(replacement).observation_errors).toBe(1);
      } finally {
        value.probe.restore();
      }
    },
  );

  it.each(['closest', 'reading', 'font'] as const)(
    'isolates a post-native %s observation failure without leaking its text',
    (where) => {
      const value = harness();
      const context = new value.Context(value.canvas);
      const failure = new Error('PRIVATE_OBSERVER_SENTINEL');
      const closest =
        where === 'closest'
          ? vi.spyOn(value.canvas, 'closest').mockImplementation(() => {
              throw failure;
            })
          : null;
      const query =
        where === 'reading'
          ? vi.spyOn(document, 'querySelector').mockImplementation(() => {
              throw failure;
            })
          : null;
      if (where === 'font')
        Object.defineProperty(context, 'font', {
          get() {
            throw failure;
          },
        });
      try {
        expect(context.fillText('2021-10-22', 10, 20)).toBe(17);
        const snapshot = value.probe.snapshot(value.canvas);
        expect(snapshot.observation_errors).toBe(1);
        expect(JSON.stringify(snapshot)).not.toContain('PRIVATE_OBSERVER_SENTINEL');
      } finally {
        closest?.mockRestore();
        query?.mockRestore();
        value.probe.restore();
      }
    },
  );

  it.each([
    ['transformed coordinates overflow', [Number.MAX_VALUE, 0, 0, 1, 0, 0], {}],
    [
      'finite corners but width overflow',
      [1, 0, 0, 1, 0, 0],
      { actualBoundingBoxLeft: Number.MAX_VALUE, actualBoundingBoxRight: Number.MAX_VALUE },
    ],
  ])('rejects %s after finite input validation', (_name, matrix, metrics) => {
    const value = harness(matrix, metrics);
    try {
      expect(new value.Context(value.canvas).fillText('2021-10-22', 0, 20)).toBe(17);
      expect(value.probe.snapshot(value.canvas).draws[0]).toMatchObject({
        backing_bounds: null,
        rejection: 'NONFINITE_TRANSFORMED_BOUNDS',
      });
    } finally {
      value.probe.restore();
    }
  });

  it('retains only the latest complete native clear epoch, not prior animation positions', () => {
    const value = harness();
    const context = new value.Context(value.canvas);
    try {
      expect(context.clearRect(0, 0, 600, 400)).toBe(29);
      context.fillText('2021-10-22', 10, 20);
      const old = value.probe.snapshot(value.canvas);
      expect(old.frame?.complete).toBe(true);
      expect(context.clearRect(0, 0, 600, 400)).toBe(29);
      context.fillText('2021-10-22', 20, 20);
      const current = value.probe.snapshot(value.canvas);
      expect(current.epoch).toBe(old.epoch + 1);
      expect(current.draws).toHaveLength(1);
      expect(current.draws[0].x).toBe(20);
      expect(current.draws[0].epoch).toBe(current.epoch);
      expect(current.draws[0].seq).toBeGreaterThan(current.frame!.seq);
      expect(current.frame).toMatchObject({
        complete: true,
        cleared_pixels: 240000,
        alpha_nonzero: 0,
      });
    } finally {
      value.probe.restore();
    }
    expect(value.Context.prototype.clearRect).toBe(value.originalClear);
  });

  it('never lends a prior full clear to a partial or not-actually-empty clear', () => {
    const value = harness();
    const context = new value.Context(value.canvas);
    try {
      context.clearRect(0, 0, 600, 400);
      context.fillText('old', 10, 20);
      context.clearRect(0, 0, 100, 100);
      expect(value.probe.snapshot(value.canvas).frame?.complete).toBe(false);
      expect(value.probe.snapshot(value.canvas).draws).toEqual([]);
      context.unclearedInk = true;
      context.clearRect(0, 0, 600, 400);
      expect(value.probe.snapshot(value.canvas).frame).toMatchObject({
        complete: false,
        alpha_nonzero: 1,
      });
    } finally {
      value.probe.restore();
    }
  });

  it('preserves native clear exceptions and isolates post-native pixel read failure', () => {
    const value = harness();
    const context = new value.Context(value.canvas);
    try {
      context.shouldThrow = true;
      expect(() => context.clearRect(0, 0, 600, 400)).toThrow(value.nativeFailure);
      expect(value.probe.snapshot(value.canvas).observation_errors).toBe(0);
      expect(value.probe.snapshot(value.canvas).frame).toBeNull();
      context.shouldThrow = false;
      context.pixelThrows = true;
      expect(context.clearRect(0, 0, 600, 400)).toBe(29);
      expect(value.probe.snapshot(value.canvas).observation_errors).toBe(1);
      expect(value.probe.snapshot(value.canvas).frame).toBeNull();
    } finally {
      value.probe.restore();
    }
    expect(value.Context.prototype.clearRect).toBe(value.originalClear);
  });
});
