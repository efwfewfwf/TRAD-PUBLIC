import { useEffect, useMemo, useState } from 'react';
import { Activity, FlaskConical, BookOpen, Briefcase, CandlestickChart, Monitor, Moon, Palette, Play, Settings2, SlidersHorizontal, Sun } from 'lucide-react';
import { useThemeSettings } from './theme/chartTheme';
import { KittenDance } from './components/KittenDance';
import { SpotChart, dateOf, initialView } from './components/SpotChart';
import { currency, defaults, market, frames, cryptoAsset, number, pct, request, symbol, tone,
  type Catalog, type Program, type Report, type Settings } from './components/studio';
import { BacktestWindow, type WindowSettings } from './components/BacktestWindow';
import { Parameters, Summary, Trades } from './components/Review';
import { MarketPicker, Price, useQuote } from './components/MarketPicker';
import { Ledger } from './components/Ledger';
import { Composer } from './components/Composer';
import { Research, type Tool } from './components/Research';
import { PaperTrading } from './components/PaperTrading';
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
  const [page,setPage]=useState<'chart'|'editor'|'ledger'|'portfolio'|'paper'|'research'>(()=>
    location.hash==='#research'?'research':location.hash==='#paper'?'paper':'chart');
  const [tool,setTool]=useState<Tool>('radar');
  const editing=page==='editor';
  const portfolio=page==='portfolio';
  const paper=page==='paper';
  const research=page==='research';
  const radar=research&&tool==='radar';
  const standalone=portfolio||paper||research;
  const [draft,setDraft]=useState(program);
  const [choice,setChoice]=useState(0);
  const [draftCsv,setDraftCsv]=useState<string|null>(null);
  const [view,setView]=useState(initialView);
  const [report,setReport]=useState<Report|null>(null);
  const [error,setError]=useState('');
  const [focus,setFocus]=useState<{entry:number}|null>(null);
  const [cursor,setCursor]=useState(0);
  const [playing,setPlaying]=useState(false);
  const bars=useMemo(()=>cursor?report?.bars.slice(0,cursor):report?.bars,[cursor,report]);
  const last=bars?.at(-1);
  const prev=bars?.at(-2);

  const quote=useQuote(asset,tf,!csv&&!cursor&&!editing&&!standalone);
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
    if(standalone)return;
    const controller=new AbortController();
    const id=setTimeout(()=>{
      request<Report>('backtest',{...session.settings,...session.dates,online:true,timeframe:session.tf,count:session.count,asset:session.asset,program:session.program,csv:session.csv},controller.signal)
      .then(result=>{if(!controller.signal.aborted){setError("");setReport(result)}})
      .catch(err=>{if(!controller.signal.aborted)setError(String(err))});
    },0);
    return ()=>{clearTimeout(id);controller.abort()};
  },[session,revision,standalone]);
  useEffect(()=>{
    if(!playing||!report) return;
    if(cursor>=report.bars.length){setPlaying(false);return}
    const id=setTimeout(()=>setCursor(cursor+1),550);
    return ()=>clearTimeout(id);
  },[playing,cursor,report]);

  function run(patch:Partial<Session>){
    setReport(null);setError('');setPlaying(false);setCursor(0);setPanel(false);if(editing)setPage('chart');setFocus(null);
    if(patch.program) setView(v=>({...v,ma:true,pane:v.pane?.includes('.')?null:v.pane}));
    setSession({...session,...patch});
  }
  function changeAsset(next:string,chartTf?:string){
    const nextMarket=market(next);
    const patch={
      asset:next,csv:null,tf:tf==='4h'&&!cryptoAsset(next)?'1h':tf,
      settings:{...settings,leverage:nextMarket==='永續合約'?settings.leverage:1,
        capital:market(asset)===nextMarket?settings.capital:nextMarket==='台股'?1000000:100000}
    };
    if(chartTf){
      run({...patch,tf:chartTf,count:96,dates:null});setPage('chart');
    }else if(editing){
      setSession({...session,...patch});setReport(null);setError('');
    } else run(patch);
    setDraftCsv(null);
  }
  function edit(){
    if(!editing){setChoice(index);setDraft(program);setDraftCsv(csv);}
    setPanel(false);setPlaying(false);setCursor(0);setPage('editor');
  }
  function create(copy:boolean){
    let n=1;
    const prefix=copy?draft.title.slice(0,36)+' 副本':'我的策略';
    while(catalog.programs.some(p=>p.title===prefix+' '+n))n++;
    const title=prefix+' '+n;
    setChoice(-1);setDraft(copy?{...draft,title}:{title,description:'',
      studies:[],entry:{logic:'ALL',confirm:1,rules:[{left:'close',op:'GT',right:'open',lag:0}]},
      exit:{logic:'ALL',confirm:1,rules:[{left:'close',op:'LT',right:'open',lag:0}]}});
    setPanel(false);setPage('editor');setCursor(0);setPlaying(false);if(!editing)setDraftCsv(csv);
  }
  async function save(){
    const title=draft.title.trim();
    if(!title||catalog.programs.some((p,i)=>i!==choice&&p.title===title))throw Error('請填寫未使用的策略名稱');
    const clean=await request<Program>('strategy',{...draft,title});
    const next=mine.slice();
    const target=choice<0?mine.length:choice-base.programs.length;
    if(target<0)throw Error('請先另存為新策略');
    next[target]=clean;
    localStorage.setItem(libraryKey,JSON.stringify(next));setMine(next);
    return {index:target+base.programs.length,program:clean};
  }
  const edited=JSON.stringify(program)!==JSON.stringify(catalog.programs[index]);
  return <div className="workspace">
    <header className="studio-header">
      <div className="row justify-between head-main">
        <div className="row head-market">
          <h1 className="flex items-center gap-2 text-base font-bold"><CandlestickChart size={22}/>TRAD PUBLIC
            <span className="text-muted font-normal text-xs">v2.5.0</span></h1>
          {!portfolio&&!paper && <MarketPicker asset={asset} assets={catalog.assets} choose={changeAsset}/>}
          {!editing && !portfolio && !paper && !radar && (perp ? <label className="row leverage">逐倉槓桿上限
            <select aria-label="逐倉槓桿上限" value={settings.leverage}
              onChange={e=>run({settings:{...settings,leverage:Number(e.target.value)}})}>
              {Array.from({length:20},(_,i)=><option key={i} value={i+1}>{i+1}×</option>)}
            </select>
          </label> : !csv&&market(asset)==='加密貨幣'&&catalog.assets[contract]&&
            <button className="control" onClick={()=>changeAsset(contract)}>切換永續槓桿</button>)}
          {!csv&&!cursor&&!editing&&!standalone&&<Price quote={quote} asset={asset} precision={report?.precision}/>}
        </div>
        <div className="row head-tools">
          <button className="control" onClick={()=>setUpDownMode(upDownMode==='intl'?'tw':upDownMode==='tw'?'cb':'intl')}>
            <Palette size={15}/>{upDownMode==='intl'?'綠漲紅跌':upDownMode==='tw'?'紅漲綠跌':'色盲藍橘'}
          </button>
          <button className="control" aria-label="切換主題" onClick={cycleThemeMode}>
            <Theme size={15}/>{themeMode==='dark'?'深色':themeMode==='light'?'淺色':'系統'}
          </button>
        </div>
      </div>
      {!editing && !paper && <div className="row mt-2 head-strategy">
        <select className="strategy-picker font-semibold" aria-label="回測策略" value={index}
          onChange={e=>{const i=Number(e.target.value);run({index:i,program:catalog.programs[i]})}}>
          {catalog.programs.map((p,i)=><option key={i} value={i}>【只做多】 {p.title}{i===index && edited?'（已調整）':''}{i!==index && i<base.programs.length && base.new_titles.includes(p.title)?'　NEW':''}</option>)}
        </select>
        {index<base.programs.length && base.new_titles.includes(program.title) && <span className="new-tag">NEW</span>}
        <button className="control" onClick={()=>create(false)}>＋ 新增策略</button>
        {!radar&&<button className="control" aria-expanded={panel} onClick={()=>setPanel(!panel)}><Settings2 size={15}/>回測參數</button>}
        {!standalone&&<span className="ml-auto text-secondary" data-testid="actual-range">
          {csv?'CSV 匯入':report?.offline?'離線快照':cryptoAsset(asset)?'Binance '+(perp?'永續':'現貨'):report?.source||'Yahoo Finance'}
          {report && !cursor && <> · {dateOf(report.bars[0],tf)} 至 {dateOf(report.bars.at(-1)!,tf)} UTC · {frames[tf]} <b className={count&&report.bars.length<count?'text-warn':''}>{report.bars.length} 根{count&&report.bars.length<count?'（不足 '+count+' 根）':''}</b></>}
        </span>}
      </div>}
      {!editing && !paper && !radar && <BacktestWindow research={research} key={[tf,count,dates?.start_date,dates?.end_date,settings.years].join('/')}
        asset={asset} csv={!!csv} tf={tf} count={count} dates={dates} years={settings.years}
        apply={(range,years)=>run({...range,settings:{...settings,years}})}/>}
    </header>
    <div className="studio-body">
      <nav className="rail" aria-label="工作區">
        <button className="nav-item" aria-pressed={page==='chart'} onClick={()=>setPage('chart')}><CandlestickChart size={19}/>圖表復盤</button>
        <button className="nav-item" aria-pressed={editing} onClick={edit}><SlidersHorizontal size={19}/>策略指標</button>
        <button className="nav-item" aria-pressed={page==='ledger'} onClick={()=>{
          setPlaying(false);setCursor(0);setPanel(false);setPage('ledger');
        }}><BookOpen size={19}/>會計總帳</button>
        <button className="nav-item" aria-pressed={portfolio} onClick={()=>{
          setPlaying(false);setCursor(0);setPanel(false);setFocus(null);setPage('portfolio');
        }}><Briefcase size={19}/>投資組合</button>
        <button className="nav-item" aria-pressed={paper} onClick={()=>{
          setPlaying(false);setCursor(0);setPanel(false);setFocus(null);setPage('paper');
        }}><Activity size={19}/>模擬交易</button>
        <button className="nav-item" aria-pressed={research} onClick={()=>{
          setPlaying(false);setCursor(0);setPanel(false);setFocus(null);setPage('research');
        }}><FlaskConical size={19}/>量化研究</button>
        <KittenDance/>
      </nav>
      <main className="min-w-0 space-y-3">
        {editing ? <Composer catalog={catalog} index={choice} draft={draft} change={setDraft} asset={asset}
          choose={i=>{setChoice(i);setDraft(catalog.programs[i])}} csv={draftCsv} upload={setDraftCsv}
          create={create} builtins={base.programs.length}
          apply={async()=>{
            const picked=choice<0||choice>=base.programs.length?await save():{index:choice,program:draft};
            run({...picked,csv:draftCsv,...(draftCsv?{tf:'1d'}:{})});
          }}/> : paper ? <PaperTrading catalog={catalog} initial={session} palette={palette}/> : research ? <>
          {panel && <Parameters asset={asset} settings={settings} apply={value=>run({settings:value})} close={()=>setPanel(false)}/>}
          <Research session={session} tool={tool} change={next=>{setTool(next);setPanel(false)}} open={changeAsset}/>
        </> : portfolio ? <>
          {panel && <Parameters asset={asset} settings={settings} apply={value=>run({settings:value})} close={()=>setPanel(false)}/>}
          <Portfolio key={market(asset)} catalog={catalog} asset={asset} program={program} settings={settings} tf={tf} count={count} dates={dates} palette={palette} switchMarket={changeAsset}/>
        </> : <>
          {panel && <Parameters asset={asset} settings={settings} apply={value=>run({settings:value})} close={()=>setPanel(false)}/>}
          {error ? <div role="alert" className="block-panel text-warn row">{error}
            <button className="control" onClick={edit}>調整策略</button>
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
                    </div>}
                  <div className="row price-line">
                    <b className={tone(shown.close-reference.close)}>{number(shown.close,report.precision)}</b>
                    <span className={tone(shown.close-reference.close)}>{pct(shown.close/reference.close-1)}</span>
                  </div>
                  <strong>{report.symbol} · {frames[tf]}</strong>
                  <span>{dateOf(shown,tf)}{tf!=='1d'?' UTC':''} {live?'未收盤':'已收盤'}</span>
                  <span>成交量 {number(shown.volume,0)}</span>
                  {!cursor && <span className="ml-auto">多／空筆數　<b className="text-up">{report.long} 多</b> / <b className="text-down">{report.short} 空</b></span>}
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
    </div>
  </div>;
}
export function App(){
  const [catalog,setCatalog]=useState<Catalog>();
  const [failed,setFailed]=useState(false);
  useEffect(()=>{void Promise.all([request<Catalog>('catalog'),request<Record<string,string>>('markets')]).then(([c,all])=>setCatalog({...c,assets:{...c.assets,'PERP:BTC/USDT':'Binance',...all}})).catch(()=>setFailed(true))},[]);
  return catalog?<Workspace catalog={catalog}/>:<div role="status" className="p-5 text-sm">{failed?'無法載入市場與策略，請確認服務已啟動並重新整理。':'載入市場與策略…'}</div>;
}
