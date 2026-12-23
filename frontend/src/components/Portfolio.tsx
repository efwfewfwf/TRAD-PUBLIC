import { useEffect, useRef, useState } from 'react';
import { ColorType, createChart, LineSeries, PriceScaleMode, type UTCTimestamp } from 'lightweight-charts';
import { ArrowUpRight, X } from 'lucide-react';
import type { ChartPalette } from '../theme/chartTheme';
import { csv } from './download';
import { MarketPicker } from './MarketPicker';
import { frames, market, number, pct, request, symbol, tone, type Catalog, type Program, type Settings } from './studio';

const starters: Record<string, string[]> = {
  '加密貨幣': ['BTC', 'ETH', 'SOL', 'BNB', 'XRP', 'DOGE'],
  '永續合約': ['PERP:BTC/USDT', 'PERP:ETH/USDT', 'PERP:SOL/USDT'],
  '台股': ['0050.TW', '2330.TW', '2317.TW', '2454.TW', '2308.TW', '2881.TW'],
  '美股': ['SPY', 'QQQ', 'AAPL', 'MSFT', 'NVDA', 'TSLA'],
};
interface Stats { sharpe: number; cagr: number; vol: number; drawdown: number; total: number }
type Matrix={observations:number; cells:(number|null)[][]};
interface PortfolioReport {
  strategy_matrix:Matrix; benchmark_matrix:Matrix;
  times: number[]; equity: number[]; benchmark: number[]; start: number; offline: boolean; currency: string;
  strategy_stats: Stats; benchmark_stats: Stats; corr: number; benchmark_corr: number;
  years: { year: number; ret: number; bh: number }[];
  assets: { asset: string; symbol: string; offline: boolean; start: number; sharpe: number; net: number;
    drawdown: number; benchmark: number; trades: number }[];
}
const date = (ts: number) => new Date(ts).toISOString().slice(0, 10);

function EquityChart({ r, palette, tf }: { r: PortfolioReport; palette: ChartPalette; tf: string }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const chart = createChart(box.current!, {
      autoSize: true,
      layout: { background: { type: ColorType.Solid, color: palette.background }, textColor: palette.text },
      grid: { vertLines: { color: palette.gridVert }, horzLines: { color: palette.gridHorz } },
      rightPriceScale: { mode: PriceScaleMode.Logarithmic, borderColor: palette.border },
      timeScale: {
        timeVisible: tf !== '1d', secondsVisible: false, borderColor: palette.border,
        fixLeftEdge: true, fixRightEdge: true, minBarSpacing: 0.04, lockVisibleTimeRangeOnResize: true,
      },
      localization: { locale: 'zh-TW', priceFormatter: (v: number) => pct(v - 1) },
    });
    const time = [r.start, ...r.times].map(t => (t / 1000) as UTCTimestamp);
    for (const [values, color, title] of [[r.benchmark, palette.benchmarkEquity, '等權持有'], [r.equity, palette.ema20, '策略組合']] as const) {
      chart.addSeries(LineSeries, { color, title, lineWidth: 2, priceLineVisible: false })
        .setData([1, ...values].map((value, i) => ({ time: time[i], value })));
    }
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [r, palette, tf]);
  return <div className="chart-shell portfolio-chart" ref={box} aria-label="組合資產曲線（對數座標）"/>;
}

