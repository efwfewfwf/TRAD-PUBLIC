import { useEffect, useMemo, useRef, useState } from 'react';
import { Activity, ShieldCheck, CheckCircle2, Circle, Clock3, Download, Volume2, VolumeX, FastForward, Info, ListOrdered, Pause, Play,
  RotateCcw, Settings2, SkipForward, StepForward } from 'lucide-react';
import { AreaSeries, CandlestickSeries, ColorType, createChart, createSeriesMarkers,
  type SeriesMarker, type UTCTimestamp } from 'lightweight-charts';
import type { ChartPalette } from '../theme/chartTheme';
import { MarketPicker, useQuote } from './MarketPicker';
import { csv } from './download';
import { Parameters } from './Review';
import { assetChange, cryptoAsset, currency, frames, market, number, pct, request, symbol, tone,
  type Catalog, type Group, type Program, type Settings } from './studio';

type Mode = 'live' | 'replay';
type Setup = Settings & {asset:string; timeframe:string; program:Program};
type Signals = {entry:boolean; exit:boolean; entryChecks:Check[]; exitChecks:Check[]};
type Bar = Signals & {warmup:boolean; time:UTCTimestamp; open:number; high:number; low:number; close:number; end:number};
type Check = {ok:boolean; left:number|null; right:number|null};
type Fill = {time:number; side:'BUY'|'SELL'; price:string; qty:string; fee:string; slip:string; reason:string};
interface Account extends Signals {
  token:string; mode:Mode; paused:boolean; complete:boolean; remaining:number; count:number;
  settings:Setup; source:string; currency:string; symbol:string; precision:number;
  created:number; closeTime:number; close:string; nav:string; cash:string; unrealized:string;
  realized:string; expenses:string; qty:string; average:string|null;
  equity:{time:UTCTimestamp;value:number}[]; pending:'BUY'|'SELL'|null;
  fills:Fill[]; candles:Bar[];
}
type Status = {account:Account|null; warning:string; checked:number};
type Initial = {asset:string; tf:string; index:number; program:Program; settings:Settings};
export type PaperPlans=Partial<Record<Mode,Initial>>;
const ops:Record<string,string>={GT:'>',LT:'<',GTE:'≥',LTE:'≤',EQ:'=',CROSS_ABOVE:'上穿',CROSS_BELOW:'下穿'};
const reasons:Record<string,string>={SIGNAL_ENTRY:'策略進場',SIGNAL_EXIT:'策略出場',STOP_LOSS:'停損',
  TAKE_PROFIT:'停利',KILL_SWITCH:'熔斷',LIQUIDATION:'強制平倉',TRAILING_STOP:'移動停損'};
const outputNames:Record<string,string>={breakout_high:'前高',breakout_low:'前低',upper:'上軌',lower:'下軌',mid:'中軌'};
const priceNames:Record<string,string>={open:'開盤價',high:'最高價',low:'最低價',close:'收盤價',volume:'成交量'};
const stamp=(ms:number)=>new Date(ms).toISOString().slice(0,16).replace('T',' ');
const scalar=(n:string|number|null)=>n===null?'—':Number(n).toLocaleString('en-US',{maximumFractionDigits:8});

function exportFills(data:Account){
  const rows=[['模擬成交時間 UTC','標的','幣別','方向','價格','數量','手續費與稅','滑點（已計入成交價）','原因'],
    ...[...data.fills].reverse().map(f=>[new Date(f.time).toISOString(),data.symbol,data.currency,
      f.side==='BUY'?'買入':'賣出',f.price,f.qty,f.fee,f.slip,reasons[f.reason]??f.reason])];
  csv('paper-'+data.mode+'-'+data.created,rows);
}

