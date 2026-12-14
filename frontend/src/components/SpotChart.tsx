import { useEffect, useRef, useState } from 'react';
import {
  CandlestickSeries, ColorType, createChart, HistogramSeries, LineSeries,
  type IChartApi, type LogicalRange, type UTCTimestamp,
} from 'lightweight-charts';
import { frames } from './studio';
import { RotateCcw } from 'lucide-react';
import type { ChartPalette } from '../theme/chartTheme';
import { TradeBubblesPrimitive, type TradeBubble } from './chart/tradeBubbles';

export interface Candle {
  [name: string]: unknown;
  hist: number | null;
  ts_event: number;
  ts_init: number;
  time: UTCTimestamp;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  actions: ('BUY' | 'SELL')[];
}

const overlayNames = { ma: '策略線', sma20: 'MA 20', ema20: 'EMA 20', boll: 'BOLL', volume: '成交量', marks: '買賣點' };
const paneNames = { MACD: 'MACD (12, 26, 9)', RSI: 'RSI (14)', KDJ: 'KDJ (9, 3, 3)' };
export const initialView = {
  ma: true, sma20: false, ema20: true, boll: false, volume: true, marks: true,
  pane: 'MACD' as string | null, extra: '',
};
type View = typeof initialView;
type Line = { key: string; label: string; color: string; pane: number };

function visibleLines(view: View, p: ChartPalette, custom: {key:string;overlay:boolean}[]): Line[] {
  const lines: Line[] = [];
  if (view.ma) custom.filter(s=>s.overlay).forEach((s,i)=>lines.push({
    key:s.key,label:s.key, color:p.overlays[i%p.overlays.length],pane:0,
  }));
  if (view.extra==='dc') {
    lines.push({key:'dcHigh',label:'DC 上軌',color:p.donchian,pane:0},{key:'dcLow',label:'DC 下軌',color:p.donchian,pane:0});
  } else if (view.extra) lines.push({key:view.extra,label:view.extra==='hma'?'HMA 20':'Supertrend',color:p.supertrend,pane:0});
  if (view.pane && !(view.pane in paneNames)) {
    lines.push({key:view.pane,label:view.pane.toUpperCase(),color:p.oscillators[0],pane:1});
  }
  if (view.sma20) lines.push({ key: 'sma20', label: 'MA 20', color: p.ma7, pane: 0 });
  if (view.ema20) lines.push({ key: 'ema20', label: 'EMA 20', color: p.ema20, pane: 0 });
  if (view.boll) lines.push(
    { key: 'upper', label: '上軌', color: p.bollUpper, pane: 0 },
    { key: 'mid', label: '中軌', color: p.bollMid, pane: 0 },
    { key: 'lower', label: '下軌', color: p.bollLower, pane: 0 },
  );
  if (view.pane === 'MACD') lines.push(
    { key: 'dif', label: 'DIF', color: p.macdDif, pane: 1 },
    { key: 'dea', label: 'DEA', color: p.macdDea, pane: 1 },
  );
  if (view.pane === 'RSI') lines.push({ key: 'rsi', label: 'RSI 14', color: p.rsi14, pane: 1 });
  if (view.pane === 'KDJ') lines.push(
    { key: 'k', label: 'K', color: p.kdjK, pane: 1 },
    { key: 'd', label: 'D', color: p.kdjD, pane: 1 },
    { key: 'j', label: 'J', color: p.kdjJ, pane: 1 },
  );
  return lines;
}

export const dateOf = (bar: Candle,tf='1d') => new Date(bar.ts_event).toISOString().slice(0,tf==='1d'?10:16).replace('T',' ');


function recent(chart: IChartApi, count: number) {
  const visible = Math.min(150, Math.max(32, Math.floor(chart.timeScale().width() / 7)));
  chart.timeScale().setVisibleLogicalRange({ from: count - visible, to: count + 5 });
}

