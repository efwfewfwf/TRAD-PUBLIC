import { useEffect, useRef, useState } from 'react';
import { ColorType, createChart, LineSeries, PriceScaleMode, type UTCTimestamp } from 'lightweight-charts';
import { X } from 'lucide-react';
import type { ChartPalette } from '../theme/chartTheme';
import { MarketPicker } from './MarketPicker';
import { frames, market, number, pct, request, symbol, tone, type Catalog, type Program, type Settings } from './studio';

const starters: Record<string, string[]> = {
  '加密貨幣': ['BTC', 'ETH', 'SOL', 'BNB', 'XRP', 'DOGE'],
  '永續合約': ['PERP:BTC/USDT', 'PERP:ETH/USDT', 'PERP:SOL/USDT'],
  '台股': ['0050.TW', '2330.TW', '2317.TW', '2454.TW', '2308.TW', '2881.TW'],
  '美股': ['SPY', 'QQQ', 'AAPL', 'MSFT', 'NVDA', 'TSLA'],
};
interface Stats { sharpe: number; cagr: number; vol: number; drawdown: number; total: number }
interface PortfolioReport {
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
      timeScale: { timeVisible: tf !== '1d', borderColor: palette.border, fixLeftEdge: true, fixRightEdge: true },
      localization: { locale: 'zh-TW', priceFormatter: (v: number) => pct(v - 1) },
    });
    const time = r.times.map(t => (t / 1000) as UTCTimestamp);
    for (const [values, color, title] of [[r.benchmark, palette.ma99, '等權持有'], [r.equity, palette.ema20, '策略組合']] as const) {
      chart.addSeries(LineSeries, { color, title, lineWidth: 2, priceLineVisible: false })
        .setData(values.map((value, i) => ({ time: time[i], value })));
    }
    chart.timeScale().fitContent();
    return () => chart.remove();
  }, [r, palette, tf]);
  return <div className="chart-shell" style={{ height: 380 }} ref={box} aria-label="組合資產曲線（對數座標）"/>;
}

export function Portfolio({ catalog, asset, program, settings, tf, count, dates, palette, switchMarket }: {
  catalog: Catalog; asset: string; program: Program; settings: Settings; tf: string; count: number | null;
  dates: { start_date: string; end_date: string } | null;
  palette: ChartPalette; switchMarket: (asset: string) => void;
}) {
  const group = market(asset);
  const [assets, setAssets] = useState(starters[group]);
  const [report, setReport] = useState<PortfolioReport | null>(null);
  const [error, setError] = useState('');
  useEffect(() => setAssets(starters[group]), [group]);
  useEffect(() => {
    setReport(null); setError('');
    if (assets.length < 2) return;
    const controller = new AbortController();
    request<PortfolioReport>('portfolio', { ...settings, ...dates, online: true, timeframe: tf, count, asset, program, csv: null, assets },
      controller.signal)
      .then(r => { if (!controller.signal.aborted) setReport(r) })
      .catch(err => { if (!controller.signal.aborted) setError(String(err)) });
    return () => controller.abort();
  }, [assets, settings, tf, count, dates, program]);

  const add = (key: string) => {
    if (market(key) !== group) switchMarket(key);
    else if (!assets.includes(key) && assets.length < 8) setAssets([...assets, key]);
  };
  const s = report?.strategy_stats, b = report?.benchmark_stats;
  return <div className="space-y-3">
    <section className="block-panel row">
      <strong>等權重組合 · {group} · {frames[tf]}</strong>
      {assets.map(k => <span key={k} className="control">{symbol(k)}
        <button aria-label={'移除 ' + symbol(k)} disabled={assets.length <= 2} onClick={() => setAssets(assets.filter(a => a !== k))}><X size={13}/></button>
      </span>)}
      {assets.length < 8 && <MarketPicker assets={catalog.assets} asset={assets.at(-1) ?? asset} choose={add} label="＋ 加入標的"/>}
      <span className="ml-auto text-secondary">{program.title} · 每檔各自回測，報酬每根 K 棒等權平均</span>
    </section>
    {error ? <div role="alert" className="block-panel text-warn">{error}</div> :
     !report || !s || !b ? <div className="block-panel text-secondary" role="status">正在回測 {assets.length} 個標的…</div> : <>
      <div className="review">
        <EquityChart r={report} palette={palette} tf={tf}/>
        <aside className="block-panel stats">
          <h3>組合績效</h3>
          <p>{date(report.times[0])} 至 {date(report.times.at(-1)!)}{report.offline ? ' · 含離線快照' : ''}</p>
          <div className="grid grid-cols-2 gap-2 my-3">
            <div>策略組合 Sharpe<b>{number(s.sharpe)}</b>等權持有 {number(b.sharpe)}</div>
            <div>最大回撤<b className="text-down">{pct(s.drawdown)}</b>等權持有 {pct(b.drawdown)}</div>
            <div>年化報酬<b className={tone(s.cagr)}>{pct(s.cagr)}</b>等權持有 {pct(b.cagr)}</div>
            <div>年化波動<b>{pct(s.vol).replace('+', '')}</b>等權持有 {pct(b.vol).replace('+', '')}</div>
          </div>
          {[
            ['總報酬（策略 / 等權持有）', pct(s.total) + ' / ' + pct(b.total)],
            ['平均相關（策略 / 持有）', number(report.corr) + ' / ' + number(report.benchmark_corr)],
          ].map(([label, value]) => <div key={label} className="row justify-between border-t border-subtle py-2.5">{label}<strong>{value}</strong></div>)}
          <p>等權持有＝同樣標的等權買進、每根 K 棒再平衡。策略報酬的相關越低於持有，分散效果越大。組合每根 K 棒再平衡，未計再平衡成本；只含目前仍在交易的標的，可能有存活者偏差。</p>
        </aside>
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        <section className="block-panel min-w-0">
          <h3>各標的（單獨回測）</h3>
          <div className="overflow-auto mt-3"><table className="w-full whitespace-nowrap text-xs tabular">
            <thead><tr>{['標的', '起始', 'Sharpe', '淨報酬', '買入持有', '最大回撤', '交易數'].map(h => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{report.assets.map(a => <tr key={a.asset}>
              <td><b>{a.symbol}</b>{a.offline ? ' · 快照' : ''}</td><td>{date(a.start)}</td><td>{number(a.sharpe)}</td>
              <td className={tone(a.net)}>{pct(a.net)}</td><td className={tone(a.benchmark)}>{pct(a.benchmark)}</td>
              <td className="text-down">{pct(-Math.abs(a.drawdown))}</td><td>{a.trades}</td></tr>)}</tbody>
          </table></div>
        </section>
        <section className="block-panel min-w-0">
          <h3>分年報酬</h3>
          <div className="overflow-auto mt-3"><table className="w-full whitespace-nowrap text-xs tabular">
            <thead><tr>{['年', '策略組合', '等權持有'].map(h => <th key={h}>{h}</th>)}</tr></thead>
            <tbody>{report.years.map(y => <tr key={y.year}>
              <td>{y.year}</td><td className={tone(y.ret)}>{pct(y.ret)}</td><td className={tone(y.bh)}>{pct(y.bh)}</td></tr>)}</tbody>
          </table></div>
        </section>
      </div>
    </>}
  </div>;
}