function useFillSound(account:Account|null|undefined){
  const [enabled,setEnabled]=useState(false);
  const audio=useRef<AudioContext|null>(null);
  const previous=useRef({created:0,count:0});
  useEffect(()=>()=>{void audio.current?.close();audio.current=null},[]);
  useEffect(()=>{
    const prev=previous.current;
    previous.current={created:account?.created??0,count:account?.fills.length??0};
    const ctx=audio.current;
    if(!ctx||!enabled||!account||prev.created!==account.created||prev.count>=account.fills.length)return;
    const oscillator=ctx.createOscillator(), gain=ctx.createGain();
    const t=ctx.currentTime;
    oscillator.frequency.value=account.fills[0].side==='BUY'?740:494;
    gain.gain.setValueAtTime(0,t);
    gain.gain.linearRampToValueAtTime(.075,t+.015);
    gain.gain.exponentialRampToValueAtTime(.0001,t+.35);
    oscillator.connect(gain).connect(ctx.destination);
    oscillator.start(t);oscillator.stop(t+.36);
  },[account,enabled]);
  function toggle(){
    if(!enabled){
      audio.current??=new AudioContext();
      void audio.current.resume();
    }
    setEnabled(!enabled);
  }
  return {enabled,toggle};
}

function SignalChart({data,palette,equity,inspect}:{data:Account;palette:ChartPalette;equity:boolean;inspect:(time:number)=>void}){
  const container=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    const chart=createChart(container.current!,{
      autoSize:true,layout:{background:{type:ColorType.Solid,color:palette.background},textColor:palette.text},
      grid:{vertLines:{color:palette.gridVert},horzLines:{color:palette.gridHorz}},
      rightPriceScale:{borderColor:palette.border,scaleMargins:{top:.13,bottom:.14}},
      timeScale:{borderColor:palette.border,timeVisible:data.settings.timeframe!=='1d',secondsVisible:false,
        minBarSpacing:.3,lockVisibleTimeRangeOnResize:true,fixLeftEdge:true},
      localization:{locale:'zh-TW'},
    });
    if(equity){
      const line=chart.addSeries(AreaSeries,{lineColor:palette.ema20,topColor:palette.ema20+'42',
        bottomColor:palette.ema20+'00',lineWidth:2,priceLineVisible:false,pointMarkersVisible:data.equity.length<3});
      line.setData(data.equity);
      line.createPriceLine({price:data.settings.capital,title:'起始本金',color:palette.text,lineWidth:1});
      chart.timeScale().fitContent();
      return ()=>chart.remove();
    }
    chart.subscribeClick(e=>{if(typeof e.time==='number')inspect(e.time)});
    const series=chart.addSeries(CandlestickSeries,{upColor:palette.up,downColor:palette.down,
      wickUpColor:palette.up,wickDownColor:palette.down,borderVisible:false,
      priceFormat:{type:'price',precision:data.precision,minMove:10**-data.precision}});
    series.setData(data.candles);
    const marks:SeriesMarker<UTCTimestamp>[]=[];
    for(const f of [...data.fills].reverse()){
      const intrabar=['STOP_LOSS','TAKE_PROFIT','LIQUIDATION','TRAILING_STOP'].includes(f.reason);
      const candle=data.candles.find(b=>intrabar?b.end===f.time:b.time*1000===f.time);
      if(!candle)continue;
      const buy=f.side==='BUY';
      marks.push({time:candle.time,position:buy?'belowBar':'aboveBar',color:buy?palette.up:palette.down,
        shape:buy?'arrowUp':'arrowDown',text:buy?'B':'S'});
    }
    createSeriesMarkers(series,marks);
    if(data.average)series.createPriceLine({price:+data.average,color:palette.ema20,lineWidth:1,title:'均價'});
    chart.timeScale().fitContent();
    return ()=>chart.remove();
  },[data,palette,equity,inspect]);
  return <div className="paper-chart" ref={container} aria-label="已收盤行情與模擬成交"/>;
}

