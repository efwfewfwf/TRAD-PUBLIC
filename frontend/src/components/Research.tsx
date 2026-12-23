import { useEffect, useId, useRef, useState } from 'react';
import { ArrowUpRight, Download, Play, Plus, RefreshCw, X } from 'lucide-react';
import { csv as saveCsv } from './download';
import { cryptoAsset, frames, market, pct, request, symbol, tone,
  type Program, type Settings } from './studio';
import type { Dates } from './BacktestWindow';

export type Tool='radar'|'risk'|'walk';
type Session={asset:string; program:Program; tf:string; count:number|null; dates:Dates|null; settings:Settings; csv:string|null};
type Source={source:string; offline:boolean; start:number; end:number; notices:string[]};
type Signal=Source & {last:number; change:number; closed:number; prices:number[]; entry:boolean; exit:boolean;
  prior_entry:boolean; prior_exit:boolean; conditions:{text:string;ok:boolean}[]};
type Scenarios=Source & {drawdown:number; series:number[]; peak:number; trough:number; recovery:number|null;
  times:number[]; equity:number[]; bands:number[][]; loss:number; median_dd:number; dd10:number; flat:boolean; trades:number};
type Fold={start:number; end:number; train_size:number; test_size:number; pick:number; fallback:boolean;
  samples:{value:number;trades:number;net:number}[];drawdown:number; net:number; trades:number};
type Walk=Source & {grid:number[];folds:Fold[];total:number};
const utc=(ms:number)=>new Date(ms).toISOString().slice(0,16).replace('T',' ');
const colors=['var(--down-main)','var(--accent-main)','var(--up-main)'];
const names:Record<string,string>={stop:'ATR 停損倍數',volatility:'年化波動目標 (%)',cooldown:'出場冷卻根數'};

function Spark({values}:{values:number[]}){
  const lo=Math.min(...values),range=Math.max(...values)-lo||1;
  const points=values.map((n,i)=>(100*i/(values.length-1))+','+(26-24*(n-lo)/range)).join(' ');
  return <svg width="106" height="29" viewBox="0 0 100 28" aria-label="最近 32 根收盤價" className={tone(values.at(-1)!-values[0])}>
    <polyline points={points} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round"/>
  </svg>;
}

function Plot({values,labels,band=false}:{values:number[][];labels:string[];band?:boolean}){
  const uid=useId();
  const low=Math.min(0,...values.flat()),high=Math.max(0,...values.flat());
  const range=high-low||.01;
  const x=(i:number)=>1000*i/(values[0].length-1);
  const y=(v:number)=>8+184*(high-v)/range;
  const pts=values.map(row=>row.map((v,i)=>x(i)+','+y(v)));
  const shade=band?pts[0].concat([...pts[2]].reverse()):['0,'+y(0),...pts[0],'1000,'+y(0)];
  return <div className="research-plot">
    <div className="plot-labels">{[0,1,2,3,4].map(i=><span key={i}>{pct(high-i*range/4)}</span>)}</div>
    <svg preserveAspectRatio="none" viewBox="0 0 1000 200" role="img" aria-label={band?'區塊重抽報酬分布':'歷史淨值回撤'}>
      <defs><linearGradient id={uid} x1="0" y1="0" x2="0" y2="1">
        <stop stopColor={band?colors[1]:colors[0]} stopOpacity=".28"/>
        <stop offset="1" stopColor={band?colors[1]:colors[0]} stopOpacity=".05"/>
      </linearGradient></defs>
      {[0,1,2,3,4].map(i=><line key={i} x1="0" y1={8+46*i} x2="1000" y2={8+46*i} stroke="var(--border-strong)"/>)}
      <line x1="0" x2="1000" y1={y(0)} y2={y(0)} stroke="var(--text-muted)" strokeDasharray="4 5"/>
      <polygon points={shade.join(' ')} fill={'url(#'+uid+')'}/>
      {pts.map((row,i)=><polyline key={i} fill="none" stroke={colors[i]} strokeWidth={i===1?2.5:1.5}
        vectorEffect="non-scaling-stroke" strokeLinejoin="round" points={row.join(' ')}/>)}
    </svg>
    <div className="plot-times">{labels.map((l,i)=><span key={i}>{l}</span>)}</div>
  </div>;
}