function Correlations({report}:{report:PortfolioReport}){
  const [hold,setHold]=useState(false);
  const data=hold?report.benchmark_matrix:report.strategy_matrix;
  const labels=report.assets.map(a=>a.symbol);
  return <section className="block-panel">
    <div className="row">
      <h3>報酬相關矩陣</h3>
      <button className="control" aria-pressed={!hold} onClick={()=>setHold(false)}>策略報酬</button>
      <button className="control" aria-pressed={hold} onClick={()=>setHold(true)}>持有報酬</button>
      <button className="control ml-auto" onClick={()=>csv(hold?'hold-correlation':'strategy-correlation',[
        ['標的',...labels],...data.cells.map((row,i)=>[labels[i],...row.map(x=>x??'')])])}>匯出矩陣 CSV</button>
    </div>
    <p>使用全部標的共同的 {data.observations} 期報酬。藍色接近 +1，橘色接近 −1，數值越靠近 0 表示線性相關越弱。少於 3 期或報酬無變化時顯示「—」。</p>
    <div className="overflow-auto mt-3"><table className="w-full whitespace-nowrap text-xs matrix" aria-label="報酬相關矩陣">
      <thead><tr><th>標的</th>{labels.map(name=><th key={name}>{name}</th>)}</tr></thead>
      <tbody>{data.cells.map((row,i)=><tr key={i}><th>{labels[i]}</th>
        {row.map((v,j)=><td key={j} style={{background:v===null?'':i===j?'var(--bg-elevated)':
          'rgba('+(v>0?'72,113,240,':'244,134,30,')+Math.abs(v)*.48+')'}}>{v===null?'—':number(v)}</td>)}
      </tr>)}</tbody>
    </table></div>
  </section>;
}