function Checks({title,group,checks,passed,program}:{title:string;group:Group;checks:Check[];passed:boolean;program:Program}){
  function label(key:string|number){
    if(typeof key==='number')return key;
    if(priceNames[key])return priceNames[key];
    const [alias,field]=key.split('.');
    const study=program.studies.find(s=>s.alias===alias);
    if(!study||study.name==='FORMULA')return key;
    return [study.name,study.params.period,field==='value'?null:outputNames[field]??field].filter(Boolean).join(' ');
  }
  return <section className="paper-check">
    <div className="row justify-between">
      <strong>{title}條件</strong>
      <span className={passed?'text-up':'text-secondary'}>{passed?'已成立':'待確認'} · {checks.filter(c=>c.ok).length}/{checks.length}</span>
    </div>
    <p>{group.logic==='ALL'?'全部成立':'任一成立'} · 連續確認 {group.confirm} 根</p>
    {group.rules.map((r,i)=>{
      const check=checks[i];
      return <div className="paper-rule" key={i}>
        {check.ok?<CheckCircle2 className="text-up" size={16} aria-label="已達成"/>:<Circle className="text-muted" size={15} aria-label="未達成"/>}
        <div>{label(r.left)} {ops[r.op]} {typeof r.right==='string'&&r.lag>0?r.lag+' 根前 ':''}{label(r.right)}
          <small>{scalar(check.left)} {ops[r.op]} {scalar(check.right)}</small>
        </div>
      </div>;
    })}
  </section>;
}

function RiskAlerts({data,nav}:{data:Account;nav:number}){
  const storage='trad.paper.alerts';
  const [limits,setLimits]=useState(()=>{
    try{
      const {daily,drawdown}=JSON.parse(localStorage.getItem(storage)??'{}');
      if([daily,drawdown].every(x=>Number.isFinite(x)&&x>=0&&x<=100))return {daily:+daily,drawdown:+drawdown};
    }catch{/* Use opt-in alerts */}
    return {daily:0,drawdown:0};
  });
  const [editing,edit]=useState(false);
  const points=data.equity;
  const day=Math.floor(points.at(-1)!.time/86400);
  let start=data.settings.capital,peak=start;
  for(const p of points){
    peak=Math.max(peak,p.value);
    if(Math.floor(p.time/86400)<day)start=p.value;
  }
  const drawdown=Math.min(0,nav/peak-1);
  const daily=start>0?nav/start-1:0;
  const alarms=[
    limits.daily>0&&daily*100<=-limits.daily?'單日虧損達標':'',
    limits.drawdown>0&&drawdown*100<=-limits.drawdown?'帳戶回撤達標':'',
  ].filter(Boolean);
  return <section className="block-panel paper-risk">
    <div className="row justify-between">
      <h3><ShieldCheck size={17}/>風險提醒</h3>
      <span>當日損益 <b className={tone(daily)}>{pct(daily)}</b></span>
      <span>距收盤淨值高點 <b className={tone(drawdown)}>{pct(drawdown)}</b></span>
      <span className="text-secondary">日虧損 {limits.daily?limits.daily+'%':'關閉'} · 回撤 {limits.drawdown?limits.drawdown+'%':'關閉'}</span>
      <button className="control" aria-expanded={editing} onClick={()=>edit(!editing)}>設定提醒</button>
    </div>
    {!!alarms.length&&<p className="text-warn" role="alert">{alarms.join('、')}。僅提醒，模擬策略仍依原規則運作。</p>}
    {editing&&<form className="mt-3" onSubmit={e=>{
      e.preventDefault();
      const form=new FormData(e.currentTarget);
      const next={daily:Number(form.get('daily')),drawdown:Number(form.get('drawdown'))};
      setLimits(next);edit(false);
      try{localStorage.setItem(storage,JSON.stringify(next))}catch{/* Session only */}
    }}>
      <div className="row">
        <label>單日虧損 (%) <input name="daily" type="number" min="0" max="100" step=".1" defaultValue={limits.daily} required/></label>
        <label>回撤 (%) <input name="drawdown" type="number" min="0" max="100" step=".1" defaultValue={limits.drawdown} required/></label>
        <button className="control primary">儲存提醒</button>
      </div>
      <p>以最新 K 棒的 UTC 開盤日分組，當日損益相對前一日最後淨值。回撤以歷次收盤淨值高點計算。填 0 關閉，僅在本頁提醒，不會平倉或更動策略。</p>
    </form>}
  </section>;
}

