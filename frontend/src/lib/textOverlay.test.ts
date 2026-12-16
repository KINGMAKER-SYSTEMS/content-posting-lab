import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { captureTextOverlay, type TextOverlayConfig } from './textOverlay';

class RecordingContext {
  font = '';
  textAlign = '';
  textBaseline = '';
  strokeStyle = '';
  fillStyle = '';
  lineWidth = 0;
  lineJoin = '';
  miterLimit = 0;
  imageSmoothingEnabled = false;
  imageSmoothingQuality = '';
  draws: Array<{
    operation: 'stroke' | 'fill';
    text: string;
    x: number;
    y: number;
    font: string;
    color: string;
    lineWidth: number;
    textAlign: string;
    textBaseline: string;
  }> = [];

  // Each character occupies half the current font size, including spaces.
  measureText = vi.fn((text: string) => ({
    width: text.length * Number(this.font.match(/([\d.]+)px/)![1]) / 2,
  }));

  private record(operation: 'stroke' | 'fill', text: string, x: number, y: number) {
    this.draws.push({
      operation, text, x, y, font: this.font,
      color: operation === 'stroke' ? this.strokeStyle : this.fillStyle,
      lineWidth: this.lineWidth,
      textAlign: this.textAlign,
      textBaseline: this.textBaseline,
    });
  }

  strokeText = vi.fn((text: string, x: number, y: number) => this.record('stroke', text, x, y));
  fillText = vi.fn((text: string, x: number, y: number) => this.record('fill', text, x, y));
}

const config: TextOverlayConfig = {
  caption: 'caption', x: 50, y: 50, fontSize: 20,
  fontFile: 'TikTokSans16pt-Bold.ttf', maxWidthPct: 30,
};
const font = "700 60px 'tt-TikTokSans16pt-Bold', sans-serif";
const originalFonts = Object.getOwnPropertyDescriptor(document, 'fonts');

let context: RecordingContext;
let canvases: HTMLCanvasElement[];
const loadFont = vi.fn().mockResolvedValue([]);

beforeEach(() => {
  context = new RecordingContext();
  canvases = [];
  loadFont.mockClear();
  Object.defineProperty(document, 'fonts', {
    configurable: true, value: { load: loadFont },
  });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext')
    .mockReturnValue(context as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, 'toDataURL').mockImplementation(function (this: HTMLCanvasElement) {
    canvases.push(this);
    return `data:image/png;base64,recorded-${this.width}x${this.height}`;
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  if (originalFonts) Object.defineProperty(document, 'fonts', originalFonts);
  else Reflect.deleteProperty(document, 'fonts');
});

describe('captureTextOverlay', () => {
  it('exports a 1080x1920 PNG with wrapped text, explicit newlines and scaled styles', async () => {
    const result = await captureTextOverlay({
      ...config,
      caption: '  Alpha beta gamma\n\nDelta epsilon  ',
      videoWidth: 540, videoHeight: 640,
      lineHeight: 1.25, strokeWidth: 2.5,
      fontColor: '#12AB34', strokeColor: '#654321',
    });

    expect(result).toBe('data:image/png;base64,recorded-1080x1920');
    expect(canvases).toHaveLength(1);
    expect(canvases[0].width).toBe(1080);
    expect(canvases[0].height).toBe(1920);
    expect(canvases[0].toDataURL).toHaveBeenCalledWith('image/png');
    expect(loadFont).toHaveBeenCalledWith(font);
    expect(context.measureText).toHaveBeenCalledWith('Alpha beta gamma');
    expect(context.draws).toEqual([
      ['Alpha beta', 810], ['gamma', 885], ['', 960], ['Delta', 1035], ['epsilon', 1110],
    ].flatMap(([text, y]) => [
      { operation: 'stroke', text, x: 540, y, font, color: '#654321', lineWidth: 7.5,
        textAlign: 'center', textBaseline: 'middle' },
      { operation: 'fill', text, x: 540, y, font, color: '#12AB34', lineWidth: 7.5,
        textAlign: 'center', textBaseline: 'middle' },
    ]));
    expect(context.lineJoin).toBe('round');
    expect(context.miterLimit).toBe(2);
  });

  it('scales stroke by width when the horizontal scale exceeds the vertical scale', async () => {
    await captureTextOverlay({
      ...config, videoWidth: 360, videoHeight: 960, strokeWidth: 2.5,
    });

    const expectedFont = "700 40px 'tt-TikTokSans16pt-Bold', sans-serif";
    expect(loadFont).toHaveBeenCalledWith(expectedFont);
    expect(context.draws).toEqual([
      { operation: 'stroke', text: 'caption', x: 540, y: 960, font: expectedFont,
        color: '#000000', lineWidth: 7.5, textAlign: 'center', textBaseline: 'middle' },
      { operation: 'fill', text: 'caption', x: 540, y: 960, font: expectedFont,
        color: '#FFFFFF', lineWidth: 7.5, textAlign: 'center', textBaseline: 'middle' },
    ]);
  });

  it.each([
    [0, 216], [10, 216], [50, 540], [90, 864], [100, 864],
  ])('clamps x=%s to %s while retaining default styling and line spacing', async (x, expectedX) => {
    await captureTextOverlay({ ...config, caption: 'left\nright', x, y: 25, maxWidthPct: 40 });

    expect(context.strokeText.mock.calls).toEqual([
      ['left', expectedX, 453], ['right', expectedX, 507],
    ]);
    expect(context.fillText.mock.calls).toEqual(context.strokeText.mock.calls);
    expect(context.draws).toHaveLength(4);
    for (const draw of context.draws) {
      expect(draw.font).toBe("700 50px 'tt-TikTokSans16pt-Bold', sans-serif");
      expect(draw.lineWidth).toBe(10);
      expect(draw.color).toBe(draw.operation === 'stroke' ? '#000000' : '#FFFFFF');
    }
  });

  it.each(['', '   ', '\n\t \n'])('returns null without drawing for whitespace-only caption %j', async (caption) => {
    expect(await captureTextOverlay({ ...config, caption })).toBeNull();
    expect(loadFont).not.toHaveBeenCalled();
    expect(HTMLCanvasElement.prototype.getContext).not.toHaveBeenCalled();
    expect(context.measureText).not.toHaveBeenCalled();
    expect(context.strokeText).not.toHaveBeenCalled();
    expect(context.fillText).not.toHaveBeenCalled();
    expect(HTMLCanvasElement.prototype.toDataURL).not.toHaveBeenCalled();
  });
});
