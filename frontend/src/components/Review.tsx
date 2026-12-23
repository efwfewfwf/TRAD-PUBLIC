import { csv } from './download';
import { useState } from 'react';
import { ListOrdered, X } from 'lucide-react';
import { number, pct, tone, currency, market, defaults, type Report, type Settings } from './studio';

export function Parameters({asset,settings,apply,close,paper=false,research=false}:{
  asset:string;settings:Settings;apply:(value:Settings)=>void;close:()=>void;paper?:boolean;research?:boolean;
}) {
  const [draft,setDraft]=useState(settings);
  const fields=[
    ['capital','起始本金（'+currency(asset)+'）',100,10000000,1],
    ['cap',market(asset)==='永續合約'?'保證金上限（%）':'倉位上限（%）',1,95,1],
    ['volatility',market(asset)==='永續合約'?'槓桿前年化波動（%）':'目標年化波動（%）',5,25,1],
    ['stop','ATR 停損倍數',1,5,0.1],
    ['take_profit','ATR 停利倍數',1,15,0.1],
    ['cooldown','出場冷卻（根）',1,60,1],
    ['fee_bps','單邊手續費（bps）',10,100,1],
    ['slip_bps','基本滑點（bps）',5,100,1],
  ] as const;
  return <form className="block-panel settings" onSubmit={e=>{ e.preventDefault();apply(draft); }}>
    <div className="row justify-between mb-3"><h3>{paper?'模擬參數':'回測參數'}</h3>
      <button type="button" aria-label="關閉設定" onClick={close}><X size={18}/></button></div>
    {market(asset)==='永續合約' && <label className="row mb-3">逐倉槓桿上限
      <select aria-label="回測參數槓桿上限" value={draft.leverage} onChange={e=>setDraft({...draft,leverage:+e.target.value})}>
        {Array.from({length:20},(_,i)=><option key={i} value={i+1}>{i+1}×</option>)}
      </select>
      <span className="text-secondary">先按波動率決定保證金，再以槓桿放大部位。倍數越高，損益和強平風險越大。</span>
    </label>}
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {fields.map(([key,label,min,max,step])=>{
        if (key==='fee_bps' && !['加密貨幣','永續合約'].includes(market(asset))) return null;
        const value=draft[key];
        return <div key={key} className="row justify-between">
          <span className="row">{key==='take_profit' && <input aria-label="啟用停利" type="checkbox" checked={value!==null}
            onChange={e=>setDraft({...draft,take_profit:e.target.checked?4:null})}/>}
          <label htmlFor={key}>{label}</label></span>
          <input type="number" id={key} required min={min} max={max} step={step} disabled={value===null} placeholder="關閉"
            value={value!==null && Number.isFinite(value)?value:''}
            onChange={e=>setDraft({...draft,[key]:e.target.valueAsNumber})}/>
        </div>
      })}
    </div>
    <div className="row justify-between mt-3"><p>1 bps = 0.01%。{market(asset)==='台股'?'零股，手續費 0.1425% 打六折，最低 20 元。賣出稅依股票或 ETF 計算。':
      market(asset)==='美股'?'整股，每股 0.005 美元，最低 1 美元，另計賣出費用。':'手續費最低 10 bps，滑點另計成交量衝擊。'}</p>
      <div className="row"><button type="button" className="control" onClick={()=>setDraft(defaults)}>恢復預設</button>
        <button className="control primary">{paper||research?'套用參數':'套用並回測'}</button></div></div>
  </form>;
}