function Monitor({data,active,warning,palette}:{data:Account;active:boolean;warning:string;palette:ChartPalette}){
  const cfg=data.settings, replay=data.mode==='replay';
  const [equity,setEquity]=useState(false);
  const [picked,inspect]=useState<number>();
  const selected=equity?undefined:data.candles.find(c=>c.time===picked);
  const signal=selected??data;
  const quote=useQuote(cfg.asset,cfg.timeframe,!replay&&!data.paused);
  const live=quote.data;
  const fresh=live&&!quote.lost&&live.active&&live.timestamp>=data.closeTime&&Date.now()-live.timestamp<30000;
  const mark=fresh?Number(live.price):Number(data.close);
  const delta=(mark-Number(data.close))*Number(data.qty);
  const nav=Number(data.nav)+delta, pnl=Number(data.unrealized)+delta;
  const held=Number(data.qty)>0;
  const decision=!active?'啟動前預覽':data.paused?'已暫停':data.complete?'試跑完成':warning?'等待行情恢復':
    data.pending==='BUY'?'等待模擬買入':data.pending==='SELL'?'等待模擬賣出':
    !replay&&!data.count?'等待首次收盤':held?'持有多單':data.entry?'未送出委託':'等待進場';
  return <>
    <dl className="paper-metrics block-panel">
      <div><dt>模擬淨值 · {data.currency}</dt><dd>{number(nav)}</dd>
        <small className={tone(nav-cfg.capital)}>{pct(nav/cfg.capital-1)}　{fresh&&held?'即時估值':'收盤結算'}</small></div>
      <div><dt>現金餘額</dt><dd>{number(data.cash)}</dd><small>起始本金 {number(cfg.capital,0)}</small></div>
      <div><dt>{held?'持有多單':'目前空手'} · 數量</dt><dd>{scalar(data.qty)}</dd><small>持倉均價 {data.average?number(data.average,data.precision):'—'}</small></div>
      <div><dt>未實現損益</dt><dd className={tone(pnl)}>{number(pnl)}</dd><small>已實現損益（未扣費）{number(data.realized)}</small></div>
    </dl>
    {active&&<RiskAlerts data={data} nav={nav}/>}
    <div className="review">
      <div className="min-w-0">
        <div className="row paper-price">
          <strong>{data.symbol}</strong>
          <span className={tone(mark-(fresh?Number(data.close):data.candles.at(-2)!.close))}>{number(mark,data.precision)}</span>
          <small>{frames[cfg.timeframe]} · {data.source} · {fresh?'最新成交':replay?'歷史收盤':data.paused?'已暫停':'最近收盤'}</small>
          {!replay&&!data.paused&&quote.lost&&<small className="text-warn">報價中斷</small>}
          <small className="ml-auto">收盤 {stamp(data.closeTime)} UTC</small>
        </div>
        <div className="row paper-tabs">
          <button className="control" aria-pressed={!equity} onClick={()=>setEquity(false)}>K 線</button>
          <button className="control" aria-pressed={equity} disabled={!active} onClick={()=>setEquity(true)}>淨值曲線</button>
          <small>{equity?'各期收盤淨值 · '+data.currency:'點選 K 棒，查看該根收盤條件'}</small>
        </div>
        <SignalChart data={data} palette={palette} equity={equity} inspect={inspect}/>
        <div className="paper-foot row justify-between">
          <span>倉位上限 {cfg.cap}%　槓桿上限 {cfg.leverage}×　ATR 停損 {cfg.stop}×　停利 {cfg.take_profit?cfg.take_profit+'×':'關閉'}</span>
          <span>滑點 {cfg.slip_bps} bps　{cryptoAsset(cfg.asset)?'單邊手續費 '+cfg.fee_bps+' bps':'依市場計費'}</span>
        </div>
      </div>
      <aside className="block-panel paper-signals">
        <h3><Activity size={17} className="text-accent"/>策略訊號</h3>
        {selected?<div className="row mt-3">
          <strong>{stamp(selected.end)} UTC</strong>
          <button className="control" onClick={()=>inspect(undefined)}>回到最新</button>
        </div>:<div className="paper-decision">{decision}</div>}
        <p>{selected?(selected.warmup?'這根 K 棒只用於暖機，沒有交易。':'檢視當時的條件，帳戶仍顯示最新狀態。'):!active?'以下條件取自最近一根已收盤 K 棒。':data.paused?'帳戶已凍結，繼續後不補做暫停期間的交易。':
          data.complete?'已到達內附日線的最後一根。':data.pending?'等待下一根可交易的開盤，該根收盤後確認成交。':
          !data.count?'啟動前的行情只用於計算指標。':'訊號以收盤為準，另受持倉、冷卻與風控限制。'}</p>
        <Checks title="進場" group={cfg.program.entry} checks={signal.entryChecks} passed={signal.entry} program={cfg.program}/>
        <Checks title="出場" group={cfg.program.exit} checks={signal.exitChecks} passed={signal.exit} program={cfg.program}/>
      </aside>
    </div>
    <section className="block-panel">
      <div className="row justify-between">
        <h3><ListOrdered size={16}/>模擬成交紀錄（{data.fills.length}）</h3>
        <div className="row text-secondary">費用合計 {scalar(data.expenses)} {data.currency}
          <button className="control" disabled={!data.fills.length} onClick={()=>exportFills(data)}><Download size={14}/>匯出 CSV</button>
        </div>
      </div>
      {!data.fills.length?<p className="py-3">尚無模擬成交。策略觸發並成交後，這裡會列出價格、數量和成本。</p>:
        <div className="overflow-auto mt-2 max-h-80"><table className="w-full whitespace-nowrap text-xs">
          <thead><tr>{['成交時間 (UTC)','方向','成交價','數量','手續費與稅','滑點（已計入）','成交原因'].map(h=><th key={h}>{h}</th>)}</tr></thead>
          <tbody>{data.fills.map((f,i)=><tr key={i}><td>{stamp(f.time)}</td>
            <td className={f.side==='BUY'?'text-up':'text-down'}>{f.side==='BUY'?'買入':'賣出'}</td>
            <td>{scalar(f.price)}</td><td>{scalar(f.qty)}</td><td>{scalar(f.fee)}</td>
            <td>{scalar(f.slip)}</td><td>{reasons[f.reason]??f.reason}</td></tr>)}</tbody>
        </table></div>}
    </section>
  </>;
}

