import { useState } from 'react';
import { CalendarDays, ChevronLeft, ChevronRight, Play, X } from 'lucide-react';
import { cryptoAsset, frames } from './studio';

export type Dates = { start_date: string; end_date: string };
export interface WindowSettings { tf: string; count: number | null; dates: Dates | null }

function shiftWindow(dates: Dates, step: number): Dates {
  const first = Date.parse(dates.start_date);
  const last = Date.parse(dates.end_date);
  const offset = (last - first + 86400000) * step;
  const shift = (ms: number) => new Date(ms + offset).toISOString().slice(0, 10);
  return { start_date: shift(first), end_date: shift(last) };
}

export function BacktestWindow({ asset, csv, tf, count, dates, years, apply, research }:
  WindowSettings & { asset: string; csv: boolean; years: number; research?:boolean;
    apply: (window: WindowSettings, years: number) => void }) {
  const [expanded, setExpanded] = useState(false);
  const [amount, setAmount] = useState(count?.toString() ?? '');
  const [start, setStart] = useState(dates?.start_date ?? '');
  const [end, setEnd] = useState(dates?.end_date ?? '');
  const today = new Date().toISOString().slice(0, 10);
  const custom = !!(start || end);
  const validCount = Number.isInteger(+amount) && +amount >= 20 && +amount <= 3000;
  const dirty = start !== (dates?.start_date ?? '') || end !== (dates?.end_date ?? '') ||
    amount !== (count?.toString() ?? '');

  function reset(nextYears: number) {
    const nextCount = tf === '1d' ? null : 500;
    setStart(''); setEnd(''); setAmount(nextCount?.toString() ?? '');
    apply({ tf, count: nextCount, dates: null }, nextYears);
  }

  return <form className={'row backtest-window'+(expanded?' expanded':'')} aria-label="回測區間" onSubmit={e => {
    e.preventDefault();
    if (custom) apply({ tf, count: null, dates: { start_date: start, end_date: end } }, years);
    else apply({ tf, count: validCount ? +amount : null, dates: null }, years);
  }}>
    <div className="row">
      <select aria-label="K 線週期" disabled={csv} value={tf} onChange={e => {
        const next = e.target.value;
        if (custom) {
          if (e.currentTarget.form?.checkValidity()) {
            apply({ tf: next, dates: {start_date: start, end_date: end}, count: null }, years);
          } else {
            setExpanded(true);
            const form=e.currentTarget.form;
            requestAnimationFrame(()=>form?.reportValidity());
          }
        } else apply({ tf: next, dates: null, count: validCount ? +amount : 500 }, years);
      }}>
        {Object.entries(frames).filter(([k]) => k !== '4h' || cryptoAsset(asset))
          .map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </select>
      {tf === '1d' && [1, 3, 5].map(y => <button type="button" className="control" key={y}
        aria-pressed={!dates && !count && y === years} onClick={() => reset(y)}>{y} 年</button>)}
      <button type="button" className="control range-toggle" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
        <CalendarDays size={14}/>{expanded?'收合':dirty?'區間待套用':count?count+' 根':dates?'指定日期':'自訂區間'}
      </button>
    </div>
    <div className="row">
      <input aria-label="回測 K 棒根數" placeholder="根數" type="number" min="20" max="3000" step="1"
        required={!custom && tf !== '1d'} value={amount} onChange={e => {
          setAmount(e.target.value); setStart(''); setEnd('');
        }}/>
      <button type="button" className="control" disabled={!validCount} onClick={() => apply({tf, count:+amount, dates:null}, years)}
        aria-pressed={count === Number(amount)}>套用根數</button>
    </div>
    <div className="row dates">
      <span className="text-secondary">日期 (UTC)</span>
      <input aria-label="回測起日" type="date" required={custom} max={today} value={start}
        onChange={e => { setStart(e.target.value); setAmount(''); }}/>
      <span>至</span>
      <input aria-label="回測迄日" type="date" required={custom} min={start || undefined} max={today}
        value={end} onChange={e => { setEnd(e.target.value); setAmount(''); }}/>
    </div>
    <div className="row">
      <button className="control primary" type="submit"><Play size={13}/>{research?"套用區間":"執行回測"}</button>
      {dates && !dirty && <>
        <button type="button" className="control" title="往前移動相同天數"
          onClick={() => apply({tf, count: null, dates: shiftWindow(dates, -1)}, years)}>
          <ChevronLeft size={14}/>前一期</button>
        <button type="button" className="control" title="往後移動相同天數"
          disabled={shiftWindow(dates, 1).end_date > today}
          onClick={() => apply({tf, count: null, dates: shiftWindow(dates, 1)}, years)}>
          後一期<ChevronRight size={14}/></button>
      </>}
      {(custom || dates) && <button className="control" type="button" onClick={() => reset(years)}>
        <X size={13}/>清除日期</button>}
      {dirty && <span className="text-secondary" role="status">區間待套用</span>}
    </div>
  </form>;
}
