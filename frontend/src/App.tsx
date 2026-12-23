import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, CandlestickChart, Monitor, Moon, Palette, PencilLine, Play, Settings2, Sun } from 'lucide-react';
import { WorkspaceNav, ViewNav, useWorkspacePage } from './components/WorkspaceNav';
import { useThemeSettings } from './theme/chartTheme';
import { KittenDance } from './components/KittenDance';
import { SpotChart, dateOf, initialView } from './components/SpotChart';
import { assetChange, currency, defaults, market, frames, cryptoAsset, number, pct, request, symbol, tone,
  type Catalog, type Program, type Report, type Settings } from './components/studio';
import { BacktestWindow, type WindowSettings } from './components/BacktestWindow';
import { Parameters, Summary, Trades } from './components/Review';
import { MarketPicker, Price, useQuote } from './components/MarketPicker';
import { Ledger } from './components/Ledger';
import { Composer } from './components/Composer';
import { Research } from './components/Research';
import { PaperTrading, type PaperPlans } from './components/PaperTrading';
import { Portfolio } from './components/Portfolio';

const libraryKey='quant-replay.programs.v2';
function readLibrary():Program[]{
  try{
    const items=JSON.parse(localStorage.getItem(libraryKey)??'[]');
    return Array.isArray(items)?items.filter(p=>p?.title&&p.entry?.rules&&p.exit?.rules&&Array.isArray(p.studies)):[];
  }catch{return []}
}
interface Session extends WindowSettings { asset:string; index:number; program:Program; settings:Settings; csv:string|null }
function Workspace({catalog:base}:{catalog:Catalog}){
  const [mine,setMine]=useState(readLibrary);
  const catalog={...base,programs:[...base.programs,...mine]};
  const [revision,setRevision]=useState(0);
  const {themeMode,cycleThemeMode,palette,upDownMode,setUpDownMode}=useThemeSettings();
  const Theme=themeMode==='dark'?Moon:themeMode==='light'?Sun:Monitor;
  const [session,setSession]=useState<Session>({tf:'1d',count:null,dates:null,asset:'BTC',index:0,program:catalog.programs[0],settings:defaults,csv:null});
  const {asset,index,program,settings,csv,tf,count,dates}=session;
  const contract = 'PERP:'+symbol(asset);
  const perp = asset.startsWith('PERP:');
  const [panel,setPanel]=useState(false);
  const nav=useWorkspacePage();
  const {page,go}=nav;
  const editing=page==='editor';
  const portfolio=page==='portfolio';
  const paper=page==='paper';
  const radar=page==='research';
  const analysis=page==='walk'||page==='risk';
  const single=page==='chart'||page==='ledger';
  const [trial,setTrial]=useState(false);
  const [plans,setPlans]=useState<PaperPlans>({});
  const [work,setWork]=useState<Pick<Session,'asset'|'index'|'program'|'csv'>|null>(null);
  const draft=work??{asset,index,program,csv};
  const pending=!!work&&(draft.asset!==asset||draft.index!==index||draft.csv!==csv||
    JSON.stringify(draft.program)!==JSON.stringify(program));
  const [candidate,setCandidate]=useState<string>();
  const [view,setView]=useState(initialView);
  const [report,setReport]=useState<Report|null>(null);
  const completed=useRef<{session:Session;revision:number} | null>(null);
  useEffect(()=>{
    setPanel(false);setPlaying(false);setCursor(0);setFocus(null);
  },[page]);
  const [error,setError]=useState('');
  const [focus,setFocus]=useState<{entry:number}|null>(null);
  const [cursor,setCursor]=useState(0);
  const [playing,setPlaying]=useState(false);
  const bars=useMemo(()=>cursor?report?.bars.slice(0,cursor):report?.bars,[cursor,report]);
  const last=bars?.at(-1);
  const prev=bars?.at(-2);

  const quote=useQuote(asset,tf,!csv&&!cursor&&single);
  const current=quote.data?.bar;
  const live=!dates&&current&&!current.is_final&&last&&current.ts_event>last.ts_event&&!report?.offline?current:undefined;
  const shown=live??last;
  const reference=live?last:prev;
  const latest=quote.data?.previous;
  const closed=current?.is_final?current.ts_event:latest;
  useEffect(()=>{
    if(!closed||!last||cursor||editing||report?.offline||closed<=last.ts_event||closed-last.ts_event>14*86400000)return;
    if(dates && closed >= Date.parse(dates.end_date)+86400000)return;
    const timer=setTimeout(()=>setRevision(r=>r+1),3000);
    return ()=>clearTimeout(timer);
  },[dates,closed,last?.ts_event,cursor,editing,report?.offline]);
  useEffect(()=>{
    if(!single||(completed.current?.session===session&&completed.current.revision===revision))return;
    const controller=new AbortController();
    const id=setTimeout(()=>{
      request<Report>('backtest',{...session.settings,...session.dates,online:true,timeframe:session.tf,count:session.count,asset:session.asset,program:session.program,csv:session.csv},controller.signal)
      .then(result=>{if(!controller.signal.aborted){completed.current={session,revision};setError("");setReport(result)}})
      .catch(err=>{if(!controller.signal.aborted)setError(String(err))});
    },0);
    return ()=>{clearTimeout(id);controller.abort()};
  },[session,revision,single]);
  useEffect(()=>{
    if(!playing||!report) return;
    if(cursor>=report.bars.length){setPlaying(false);return}
    const id=setTimeout(()=>setCursor(cursor+1),550);
    return ()=>clearTimeout(id);
  },[playing,cursor,report]);

  function run(patch:Partial<Session>){
    setReport(null);setError('');setPlaying(false);setCursor(0);setPanel(false);setFocus(null);
    if(patch.program) setView(v=>({...v,ma:true,pane:v.pane?.includes('.')?null:v.pane}));
    if(!pending)setWork(null);
    setSession({...session,...patch});
  }
  function changeAsset(next:string,chartTf?:string){
    if(editing){
      if(next!==draft.asset)setWork({...draft,asset:next,csv:null});
      return;
    }
    if(radar&&!chartTf){setCandidate(next);return}
    const patch=assetChange(asset,next,tf,settings);
    if(chartTf){
      run({...patch,tf:chartTf,count:96,dates:null});go('chart');
    }else run(patch);
  }
  function create(copy:boolean){
    let n=1;
    const prefix=copy?draft.program.title.slice(0,36)+' 副本':'我的策略';
    while(catalog.programs.some(p=>p.title===prefix+' '+n))n++;
    const title=prefix+' '+n;
    setWork({...draft,index:-1,program:copy?{...draft.program,title}:{title,description:'',
      studies:[],entry:{logic:'ALL',confirm:1,rules:[{left:'close',op:'GT',right:'open',lag:0}]},
      exit:{logic:'ALL',confirm:1,rules:[{left:'close',op:'LT',right:'open',lag:0}]}}});
  }
  async function applyDraft(){
    const choice=draft.index;
    let picked={program:draft.program,index:choice};
    if(choice<0||choice>=base.programs.length){
      const title=draft.program.title.trim();
      if(!title||catalog.programs.some((p,i)=>i!==choice&&p.title===title))throw Error('請填寫未使用的策略名稱');
      const clean=await request<Program>('strategy',{...draft.program,title});
      const next=mine.slice();
      const target=choice<0?mine.length:choice-base.programs.length;
      next[target]=clean;
      localStorage.setItem(libraryKey,JSON.stringify(next));setMine(next);
      picked={index:target+base.programs.length,program:clean};
    }
    const patch=draft.asset===asset?{}:assetChange(asset,draft.asset,tf,settings);
    setWork(null);
    run({...patch,...picked,csv:draft.csv,...(draft.csv?{tf:'1d'}:{})});
    go('chart');
  }
  const edited=JSON.stringify(program)!==JSON.stringify(catalog.programs[index]);
  const activeAsset=editing?draft.asset:radar?candidate??asset:asset;
  return <div className="workspace">
    <header className="studio-header">
      <div className="masthead">
        <h1 className="row"><CandlestickChart size={21}/>TRAD PUBLIC <span>v2.6.0</span></h1>
        <WorkspaceNav nav={nav} draft={pending}/>
        <div className="row head-tools">
          <KittenDance/>
          <button className="control" onClick={()=>setUpDownMode(upDownMode==='intl'?'tw':upDownMode==='tw'?'cb':'intl')}>
            <Palette size={15}/>{upDownMode==='intl'?'綠漲紅跌':upDownMode==='tw'?'紅漲綠跌':'色盲藍橘'}
          </button>
          <button className="control" aria-label="切換主題" onClick={cycleThemeMode}>
            <Theme size={15}/>{themeMode==='dark'?'深色':themeMode==='light'?'淺色':'系統'}
          </button>
        </div>
      </div>
      {!paper&&<div className="row context-line">
        {editing?<div className="row editor-context">
          <strong>{draft.program.title||'未命名策略'}</strong>
          {pending?<><span className="text-warn" role="status">草稿未套用</span>
            <button className="control" onClick={()=>setWork(null)}>還原目前策略</button></>:
            <span className="text-secondary">已套用到回測</span>}
        </div>:<ViewNav nav={nav}/>}
        {single&&<span className="text-secondary" data-testid="actual-range">
          {csv?'CSV 匯入':report?.offline?'離線快照':cryptoAsset(asset)?'Binance '+(perp?'永續':'現貨'):report?.source||'Yahoo Finance'}
          {report&&!cursor&&<> · {dateOf(report.bars[0],tf)} 至 {dateOf(report.bars.at(-1)!,tf)} UTC · {frames[tf]} <b className={count&&report.bars.length<count?'text-warn':''}>{report.bars.length} 根{count&&report.bars.length<count?'（不足 '+count+' 根）':''}</b></>}
        </span>}
        {portfolio&&<span>組合共用策略、週期與成本，標的清單依市場分開保存</span>}
        {radar&&<span>掃描最新收盤條件 · 不會建立委託</span>}
        {page==='walk'&&<span>用過去資料選參數，再用後續行情測試</span>}
        {page==='risk'&&<span>觀察回撤與重抽報酬路徑</span>}
        {editing&&<span>套用前，回測與研究沿用原策略</span>}
      </div>}
      {!paper&&<div className="row head-strategy">
        {!portfolio&&<div className="row head-market">
          <MarketPicker asset={activeAsset} assets={catalog.assets} choose={changeAsset}/>
          {!editing&&!radar&&(perp?<label className="row leverage">逐倉槓桿上限
            <select aria-label="逐倉槓桿上限" value={settings.leverage} onChange={e=>run({settings:{...settings,leverage:Number(e.target.value)}})}>
              {Array.from({length:20},(_,i)=><option key={i} value={i+1}>{i+1}×</option>)}
            </select>
          </label>:!csv&&market(asset)==='加密貨幣'&&catalog.assets[contract]&&
            <button className="control" onClick={()=>changeAsset(contract)}>切換永續槓桿</button>)}
        </div>}
        {!editing&&<div className="row strategy-controls">
          <select className="strategy-picker font-semibold" aria-label="回測策略" value={index}
            onChange={e=>{const i=Number(e.target.value);run({index:i,program:catalog.programs[i]})}}>
            {catalog.programs.map((p,i)=><option key={i} value={i}>【只做多】 {i===index?program.title:p.title}{i===index&&edited?'（已調整）':''}{i!==index&&i<base.programs.length&&base.new_titles.includes(p.title)?'　NEW':''}</option>)}
          </select>
          {index<base.programs.length&&base.new_titles.includes(program.title)&&<span className="new-tag">NEW</span>}
          <button className="control" title={pending?'繼續編輯草稿':'編輯策略'} aria-label={pending?'繼續編輯草稿':'編輯策略'}
            onClick={()=>go('editor')}><PencilLine size={16}/></button>
          {!radar&&<button className="control" aria-expanded={panel} onClick={()=>setPanel(!panel)}><Settings2 size={15}/>回測參數</button>}
        </div>}
        {single&&!csv&&!cursor&&<div className={'row latest-price'+(live&&page==='chart'?' same-price':'')}><Price quote={quote} asset={asset} precision={report?.precision}/></div>}
        {editing&&<span className="text-secondary">回測標的 · {draft.csv?'CSV 日線':frames[tf]} · {currency(draft.asset)}</span>}
      </div>}
      <div hidden={editing||paper||radar}><BacktestWindow research={analysis} key={[asset,tf,count,dates?.start_date,dates?.end_date,settings.years].join('/')}
        asset={asset} csv={!!csv} tf={tf} count={count} dates={dates} years={settings.years}
        apply={(range,years)=>run({...range,settings:{...settings,years}})}/></div>
    </header>
    <main className="studio-content min-w-0 space-y-3">
      {panel&&!paper&&!editing&&!radar&&<Parameters asset={asset} settings={settings} research={analysis}
        apply={value=>run({settings:value})} close={()=>setPanel(false)}/>}
      <div hidden={!editing}>
        <Composer catalog={catalog} index={draft.index} draft={draft.program}
          change={value=>setWork(prev=>({...(prev??draft),program:value}))} asset={draft.asset}
          choose={i=>setWork({...draft,index:i,program:catalog.programs[i]})} csv={draft.csv}
          upload={value=>setWork({...draft,csv:value})} create={create} builtins={base.programs.length}
          apply={applyDraft}/>
      </div>
      <Research session={session} candidate={candidate??asset} tool={radar?'radar':analysis?page:null} open={changeAsset}/>
      {paper&&<PaperTrading catalog={catalog} initial={session} palette={palette} replay={trial} setReplay={setTrial}
        plans={plans} setPlans={setPlans} backtest={plan=>{
          const range=plan.tf===tf?{count,dates}:{count:plan.tf==='1d'?null:500,dates:null};
          run({...plan,...range,csv:null,settings:{...plan.settings,years:settings.years}});
          go('chart');
        }}/>}
      {portfolio&&<Portfolio key={market(asset)} catalog={catalog} asset={asset} program={program} settings={settings}
        tf={tf} count={count} dates={dates} palette={palette} switchMarket={changeAsset}
        openChart={next=>{run({asset:next,csv:null});go('chart')}}/>}
      {single&&<>
          {error ? <div role="alert" className="block-panel text-warn row">{error}
            <button className="control" onClick={()=>go('editor')}>調整策略</button>
            <button className="control" onClick={()=>run({csv:null,program:catalog.programs[index],settings:defaults,tf:"1d",count:null,dates:null})}>恢復預設</button>
          </div>: report && bars && last && shown && reference ? <>
            {report.notices.map(note=><p key={note} className="text-warn" role="status">{note}</p>)}
            {page==='ledger' ? <Ledger report={report}/> : <>
            <div className={'review '+(cursor?'replaying':'')}>
              <div className="min-w-0 flex flex-col">
                <section className="row quote">
                  {!cursor?<button className="control primary" onClick={()=>{setFocus(null);setCursor(Math.max(2,bars.length-100))}}><Play size={14}/>逐根重播</button>:
                    <div className="row">
                      <button className="control" disabled={cursor<=2} onClick={()=>setCursor(cursor-1)}>上根</button>
                      <button className="control primary" disabled={cursor>=report.bars.length} onClick={()=>setPlaying(!playing)}>{playing?'暫停':'播放'}</button>
                      <button className="control" disabled={cursor>=report.bars.length} onClick={()=>setCursor(cursor+1)}>下根</button>
                      <input type="range" min={2} max={report.bars.length} value={cursor} aria-label="重播進度" onChange={e=>setCursor(Number(e.target.value))}/>
                      <button className="control" onClick={()=>{setPlaying(false);setCursor(0)}}>結束重播</button>
                      <span className="text-secondary">僅回看圖表 · {cursor} / {report.bars.length} 根</span>
                      <button className="control" onClick={()=>{setTrial(true);go('paper')}}>歷史試跑<ArrowRight size={14}/></button>
                    </div>}
                  <div className="row price-line">
                    <b className={tone(shown.close-reference.close)}>{number(shown.close,report.precision)}</b>
                    <span className={tone(shown.close-reference.close)}>{pct(shown.close/reference.close-1)}</span>
                  </div>
                  <strong>{report.symbol} · {frames[tf]}</strong>
                  <span>{dateOf(shown,tf)}{tf!=='1d'?' UTC':''} {live?'未收盤':'已收盤'}</span>
                  <span>成交量 {number(shown.volume,0)}</span>
                  {!cursor && <span className="ml-auto trade-count">多／空筆數　<b className="text-up">{report.long} 多</b> / <b className="text-down">{report.short} 空</b></span>}
                </section>
                <SpotChart fitRange={!!dates} tf={tf} live={live} symbol={report.symbol} bars={bars} palette={palette} custom={report.custom}
                  view={view} setView={setView} focus={focus} replay={!!cursor} precision={report.precision}/>
              </div>
              {!cursor && <Summary r={report} settings={settings}/>}
            </div>
            {!cursor && <Trades r={report} focus={entry=>setFocus({entry})}/>}
            </>}
            <footer className="row justify-between text-secondary">
              <span>{csv?'CSV':market(asset)}　{dateOf(bars[0],tf)} 至 {dateOf(last,tf)} · 起始 {number(settings.capital,0)} {currency(asset)} · {perp?'保證金':'倉位'}上限 {settings.cap}% · 另取 {report.warmup} 根暖機 · 已計交易成本</span>
              <a href="https://www.tradingview.com/">Lightweight Charts™ © 2026 TradingView, Inc.</a>
            </footer>
          </>:<div className="block-panel text-secondary" role="status">正在回測 {symbol(asset)} · {program.title}…</div>}
        </>}
    </main>
  </div>;
}
export function App(){
  const [catalog,setCatalog]=useState<Catalog>();
  const [failed,setFailed]=useState(false);
  useEffect(()=>{void Promise.all([request<Catalog>('catalog'),request<Record<string,string>>('markets')]).then(([c,all])=>setCatalog({...c,assets:{...c.assets,'PERP:BTC/USDT':'Binance',...all}})).catch(()=>setFailed(true))},[]);
  return catalog?<Workspace catalog={catalog}/>:<div role="status" className="p-5 text-sm">{failed?'無法載入市場與策略，請確認服務已啟動並重新整理。':'載入市場與策略…'}</div>;
}