export function PaperTrading({catalog,initial,palette,replay,setReplay,plans,setPlans,backtest}:{
  catalog:Catalog;initial:Initial&{csv:string|null};palette:ChartPalette;
  replay:boolean;setReplay:(replay:boolean)=>void;plans:PaperPlans;setPlans:(plans:PaperPlans)=>void;backtest:(plan:Initial)=>void;
}){
  const [status,setStatus]=useState<Status>();
  const [offline,setOffline]=useState('');
  const mode:Mode=replay?'replay':'live';
  const fallback=replay&&!catalog.snapshot_assets.includes(initial.asset);
  const inherited=useMemo(()=>{
    const {asset,tf,settings,index,program}=initial;
    const selected=fallback?assetChange(asset,'BTC','1d',settings):{asset,settings};
    return {asset:selected.asset,settings:selected.settings,tf:replay?'1d':tf,index,program};
  },[initial,replay,fallback]);
  const plan=plans[mode]??inherited;
  const {asset,settings,tf,index,program}=plan;
  function customize(patch:Partial<Initial>){
    setPlans({...plans,[mode]:{...plan,...patch}});setError('');
  }
  const [panel,setPanel]=useState(false);
  const [confirm,setConfirm]=useState(false);
  const [busy,setBusy]=useState(false);
  const [preview,setPreview]=useState<Account>();
  const [error,setError]=useState('');
  const [previewError,setPreviewError]=useState('');
  const [retry,setRetry]=useState(0);
  const account=status?.account;
  const sound=useFillSound(account);
  const ready=status?.account===null;
  const activeMode=account?.mode??mode;
  const data=account??preview;

  useEffect(()=>{
    if(busy)return;
    const ctl=new AbortController();
    let timer:number;
    async function load(){
      try{
        const next=await request<Status>('paper',undefined,ctl.signal);
        if(ctl.signal.aborted)return;
        setOffline('');
        setStatus(prev=>prev&&prev.account?.token===next.account?.token&&
          prev.account?.closeTime===next.account?.closeTime&&prev.warning===next.warning?prev:next);
      }catch(e){if(!ctl.signal.aborted)setOffline(String(e))}
      if(!ctl.signal.aborted)timer=window.setTimeout(load,4000);
    }
    void load();
    return ()=>{ctl.abort();clearTimeout(timer)};
  },[busy]);

  useEffect(()=>{
    setPreview(undefined);setPreviewError('');
    if(!ready)return;
    const ctl=new AbortController();
    const timer=window.setTimeout(()=>{
      request<Account>('paper/preview?mode='+mode,{...settings,asset,timeframe:tf,program},ctl.signal)
        .then(v=>{if(!ctl.signal.aborted)setPreview(v)})
        .catch(e=>{if(!ctl.signal.aborted)setPreviewError(String(e))});
    },180);
    return ()=>{ctl.abort();clearTimeout(timer)};
  },[ready,mode,asset,tf,program,settings,retry]);

  function choose(next:string){
    const {asset:nextAsset,tf:nextTf,settings:nextSettings}=assetChange(asset,next,tf,settings);
    customize({asset:nextAsset,tf:nextTf,settings:nextSettings});
  }
  function switchMode(next:Mode){
    if(next===mode)return;
    setPanel(false);setReplay(next==='replay');setError('');
  }
  async function send(action:'start'|'reset'|'pause'|'resume'|'step',steps=1){
    if(busy)return;
    setBusy(true);setError('');setConfirm(false);
    try{
      const result=action==='start'
        ?await request<Status>('paper/start?mode='+mode,{...settings,asset,timeframe:tf,program})
        :await request<Status>('paper/control',{action,steps,token:account?.token});
      setStatus(result);setOffline('');
      if(action==='reset')setRetry(n=>n+1);
    }catch(e){setError(String(e))}finally{setBusy(false)}
  }

  return <div className="paper space-y-3">
    <div className="row justify-between paper-heading">
      <div className="row">
        <h2>模擬交易</h2>
        {account?<span className="paper-state"><i/>{account.paused?'已暫停':account.complete?'試跑完成':
          activeMode==='replay'?'歷史試跑':offline||status?.warning?'等待同步':'即時模擬中'}</span>:
          <div className="paper-modes row" aria-label="模擬模式">
            <button className="control" disabled={busy} aria-pressed={!replay} onClick={()=>switchMode('live')}><Activity size={15}/>即時模擬</button>
            <button className="control" disabled={busy} aria-pressed={replay} onClick={()=>switchMode('replay')}><Clock3 size={15}/>歷史試跑</button>
          </div>}
      </div>
      {account?<div className="row">
        {account.mode==='replay'&&!account.complete&&<>
          <button className="control primary" disabled={busy||account.paused} onClick={()=>send('step')}><StepForward size={15}/>下一根</button>
          <button className="control" disabled={busy||account.paused} onClick={()=>send('step',20)}><FastForward size={15}/>快轉 20 根</button>
          <button className="control" disabled={busy||account.paused} onClick={()=>send('step',365)}><SkipForward size={15}/>跑到最後</button>
        </>}
        {!account.complete&&account.mode==='live'&&<button className="control" disabled={busy}
          onClick={()=>send(account.paused?'resume':'pause')}>
          {account.paused?<><Play size={15}/>繼續模擬</>:<><Pause size={15}/>暫停模擬</>}</button>}
        <button className="control" aria-pressed={sound.enabled} onClick={sound.toggle}>
          {sound.enabled?<Volume2 size={15}/>:<VolumeX size={15}/>}成交提示音</button>
        <button className="control" disabled={busy} onClick={()=>setConfirm(true)}><RotateCcw size={15}/>重設帳戶</button>
      </div>:ready&&<button className="control primary" disabled={busy||panel||!!offline} onClick={()=>send('start')}>
        <Play size={15}/>{busy?'啟動中…':replay?'開始試跑':'開始即時模擬'}</button>}
    </div>
    <div className="paper-note" role="note">
      <Info size={16}/><span><b>僅使用虛擬資金</b>，不連接交易帳戶，不會實際下單或扣款。
      {activeMode==='replay'?' 每次推進都會更新帳戶並保存進度。':
        ' 啟動後依已收盤 K 棒自動判斷。訊號最快在下一根開盤模擬成交，該根收盤後入帳。'}</span>
    </div>
    {confirm&&account&&<div role="alert" className="row block-panel">
      <strong>重設會清除本次模擬的持倉與成交紀錄，確定重設？</strong>
      <button className="control ml-auto" onClick={()=>setConfirm(false)}>取消</button>
      <button className="control primary" onClick={()=>send('reset')}>確認重設</button>
    </div>}
    {ready&&<>
      <div className="row paper-source">
        <span>{plans[mode]?'此模式使用自訂設定':'沿用回測策略與參數'}</span>
        {plans[mode]&&<>
          <button className="control" disabled={busy||panel}
            onClick={()=>{setPlans({...plans,[mode]:undefined});setError('')}}>重新帶入回測設定</button>
          {!initial.csv&&<button className="control" disabled={busy||panel} onClick={()=>backtest(plan)}>
            回測這組設定
          </button>}
        </>}
        {!plans[mode]&&fallback&&<span className="text-warn">{symbol(initial.asset)} 沒有內附日線，已預選 BTC，可在下方更換。</span>}
        <span className="text-secondary">{initial.csv?'不匯入 CSV 或回測持倉。':''}{replay?'使用內附日線，最多 365 根，與圖表的重播區間分開。':'啟動後固定帳戶設定，回測調整不會影響持倉。'}</span>
      </div>
      <fieldset disabled={busy||panel} className="row paper-tools min-w-0">
        {replay?<select aria-label="試跑標的" value={asset} onChange={e=>choose(e.target.value)}>
          {catalog.snapshot_assets.map(k=><option key={k} value={k}>{k} · {catalog.assets[k]}</option>)}
        </select>:<MarketPicker asset={asset} assets={catalog.assets} choose={choose}/>}
        <select aria-label="模擬週期" value={tf} disabled={replay} onChange={e=>customize({tf:e.target.value})}>
          {Object.entries(frames).filter(([k])=>k!=='4h'||cryptoAsset(asset)).map(([k,v])=><option value={k} key={k}>{v}</option>)}
        </select>
        <select className="paper-program" aria-label="模擬策略" value={index} onChange={e=>{
          const i=Number(e.target.value);customize({index:i,program:catalog.programs[i]});
        }}>
          {catalog.programs.map((p,i)=><option value={i} key={i}>{i===index?program.title:p.title}{i===index&&JSON.stringify(p)!==JSON.stringify(program)?'（已調整）':''}</option>)}
        </select>
        <button className="control" onClick={()=>setPanel(true)}><Settings2 size={15}/>模擬參數</button>
        <span className="ml-auto text-secondary">本金 {number(settings.capital,0)} {currency(asset)}</span>
      </fieldset>
      {panel&&<Parameters paper asset={asset} settings={settings} apply={s=>{customize({settings:s});setPanel(false)}} close={()=>setPanel(false)}/>}
    </>}
    {account&&<div className="row paper-run">
      <strong>{market(account.settings.asset)} · {account.symbol} · {frames[account.settings.timeframe]}</strong>
      <span>{account.settings.program.title}</span>
      <span className="text-secondary">帳戶設定已固定 · 回測變更不會套用</span>
      <span className="ml-auto">{account.mode==='replay'?'已試跑 '+account.count+' 根 · 剩餘 '+account.remaining+' 根':
        '啟動於 '+stamp(account.created)+' UTC · 已更新 '+account.count+' 根'}</span>
    </div>}
    {(offline||error||status?.warning||(!account&&previewError))&&<div role="alert" className="block-panel text-warn row">
      {offline||error||status?.warning||previewError}
      {!account&&<button className="control" onClick={()=>{setError('');setRetry(n=>n+1)}}>重新載入</button>}
    </div>}
    {data?<Monitor key={activeMode+(account?.created??0)} data={data} active={!!account} palette={palette} warning={offline||status?.warning||''}/>:
      !offline&&!previewError&&<div className="block-panel text-secondary" role="status">正在準備模擬行情…</div>}
    <footer className="row justify-between text-secondary">
      <span>{activeMode==='live'?'本機服務執行時會持續更新。暫停時凍結帳戶，繼續後跳過暫停期間的買賣。':'試跑僅依按鈕推進。'}
        每個本機服務保存一個模擬帳戶。</span>
      <a href="https://www.tradingview.com/">Lightweight Charts™ © 2026 TradingView, Inc.</a>
    </footer>
  </div>;
}