const watchKey='trad.watch.v1';
function readList(asset:string):string[]{
  try{
    const saved=JSON.parse(localStorage.getItem(watchKey)??'null');
    if(Array.isArray(saved)&&saved.every(s=>typeof s==='string'))return Array.from(new Set<string>(saved)).slice(0,12);
  }catch{/* use the starting list */}
  return Array.from(new Set([asset,'BTC','ETH','SOL','2330.TW','AAPL']));
}
function conditionText(value:string, program:Program){
  const ops:Record<string,string>={GT:'>',LT:'<',GTE:'≥',LTE:'≤',EQ:'=',CROSS_ABOVE:'上穿',CROSS_BELOW:'下穿'};
  let text=value.replace('EntryLong: ','進場　').replace('ExitLong: ','出場　');
  for(const s of program.studies){
    text=text.replaceAll(s.alias+'.value',s.name==='FORMULA'?s.alias:[s.name,s.params.period].filter(Boolean).join(' '));
  }
  return text.replace(/lag\((\d+), ([^)]+)\)/g,'$1 根前 $2')
    .replace(/ (GT|GTE|LT|LTE|EQ|CROSS_ABOVE|CROSS_BELOW) /g,(_,op)=>' '+ops[op]+' ')
    .replace(/\bclose\b/g,'收盤價').replace(/\bopen\b/g,'開盤價').replace(/\bvolume\b/g,'成交量');
}
function signalText(row:Signal){
  if(row.entry&&row.exit)return '進出場皆成立';
  if(row.entry)return row.prior_entry?'進場成立':'新進場訊號';
  if(row.exit)return row.prior_exit?'出場成立':'新出場訊號';
  return '等待條件';
}
type Scan=Record<string,Signal|string>;
function Watchlist({session,open,active,asset}:{session:Session;active:boolean;asset:string;open:(asset:string,tf:string)=>void}){
  const {program}=session;
  const [list,setList]=useState(()=>readList(asset));
  const [customTf,setTf]=useState<string>();
  const tf=customTf??session.tf;
  const [auto,setAuto]=useState(false);
  const [filter,setFilter]=useState('all');
  const [rows,setRows]=useState<Scan>({});
  const [pending,setPending]=useState(false);
  const [selected,select]=useState('');
  const [revision,refresh]=useState(0);
  const [events,setEvents]=useState<string[]>([]);
  const last=useRef<Record<string,number>>({});
  useEffect(()=>{if(!active)return;try{localStorage.setItem(watchKey,JSON.stringify(list))}catch{/* Session-only list */}},[list,active]);
  useEffect(()=>{last.current={};setEvents([]);setRows({})},[program,tf]);
  useEffect(()=>{
    if(!active)return;
    const ctl=new AbortController();
    let timer:number;
    async function scan(){
      setPending(true);
      const queue=[...list];
      async function worker(){
        while(queue.length&&!ctl.signal.aborted){
          const key=queue.shift()!;
          try {
            if(tf==='4h'&&!cryptoAsset(key))throw Error('股票不提供 4 小時線');
            const row=await request<Signal>('research',{asset:key,program,timeframe:tf,tool:'radar',online:true},ctl.signal);
            if(ctl.signal.aborted)return;
            setRows(old=>({...old,[key]:row}));
            if(!row.offline&&last.current[key]!==row.closed&&((row.entry&&!row.prior_entry)||(row.exit&&!row.prior_exit))){
              setEvents(old=>[utc(row.closed)+' UTC　'+symbol(key)+'　'+signalText(row),...old].slice(0,12));
            }
            if(!row.offline)last.current[key]=row.closed;
          }catch(e){if(!ctl.signal.aborted)setRows(old=>({...old,[key]:String(e)}))}
        }
      }
      await Promise.all([worker(),worker()]);
      if(ctl.signal.aborted)return;
      setPending(false);
      if(auto)timer=window.setTimeout(scan,60000);
    }
    const first=window.setTimeout(scan,90);
    return ()=>{ctl.abort();clearTimeout(first);clearTimeout(timer)};
  },[active,list,program,tf,auto,revision]);
  const detail=rows[selected];
  const visible=list.filter(key=>{
    const row=rows[key];
    return filter==='all'||(row&&typeof row!=='string'&&(filter==='entry'?row.entry:row.exit));
  });
  return <div className="space-y-3">
    <div className="row research-actions">
      <button className="control" disabled={list.includes(asset)||list.length>=12}
        onClick={()=>setList([...list,asset])}><Plus size={15}/>{symbol(asset)} {list.includes(asset)?'已加入':'加入自選'}</button>
      <select aria-label="雷達週期" value={tf} onChange={e=>setTf(e.target.value===session.tf?undefined:e.target.value)}>
        {Object.entries(frames).map(([k,v])=><option value={k} key={k}>{v}</option>)}
      </select>
      {customTf&&<button className="control" onClick={()=>setTf(undefined)}>跟隨回測週期</button>}
      <select aria-label="訊號篩選" value={filter} onChange={e=>setFilter(e.target.value)}>
        <option value="all">全部訊號</option><option value="entry">進場成立</option><option value="exit">出場成立</option>
      </select>
      <label className="row"><input type="checkbox" checked={auto} onChange={e=>setAuto(e.target.checked)}/>每分鐘更新</label>
      <button className="control primary ml-auto" disabled={pending||!list.length} onClick={()=>refresh(n=>n+1)}>
        <RefreshCw size={14} className={pending?'animate-spin':''}/>{pending?'掃描中':'重新掃描'}</button>
    </div>
    <section className="block-panel">
      <div className="row justify-between"><h3>自選標的 · {list.length} / 12</h3>
        <span className="text-secondary">{program.title} · 已收盤 {frames[tf]}</span></div>
      <p>從上方選取市場與標的，再按「加入自選」。依最近 96 根與指標暖機資料計算，點選訊號查看條件。這裡只判斷規則，不代表已成交。</p>
      <div className="overflow-auto mt-3">
        <table className="w-full whitespace-nowrap research-table watch-table"><thead><tr>
          {['標的','收盤價','單期變動','近 32 根','策略訊號','收盤時間 (UTC)','來源','操作'].map(h=><th key={h}>{h}</th>)}
        </tr></thead>
        <tbody>{visible.map(k=>{
          const row=rows[k];
          return <tr key={k}>
            <td><b>{symbol(k)}</b><small>{market(k)}</small></td>
            {!row||typeof row==='string'?<td colSpan={6} className={row?'text-warn':'text-secondary'}>{row||'等待行情…'}</td>:<>
              <td>{row.last.toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:row.last<10?8:2})}</td>
              <td className={tone(row.change)}>{pct(row.change)}</td>
              <td><Spark values={row.prices}/></td>
              <td><button className={'signal-link '+(row.entry===row.exit?'text-secondary':row.entry?'text-up':'text-down')}
                aria-label={symbol(k)+' 訊號條件'} aria-expanded={selected===k} onClick={()=>select(selected===k?'':k)}>{signalText(row)} ▾</button></td>
              <td>{utc(row.closed)}</td><td className={row.offline?'text-warn':'text-secondary'}>{row.source}</td>
            </>}
            <td><div className="flex justify-end gap-2">
              <button className="control" disabled={tf==='4h'&&!cryptoAsset(k)} onClick={()=>open(k,tf)} aria-label={'打開 '+symbol(k)+' 圖表'}><ArrowUpRight size={15}/>圖表</button>
              <button aria-label={'移除自選 '+symbol(k)} onClick={()=>setList(list.filter(x=>x!==k))}><X size={16}/></button>
            </div></td>
          </tr>;
        })}</tbody></table>
      </div>
      {!visible.length&&<p>目前沒有符合篩選的標的。</p>}
    </section>
    {visible.includes(selected)&&detail&&typeof detail!=='string'&&<section className="block-panel">
      <h3>{symbol(selected)} · {signalText(detail)}</h3>
      <div className="lab-checks">{detail.conditions.map(c=><div key={c.text}>
        <span className={c.ok?'text-up':'text-secondary'}>{c.ok?'達成':'未達成'}</span>　{conditionText(c.text,program)}
      </div>)}</div>
    </section>}
    <section className="block-panel"><h3>本次訊號提醒</h3>
      {events.map(e=><p key={e}>{e}</p>)}
      {!events.length&&<p>目前沒有新訊號。最新一根由未成立轉為成立時在此提醒，離線快照不觸發。離開此頁即停止掃描。</p>}
    </section>
  </div>;
}