export function Summary({r,settings}:{r:Report;settings:Settings}){
  return <aside className="block-panel stats">
    <h3>策略回測績效</h3>
    {r.perp&&<p>逐倉上限 <strong>{r.leverage}×</strong> · 平均曝險 {number(r.avg_exposure)}× · 強平 <span className={r.liquidations?'text-down':''}>{r.liquidations} 次</span></p>}
    <div className="grid grid-cols-2 gap-2 my-3">
      <div>扣費淨報酬 (Net)<b className={tone(r.net)}>{pct(r.net)}</b>毛報酬 {pct(r.gross)}</div>
      <div>買入持有 (B&amp;H)<b className={tone(r.benchmark)}>{pct(r.benchmark)}</b>年化複利 {pct(r.cagr)}</div>
      <div>Sharpe / Sortino<b>{number(r.sharpe)} / {number(r.sortino)}</b></div>
      <div>最大回撤 MDD<b className="text-down">{pct(-Math.abs(r.drawdown))}</b></div>
    </div>
    <details><summary className="row justify-between font-semibold">樣本外門檻
      <span className={r.gate==='PASS'?'text-accent':'text-warn'}>{r.gate==='PASS'?'通過':r.gate==='FAIL'?'未通過':'樣本不足'} ▾</span>
    </summary>{r.reasons.map(x=><p key={x}>{x}</p>)}<p>各次回測獨立評估，反覆調參可能高估績效。</p></details>
    {[
      ['優勢／成本比',number(r.edge)+'×'],['多單／空單',r.long+' / '+r.short],
      ['勝率／盈虧比',r.long?number(r.win*100)+'% / '+number(r.payoff):'—'],
      ['獲利因子',number(r.profit_factor)],['期末淨值（'+r.currency+'）',number(r.ending_equity)],
    ].map(([label,value])=><div key={label} className="row justify-between border-t border-subtle py-2.5">{label}<strong>{value}</strong></div>)}
    {r.perp && <details className="mt-2"><summary className="font-semibold">槓桿與資金費怎麼算？</summary>
      <p className="mt-2">平均曝險為持倉時的部位市值除以淨值，再按 K 棒平均。進場時若預估強平距離小於停損距離的兩倍，會調低槓桿或略過進場。</p>
      <p className="mt-2">使用歷史資金費率，依 K 棒估算結算持倉。強平以 BTC 保證金級距和成交價模擬，各合約實際規則與標記價可能不同。</p>
    </details>}
    <div className="border-t border-subtle pt-3 mt-1 space-y-2">
      <h3>回測設定</h3>
      <div className="row justify-between">初始本金<strong>{number(settings.capital,0)} {r.currency}</strong></div>
      <div className="row justify-between">{r.perp?'保證金上限／槓桿前波動':'倉位上限／波動目標'}<strong>{settings.cap}% / {settings.volatility}%</strong></div>
      <div className="row justify-between">停損／停利（ATR）<strong>{settings.stop}× / {settings.take_profit ? settings.take_profit+'×':'關閉'}</strong></div>
      <div className="row justify-between">基本滑點／冷卻<strong>{settings.slip_bps} bps / {settings.cooldown} 根</strong></div>
    </div>
  </aside>
}

const day=(ts:number)=>new Date(ts).toISOString().slice(0,16).replace('T',' ');
const reasons:Record<string,string>={SIGNAL_EXIT:'訊號出場',STOP_LOSS:'停損',TAKE_PROFIT:'停利',KILL_SWITCH:'熔斷',LIQUIDATION:'強制平倉'};
export function Trades({r,focus}:{r:Report;focus:(entry:number)=>void}){
  return <section className="block-panel min-w-0">
    <div className="row justify-between">
      <h3><ListOrdered size={16}/>逐筆交易明細（{r.trades.length}）</h3>
      <button className="control" disabled={!r.trades.length} onClick={()=>csv('trades',[
        ['標的','幣別','編號','進場 UTC','出場 UTC','進場價','出場價','數量','槓桿','保證金','淨損益','成本','資金費','持有根數','出場原因'],
        ...r.trades.map(t=>[r.symbol,r.currency,t.id,new Date(t.entry).toISOString(),new Date(t.exit).toISOString(),t.buy,t.sell,
          t.qty,t.leverage,t.margin,t.net,t.cost,t.funding,t.held,reasons[t.reason]??t.reason]),
      ])}>匯出交易 CSV</button>
    </div>
    {r.trades.length===0?<p className="py-4">此區間沒有已平倉交易。</p>:
    <div className="overflow-auto max-h-80 mt-3">
      <table className="w-full whitespace-nowrap text-xs tabular">
        <thead><tr>{['編號','方向','進場 → 出場 (UTC)','進場價 → 出場價','數量',...(r.perp?['進場槓桿／保證金']:[]),'淨損益（'+r.currency+'／本金比）','交易成本',...(r.perp?['資金費損益']:[]),'MAE / MFE','R 倍數','出場日淨值','市場狀態／出場原因'].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{r.trades.map(t=><tr key={t.id}>
          <td><button className="text-accent font-semibold hover:underline" onClick={()=>focus(t.entry)}>{t.id}</button></td>
          <td className="text-up">做多</td><td>{day(t.entry)} → {day(t.exit)}<br/>{t.held} 根</td>
          <td>{number(t.buy,r.precision)} → {number(t.sell,r.precision)}</td><td>{Number(t.qty).toLocaleString('en-US',{maximumFractionDigits:8})}</td>
          {r.perp&&<td>{t.leverage}× ／ {number(t.margin)}</td>}
          <td className={tone(+t.net)}>{number(t.net)}<br/>{pct(t.return_on_capital)}</td>
          <td>{number(t.cost)}</td>{r.perp&&<td>{number(t.funding,4)}</td>}<td>{pct(+t.mae)} / {pct(+t.mfe)}</td><td>{number(t.r)}R</td><td>{number(t.equity)}</td>
          <td>{t.regime}<br/>{reasons[t.reason]??t.reason}</td></tr>)}</tbody>
      </table>
    </div>}
  </section>;
}
