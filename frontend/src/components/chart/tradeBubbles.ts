import type {
  AutoscaleInfo,
  IChartApi,
  IPrimitivePaneRenderer,
  IPrimitivePaneView,
  ISeriesApi,
  ISeriesPrimitive,
  SeriesAttachedParameter,
  Time,
  UTCTimestamp,
} from 'lightweight-charts';

type DrawTarget = Parameters<IPrimitivePaneRenderer['draw']>[0];

/**
 * One trade bubble: a big circle with "B" or "S" drawn next to a candle.
 * `action` is what the order did (BUY or SELL), not the position direction,
 * so closing a long is an "S" and closing a short is a "B".
 */
export interface TradeBubble {
  time: number;
  action: 'BUY' | 'SELL';
  /** Entry bubbles are filled; exit bubbles are drawn as a ring. */
  kind: 'entry' | 'exit';
  /** Anchor price: the bar's low for bubbles below the bar, the high for bubbles above. */
  anchorPrice: number;
  position: 'above' | 'below';
  color: string;
  /** Optional small caption beside the circle, such as "+3.2%". */
  caption?: string;
}

export interface TradeBubbleStyle {
  textOnFill: string;
  ringFill: string;
  captionColor: string;
}

const RADIUS = 11;
const GAP = 8;
const STACK = RADIUS * 2 + 3;

interface PlacedBubble {
  x: number;
  y: number;
  bubble: TradeBubble;
}

class BubbleRenderer implements IPrimitivePaneRenderer {
  private readonly placed: PlacedBubble[];
  private readonly style: TradeBubbleStyle;

  constructor(placed: PlacedBubble[], style: TradeBubbleStyle) {
    this.placed = placed;
    this.style = style;
  }

  draw(target: DrawTarget): void {
    target.useMediaCoordinateSpace(({ context: ctx }) => {
      ctx.save();
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      for (const { x, y, bubble } of this.placed) {
        const filled = bubble.kind === 'entry';
        ctx.beginPath();
        ctx.arc(x, y, RADIUS, 0, Math.PI * 2);
        ctx.fillStyle = filled ? bubble.color : this.style.ringFill;
        ctx.fill();
        ctx.lineWidth = 2;
        ctx.strokeStyle = bubble.color;
        ctx.stroke();

        ctx.font = '700 12px "IBM Plex Sans", Inter, sans-serif';
        ctx.fillStyle = filled ? this.style.textOnFill : bubble.color;
        ctx.fillText(bubble.action === 'BUY' ? 'B' : 'S', x, y + 0.5);

        if (bubble.caption) {
          ctx.font = '600 10px "IBM Plex Sans", Inter, sans-serif';
          ctx.textAlign = 'left';
          ctx.fillStyle = bubble.color;
          ctx.fillText(bubble.caption, x + RADIUS + 3, y + 0.5);
          ctx.textAlign = 'center';
        }
      }
      ctx.restore();
    });
  }
}

class BubblePaneView implements IPrimitivePaneView {
  private readonly source: TradeBubblesPrimitive;
  private placed: PlacedBubble[] = [];

  constructor(source: TradeBubblesPrimitive) {
    this.source = source;
  }

  update(): void {
    this.placed = this.source.layout();
  }

  zOrder(): 'top' {
    return 'top';
  }

  renderer(): IPrimitivePaneRenderer | null {
    return this.placed.length > 0 ? new BubbleRenderer(this.placed, this.source.style) : null;
  }
}

/**
 * Series primitive that draws big circled B / S trade markers on the candlestick series.
 * Built-in series markers cannot put text inside the shape, which is why this exists.
 */
export class TradeBubblesPrimitive implements ISeriesPrimitive<Time> {
  style: TradeBubbleStyle;
  private bubbles: { bubble: TradeBubble; index: number; offset: number }[] = [];
  private chart: IChartApi | null = null;
  private series: ISeriesApi<'Candlestick'> | null = null;
  private requestUpdate: (() => void) | null = null;
  private readonly views: BubblePaneView[];

  constructor(style: TradeBubbleStyle) {
    this.style = style;
    this.views = [new BubblePaneView(this)];
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi;
    this.series = param.series as ISeriesApi<'Candlestick'>;
    this.requestUpdate = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.series = null;
    this.requestUpdate = null;
  }

  setBubbles(bubbles: TradeBubble[], style?: TradeBubbleStyle): void {
    // The caller rebuilds markers after setData, including when older bars are prepended.
    const scale = this.chart?.timeScale();
    const stackCount = new Map<string, number>();
    this.bubbles = [];
    for (const bubble of bubbles) {
      const index = scale?.timeToIndex(bubble.time as UTCTimestamp);
      if (index == null) continue;
      const key = `${index}:${bubble.position}`;
      const level = stackCount.get(key) ?? 0;
      stackCount.set(key, level + 1);
      this.bubbles.push({ bubble, index, offset: GAP + RADIUS + level * STACK });
    }
    if (style) this.style = style;
    this.requestUpdate?.();
  }

  updateAllViews(): void {
    for (const v of this.views) v.update();
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return this.views;
  }

  /** Reserve space only on the sides occupied by visible trades. */
  autoscaleInfo(start: number, end: number): AutoscaleInfo | null {
    const margins = { above: 0, below: 0 };
    for (const { bubble, index, offset } of this.bubbles) {
      if (index < start || index > end) continue;
      const side = bubble.position;
      margins[side] = Math.max(margins[side], offset + RADIUS + 2);
    }
    return margins.above || margins.below ? { priceRange: null, margins } : null;
  }

  /** Converts bubbles to pixel positions; bubbles on the same bar and side stack outward. */
  layout(): PlacedBubble[] {
    if (!this.chart || !this.series) return [];
    const timeScale = this.chart.timeScale();
    const out: PlacedBubble[] = [];
    for (const { bubble, offset } of this.bubbles) {
      const x = timeScale.timeToCoordinate(bubble.time as UTCTimestamp);
      const anchorY = this.series.priceToCoordinate(bubble.anchorPrice);
      if (x === null || anchorY === null) continue;
      out.push({ x, y: bubble.position === 'above' ? anchorY - offset : anchorY + offset, bubble });
    }
    return out;
  }
}