function RiskView({r}:{r:Scenarios}){
  const horizon=r.bands[0].length-1;
  const recovery=r.recovery===null?'期末尚未回復':(r.recovery-r.trough)+' 根後回復';
  return <>
    {(r.flat||r.trades<5)&&<div role="note" className="text-warn">已平倉 {r.trades} 筆，樣本偏少。重抽路徑不能補足未曾出現的市場狀況。</div>}
    <div className="research-grid">
      <section className="block-panel">
        <div className="row justify-between"><h3>歷史回撤</h3>
          <button className="control" onClick={()=>saveCsv('drawdown',[['UTC','淨值','回撤比例'],...r.times.map((t,i)=>[utc(t),r.equity[i],r.series[i]])])}>
            <Download size={14}/>匯出曲線</button></div>
        <div className="lab-number text-down">{pct(r.drawdown)}</div>
        <p>{r.drawdown===0?'期間沒有回撤':utc(r.times[r.peak])+' 高點 → '+utc(r.times[r.trough])+' 谷底 · '+recovery}</p>
        <Plot values={[r.series]} labels={[0,.5,1].map(x=>utc(r.times[Math.floor((r.times.length-1)*x)]).slice(0,10))}/>
      </section>
      <section className="block-panel">
        <div className="row justify-between"><h3>報酬路徑 · 1,000 次抽樣</h3>
          <button className="control" onClick={()=>saveCsv('paths',[['經過根數','P10','P50','P90'],...r.bands[0].map((_,i)=>[i,...r.bands.map(b=>b[i])])])}>
            <Download size={14}/>匯出分位數</button></div>
        <div className="lab-number">{(r.loss*100).toFixed(1)}% <small>路徑期末虧損</small></div>
        <div className="row mt-1">{r.bands.map((b,i)=><span key={i} style={{color:colors[i]}}>P{[10,50,90][i]} {pct(b.at(-1)!)}</span>)}</div>
        <Plot values={r.bands} labels={['起點',horizon/2+' 根',horizon+' 根']} band/>
      </section>
    </div>
    <section className="block-panel"><h3>如何解讀情境</h3>
      <p>沿用這次回測的扣費後淨值，隨機抽取連續數根的報酬，再串成 1,000 條路徑。固定亂數種子，重跑同一份資料可得到相同結果。</p>
      <p>各路徑最大回撤的中位數為 {pct(r.median_dd)}，第 10 百分位為 {pct(r.dd10)}。色帶呈現每個時點的第 10 到 90 百分位，僅描述這份歷史樣本的重組結果，不能當作未來報酬或虧損機率。</p>
    </section>
  </>;
}