export function Portfolio({ catalog, asset, program, settings, tf, count, dates, palette, switchMarket, openChart }: {
  catalog: Catalog; asset: string; program: Program; settings: Settings; tf: string; count: number | null;
  dates: { start_date: string; end_date: string } | null;
  palette: ChartPalette; switchMarket: (asset: string) => void; openChart: (asset: string) => void;
}) {
  const group = market(asset);
  const key='trad.portfolio.'+group;
  const [assets, setAssets] = useState<string[]>(()=>{
    try{
      const items=JSON.parse(localStorage.getItem(key)??'null');
      if(Array.isArray(items)&&items.length>=2&&items.length<=8&&new Set(items).size===items.length&&
        items.every(k=>typeof k==='string'&&catalog.assets[k]&&market(k)===group))return items;
    }catch{/* Use default basket */}
    return starters[group];
  });
  const [report, setReport] = useState<PortfolioReport | null>(null);
  const [error, setError] = useState('');
  useEffect(() => {
    setReport(null); setError('');
    if (assets.length < 2) return;
    const controller = new AbortController();
    request<PortfolioReport>('portfolio', { ...settings, ...dates, online: true, timeframe: tf, count, asset, program, csv: null, assets },
      controller.signal)
      .then(r => {
        if (controller.signal.aborted) return;
        setReport(r);
        try{localStorage.setItem(key,JSON.stringify(assets))}catch{/* Use session only */}
      })
      .catch(err => { if (!controller.signal.aborted) setError(String(err)) });
    return () => controller.abort();
  }, [assets, asset, settings, tf, count, dates, program]);

  const add = (key: string) => {
    if (market(key) !== group) switchMarket(key);
    else if (!assets.includes(key) && assets.length < 8) setAssets([...assets, key]);
  };
  const s = report?.strategy_stats, b = report?.benchmark_stats;
  return <div className="portfolio space-y-3">
    <section>
      <div className="row justify-between">
        <div className="row">
          <h2>投資組合</h2>
          <span className="text-secondary">等權重 · {assets.length} 檔 · {frames[tf]}</span>
        </div>
        <div className="row ml-auto">
          <button className="control" onClick={()=>setAssets(starters[group])}>還原預設組合</button>
          <MarketPicker assets={catalog.assets} asset={assets.at(-1) ?? asset} choose={add}
            label={assets.length === 8 ? '已滿 8 檔' : '加入標的'} disabled={assets.length === 8}/>
        </div>
      </div>
      <div className="row mt-2">
        {assets.map(k => <span key={k} className="holding">{symbol(k)}
          <button aria-label={'移除 ' + symbol(k)} disabled={assets.length <= 2} onClick={() => setAssets(assets.filter(a => a !== k))}><X size={14}/></button>
        </span>)}
      </div>
    </section>
    {error ? <div role="alert" className="block-panel text-warn">{error}</div> :
     !report || !s || !b ? <div className="block-panel text-secondary" role="status">正在回測 {assets.length} 個標的…</div> : <>
      <div className="review">
        <section className="min-w-0 flex flex-col">
          <div className="row justify-between text-secondary">
            <h3 className="font-semibold text-primary">{program.title} · 累計報酬</h3>
            <span>{date(report.start)} 至 {date(report.times.at(-1)!)} · {report.currency}{report.offline ? ' · 含離線快照' : ''}</span>
          </div>
          <div className="row my-2 gap-x-6 text-secondary">
            <div className="row price-line">
              <i style={{ background: palette.ema20 }}/>策略組合
              <b className={tone(s.total)}>{pct(s.total)}</b>
            </div>
            <div className="row">
              <i style={{ background: palette.benchmarkEquity }}/>等權持有
              <strong className="text-primary text-lg font-medium">{pct(b.total)}</strong>
            </div>
          </div>
          <EquityChart r={report} palette={palette} tf={tf}/>
        </section>
        <aside className="block-panel stats">
          <h3>組合績效</h3>
          <div className="grid grid-cols-2 gap-2 my-3">
            <div>夏普比率 Sharpe<b>{number(s.sharpe)}</b>等權持有 {number(b.sharpe)}</div>
            <div>最大回撤<b className="text-down">{pct(s.drawdown)}</b>等權持有 {pct(b.drawdown)}</div>
            <div>年化報酬<b className={tone(s.cagr)}>{pct(s.cagr)}</b>等權持有 {pct(b.cagr)}</div>
            <div>年化波動<b>{pct(s.vol).replace('+', '')}</b>等權持有 {pct(b.vol).replace('+', '')}</div>
          </div>
          <div className="row justify-between border-t border-subtle py-2.5">
            平均相關係數<strong>{number(report.corr)}</strong>
            <span>等權持有 {number(report.benchmark_corr)}</span>
          </div>
          <p>每檔獨立回測，策略組合與等權持有都在每根 K 棒結束後調回相同權重，未計再平衡成本。</p>
          <p>標的間的報酬相關性越低，分散效果通常越好。只選用仍在交易的標的可能有存活者偏差。</p>
        </aside>
      </div>
      <div className="grid gap-3 lg:grid-cols-[minmax(0,1.8fr)_minmax(0,1fr)]">
        <section className="block-panel min-w-0">
          <h3>各標的績效</h3>
          <div className="overflow-auto mt-3"><table className="w-full whitespace-nowrap text-xs tabular">
            <thead><tr>{['標的', '起始', 'Sharpe', '淨報酬', '買入持有', '最大回撤', '交易數'].map(h => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{report.assets.map(a => <tr key={a.asset}>
              <td><button className="inline-flex items-center gap-1 text-accent font-semibold hover:underline"
                aria-label={'復盤 '+a.symbol} onClick={()=>openChart(a.asset)}>
                {a.symbol}<ArrowUpRight size={14}/>
              </button>{a.offline ? ' · 快照' : ''}</td><td>{date(a.start)}</td><td>{number(a.sharpe)}</td>
              <td className={tone(a.net)}>{pct(a.net)}</td><td className={tone(a.benchmark)}>{pct(a.benchmark)}</td>
              <td className="text-down">{pct(-Math.abs(a.drawdown))}</td><td>{a.trades}</td></tr>)}</tbody>
          </table></div>
        </section>
        <section className="block-panel min-w-0">
          <h3>分年報酬</h3>
          <div className="overflow-auto mt-3"><table className="w-full whitespace-nowrap text-xs tabular">
            <thead><tr>{['年度', '策略組合', '等權持有'].map(h => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{report.years.map(y => <tr key={y.year}>
              <td>{y.year}</td><td className={tone(y.ret)}>{pct(y.ret)}</td><td className={tone(y.bh)}>{pct(y.bh)}</td></tr>)}</tbody>
          </table></div>
        </section>
      </div>
      <Correlations report={report}/>
    </>}
  </div>;
}