export function SpotChart({ fitRange, live,tf,bars, palette, custom, view, setView, focus, symbol, replay, precision }: {
  fitRange: boolean;
  live?:Candle;tf:string;bars: Candle[]; palette: ChartPalette; custom: {key:string;overlay:boolean}[]; focus: {entry:number}|null; symbol:string; replay:boolean; precision:number; view: View; setView: (value: View) => void;
}) {
  const price = new Intl.NumberFormat('en-US',{minimumFractionDigits:2,maximumFractionDigits:precision});
  const container = useRef<HTMLDivElement>(null);
  const api = useRef<IChartApi | null>(null);
  const viewport = useRef<LogicalRange | null>(null);
  const [scale,setScale] = useState(0);
  const [tall,setTall] = useState(false);
  const [hover, setHover] = useState<Candle>();
  const update=useRef<(b:Candle)=>void>(()=>{});
  const last = (!replay && hover && (hover.time===live?.time?live:hover)) || live || bars[bars.length - 1];

  useEffect(() => {
    const chart = createChart(container.current!, {
      autoSize: true,
      layout: {
        background: { type: ColorType.Solid, color: palette.background }, textColor: palette.text,
        panes: { separatorColor: palette.border, separatorHoverColor: palette.crosshair, enableResize: true },
      },
      grid: { vertLines: { color: palette.gridVert }, horzLines: { color: palette.gridHorz } },
      rightPriceScale: { mode:scale, borderColor: palette.border, scaleMargins: { top: 0.09, bottom: view.volume ? 0.21 : 0.09 } },
      timeScale: { timeVisible:tf!=='1d',secondsVisible:false,borderColor: palette.border, minBarSpacing: 0.1, fixLeftEdge: true },
      localization: { locale: 'zh-TW' },
    });
    api.current = chart;
    const candles = chart.addSeries(CandlestickSeries, {
      priceFormat:{type:'price',precision,minMove:10**-precision},
      upColor: palette.up, downColor: palette.down, borderVisible: false,
      wickUpColor: palette.up, wickDownColor: palette.down,
    });
    candles.setData(bars);
    const quiet = { priceLineVisible: false, lastValueVisible: false };
    let volumeUpdate:(b:Candle)=>void=()=>{};
    if (view.volume) {
      const volume = chart.addSeries(HistogramSeries, {
        ...quiet, priceFormat: { type: 'volume' }, priceScaleId: 'volume',
      });
      volumeUpdate=b=>volume.update({time:b.time,value:b.volume,color:b.close>=b.open?palette.upVolume:palette.downVolume});
      volume.priceScale().applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
      volume.setData(bars.map(b => ({
        time: b.time, value: b.volume, color: b.close >= b.open ? palette.upVolume : palette.downVolume,
      })));
    }
    if (view.pane === 'MACD') {
      const histogram = chart.addSeries(HistogramSeries, quiet, 1);
      histogram.setData(bars.map(b => b.hist === null ? { time: b.time } : {
        time: b.time, value: b.hist, color: b.hist >= 0 ? palette.up : palette.down,
      }));
    }
    for (const { key, color, pane } of visibleLines(view, palette, custom)) {
      const line = chart.addSeries(LineSeries, { ...quiet, color, lineWidth: pane === 0 && key.includes('.') ? 2 : 1 }, pane);
      line.setData(bars.map(b => {
        const value = b[key] as number | null;
        return value === null ? { time: b.time } : { time: b.time, value };
      }));
      if (key === 'rsi') {
        for (const threshold of [30, 70]) {
          line.createPriceLine({ price: threshold, color: palette.text, lineWidth: 1, lineStyle: 2 });
        }
      }
    }
    if (view.pane) chart.panes().forEach((pane, index) => pane.setStretchFactor(index === 0 ? 76 : 24));
    if (view.marks) {
      const marks = new TradeBubblesPrimitive({
        textOnFill: palette.bubbleText, ringFill: palette.background, captionColor: palette.text,
      });
      candles.attachPrimitive(marks);
      marks.setBubbles(bars.flatMap(b => b.actions.map((action): TradeBubble => ({
        time:b.time, action, caption: action === 'SELL' && typeof b.percent === 'number'
          ? (b.percent>=0?'+':'')+(b.percent*100).toFixed(1)+'%' : undefined, kind: action === 'BUY' ? 'entry' : 'exit',
        anchorPrice: action === 'BUY' ? b.low : b.high, position: action === 'BUY' ? 'below' : 'above',
        color: action === 'BUY' ? palette.up : palette.down,
      }))));
    }
    if (!replay && viewport.current) chart.timeScale().setVisibleLogicalRange(viewport.current);
    else if (!replay && fitRange) chart.timeScale().fitContent();
    else recent(chart, bars.length);
    const byTime = new Map(bars.map(b => [b.time, b]));
    update.current=b=>{candles.update(b);volumeUpdate(b);byTime.set(b.time,b)};
    chart.subscribeCrosshairMove(e => setHover(typeof e.time === 'number' ? byTime.get(e.time) : undefined));
    return () => {
      viewport.current = chart.timeScale().getVisibleLogicalRange();
      update.current=()=>{};
      api.current = null;
      chart.remove();
    };
  }, [bars, palette, view, custom, replay, scale, precision,tf,fitRange]);
  useEffect(()=>{if(live&&!replay)update.current(live)},[live,bars,palette,view,custom,replay,scale,precision,tf]);

  useEffect(()=>{
    if (!focus || !api.current) return;
    const index=bars.findIndex(b=>b.ts_event===focus.entry);
    if(index>=0){
      api.current.timeScale().setVisibleLogicalRange({from:Math.max(0,index-35),to:index+35});
      container.current?.scrollIntoView({block:'center',behavior:'smooth'});
    }
  },[focus,bars]);

  return (
    <section className="flex flex-1 min-w-0 flex-col bg-surface chart-shell" aria-label={symbol+' '+frames[tf]+' K 線圖'}>
      <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-xs border-b border-subtle">
        <div className="flex gap-1 items-center flex-wrap" role="group" aria-label="主圖指標">
          <strong className="mr-2">{frames[tf]}</strong>
          <span className="text-secondary mr-1">主圖</span>
          {(Object.keys(overlayNames) as (keyof typeof overlayNames)[]).map(key => (
            <button className="control" key={key} aria-pressed={view[key]}
              title={key === 'boll' ? '布林通道（20 日，2 倍標準差）' : overlayNames[key]}
              onClick={() => setView({ ...view, [key]: !view[key] })}>{overlayNames[key]}</button>
          ))}
          <select className="control" aria-label="更多主圖" value={view.extra} onChange={e=>setView({...view,extra:e.target.value})}>
            <option value="">＋ 更多</option><option value="dc">唐奇安通道</option><option value="st">Supertrend</option><option value="hma">HMA 20</option>
          </select>
        </div>
        <div className="flex flex-wrap gap-1 items-center" role="group" aria-label="副圖指標">
          <span className="text-secondary mr-1">副圖</span>
          {(Object.keys(paneNames) as (keyof typeof paneNames)[]).map(key => (
            <button className="control" key={key} aria-pressed={view.pane === key} title={paneNames[key]}
              onClick={() => setView({ ...view, pane: view.pane === key ? null : key })}>{key}</button>
          ))}
          <select className="control max-w-40" aria-label="更多副圖" value={view.pane && !(view.pane in paneNames)?view.pane:''} onChange={e=>setView({...view,pane:e.target.value||null})}>
            <option value="">＋ 更多</option>
            {['atr','adx','cci','mfi','will'].map(key=><option key={key} value={key}>{key==='will'?'威廉 %R':key.toUpperCase()}</option>)}
            {custom.filter(s=>!s.overlay).map(s=><option key={s.key} value={s.key}>{s.key}</option>)}
          </select>
        </div>
        <div className="flex gap-1 flex-wrap">
          {['一般','對數','%'].map((label,i)=><button key={label} className="control" aria-pressed={scale===i} onClick={()=>setScale(i)}>{label}</button>)}
          <button className="control" onClick={()=>setTall(!tall)}>{tall?'還原高度':'加高'}</button>
          <button className="control" onClick={() => api.current?.timeScale().fitContent()}>完整區間</button>
          <button className="control" onClick={() => api.current && recent(api.current, bars.length)}>
            <RotateCcw size={13} />重設視野
          </button>
        </div>
      </div>
      <div className="flex items-center gap-x-3 whitespace-nowrap overflow-x-auto [scrollbar-width:none] text-secondary tabular px-4 py-2 text-xs">
        <strong className="text-primary">{dateOf(last,tf)}{tf!=='1d'?' UTC':''}{last===live?' · 未收盤':''}</strong>
        <span>開 {price.format(last.open)}</span><span>高 {price.format(last.high)}</span>
        <span>低 {price.format(last.low)}</span>
        <span className={last.close >= last.open ? 'text-up' : 'text-down'}>收 {price.format(last.close)}</span>
        {view.volume && <span>量 {price.format(last.volume)}</span>}
        {visibleLines(view, palette, custom).map(({key, label, color}) => (
          <span key={key} className="flex items-center gap-1.5">
            <i className="w-3 h-0.5" style={{background: color}} />{label} {last[key] == null ? '—' : price.format(Number(last[key]))}
          </span>
        ))}
        {view.pane === 'MACD' && last.hist !== null && <span>柱 {price.format(last.hist)}</span>}
      </div>
      <div className="relative flex-1" style={{minHeight:tall?'78vh':'max(385px, calc(100dvh - 360px))'}}><div ref={container} className="absolute inset-0" /></div>
    </section>
  );
}