function WalkView({w,parameter}:{w:Walk;parameter:string}){
  return <>
    <section className="block-panel">
      <div className="row justify-between">
        <h3>逐段前推驗證 · {names[parameter]}</h3>
        <button className="control" onClick={()=>saveCsv('walk-forward',[
          ['起始 UTC','結束 UTC','訓練根數','測試根數',names[parameter],'淨報酬','最大回撤','平倉數'],
          ...w.folds.map(f=>[utc(f.start),utc(f.end),f.train_size,f.test_size,f.pick,f.net,f.drawdown,f.trades])])}><Download size={14}/>匯出驗證</button>
      </div>
      <div className={'lab-number '+tone(w.total)}>{pct(w.total)} <small>三段測試報酬連乘</small></div>
      <p>前半段為初始訓練資料，後半段切成三個連續區間。每次僅用該段開始前的資料選參數。每段重新暖機、空手起算，段末按淨值計價，沒有跨段持倉。</p>
      <div className="fold-timeline">{w.folds.map((f,i)=><div key={i}>
        <span style={{width:100*f.train_size/(w.folds.at(-1)!.train_size+w.folds.at(-1)!.test_size)+'%'}}>訓練 {f.train_size} 根</span>
        <b style={{flexGrow:f.test_size}}>測試 {i+1}</b>
        <i style={{flexGrow:w.folds.slice(i+1).reduce((n,x)=>n+x.test_size,0)}}/>
      </div>)}</div>
      <div className="overflow-auto"><table className="w-full whitespace-nowrap research-table walk-table">
        <thead><tr>{['測試區間 (UTC)','根數','採用參數','扣費淨報酬','最大回撤','平倉數'].map(h=><th key={h}>{h}</th>)}</tr></thead>
        <tbody>{w.folds.map(f=><tr key={f.start}><td>{utc(f.start)}<span className="walk-separator"> 至 </span>{utc(f.end)}</td><td>{f.test_size}</td>
          <td>{f.pick}{f.fallback?'（原設定）':''}</td><td className={tone(f.net)}>{pct(f.net)}</td>
          <td className="text-down">{pct(f.drawdown)}</td><td>{f.trades}</td></tr>)}</tbody>
      </table></div>
      {w.folds.some(f=>f.trades<5)&&<p className="text-warn">部分區間平倉不到 5 筆，樣本有限，請拉長區間再檢查。</p>}
    </section>
    <section className="block-panel">
      <h3>參數敏感度 · 訓練期間淨報酬</h3>
      <p>每輪測試原值和相鄰設定，從有平倉的組合中選訓練淨報酬最高者。同分時優先接近原值，皆無平倉則保留原值。反覆查看測試結果再調參會影響驗證的獨立性。</p>
      <div className="overflow-auto mt-2"><table className="w-full whitespace-nowrap research-table">
        <thead><tr><th>{names[parameter]}</th>{w.folds.map((f,i)=><th key={i}>第 {i+1} 輪 · {f.train_size} 根</th>)}</tr></thead>
        <tbody>{w.grid.map((v,j)=><tr key={v}><td>{v}</td>{w.folds.map(f=>
          <td key={f.start} className={f.pick===v?'bg-accent-soft text-accent':''}>{f.pick===v?'採用　':''}{pct(f.samples[j].net)} · {f.samples[j].trades} 筆</td>)}</tr>)}</tbody>
      </table></div>
    </section>
  </>;
}

function Analysis({session,tool}:{session:Session;tool:'walk'|'risk'}){
  const [parameter,setParameter]=useState('stop');
  const [horizon,setHorizon]=useState(60);
  const [block,setBlock]=useState(5);
  const [result,setResult]=useState<Walk|Scenarios>();
  const [error,setError]=useState('');
  const [busy,setBusy]=useState(false);
  const pending=useRef<AbortController|null>(null);
  useEffect(()=>{
    setResult(undefined);setError('');setBusy(false);
    return ()=>pending.current?.abort();
  },[session,parameter,block,horizon]);
  function execute(){
    pending.current?.abort();
    const ctl=new AbortController();
    pending.current=ctl;
    setBusy(true);setError('');setResult(undefined);
    const {asset,program,tf,count,settings,csv,dates}=session;
    request<Walk|Scenarios>('research',{...settings,...dates,asset,program,timeframe:tf,count,csv,
      online:true,tool,parameter,block,horizon},ctl.signal)
      .then(data=>{if(!ctl.signal.aborted)setResult(data)})
      .catch(e=>{if(!ctl.signal.aborted)setError(String(e))})
      .finally(()=>{if(!ctl.signal.aborted)setBusy(false)});
  }
  return <div className="space-y-3">
    <div className="row research-actions">
      {tool==='walk'?<label className="row">驗證參數<select aria-label="驗證參數" value={parameter} onChange={e=>setParameter(e.target.value)}>
        {Object.entries(names).map(([k,n])=><option key={k} value={k}>{n}</option>)}</select></label>:<>
        <label className="row">路徑長度<select value={horizon} onChange={e=>setHorizon(+e.target.value)}>
          {[20,60,120,250].map(n=><option key={n} value={n}>{n} 根</option>)}</select></label>
        <label className="row">抽樣區塊<select value={block} onChange={e=>setBlock(+e.target.value)}>
          {[1,5,10,20].map(n=><option key={n} value={n}>{n} 根</option>)}</select></label>
      </>}
      <button className="control primary" disabled={busy} onClick={execute}>
        <Play size={14}/>{busy?'計算中…':tool==='walk'?'執行前推驗證':'執行風險模擬'}</button>
      {busy&&<button className="control" onClick={()=>{pending.current?.abort();setBusy(false)}}>停止等待</button>}
      <span className="text-secondary ml-auto">{session.csv?'CSV':symbol(session.asset)} · {frames[session.tf]} · {session.program.title}</span>
    </div>
    {error&&<div className="block-panel text-warn" role="alert">{error}</div>}
    {result?<><div className="row text-secondary">{result.source} · {utc(result.start)} 至 {utc(result.end)} UTC
      {result.notices.map(note=><span key={note} className="text-warn">{note}</span>)}</div>
      {'bands' in result?<RiskView r={result}/>:<WalkView w={result} parameter={parameter}/>}</>:
      !error&&<section className="block-panel"><h3>{busy?'正在使用選定的行情和交易成本計算…':tool==='walk'?'檢查參數換到下一段行情後的表現':'用歷史淨值模擬其他可能的報酬路徑'}</h3>
        <p>{tool==='walk'?'沿用上方回測設定，每輪只用當時已知資料選參數，再測試後續行情。至少需要 120 根有效 K 棒。':'調整上方回測區間與抽樣長度，再執行 1,000 次區塊抽樣，查看回撤、期末虧損比例與報酬分布。'}</p></section>}
  </div>;
}

export function Research({session,tool,candidate,open}:{
  session:Session;tool:Tool|null;candidate:string;open:(asset:string,tf:string)=>void;
}){
  const [visited,setVisited]=useState(false);
  useEffect(()=>{if(tool==='radar')setVisited(true)},[tool]);
  return <div className="research" hidden={!tool}>
    <div hidden={tool!=='radar'}>
      {(visited||tool==='radar')&&<Watchlist active={tool==='radar'} session={session} asset={candidate} open={open}/>}
    </div>
    <div hidden={tool!=='walk'}><Analysis session={session} tool="walk"/></div>
    <div hidden={tool!=='risk'}><Analysis session={session} tool="risk"/></div>
  </div>;
}
