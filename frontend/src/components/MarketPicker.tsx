import { useEffect, useMemo, useState } from 'react';
import { Search, X } from 'lucide-react';
import { cryptoAsset, market, markets, number, request, symbol } from './studio';
import type { UTCTimestamp } from 'lightweight-charts';
import type { Candle } from './SpotChart';

export function MarketPicker({assets,asset,choose,label,disabled}:{assets:Record<string,string>;asset:string;choose:(key:string)=>void;label?:string;disabled?:boolean}){
  const [query,setQuery]=useState('');
  const [open,setOpen]=useState(false);
  const [limit,setLimit]=useState(60);
  const group=market(asset);
  const matches=useMemo(()=>{
    const q=query.trim().toUpperCase().replaceAll('/','');
    const keys=Object.keys(assets).filter(k=>market(k)===group);
    if(!q)return keys;
    const score=(k:string)=>{
      const id=symbol(k).replace('/','');
      return id===q||symbol(k).split(/[./]/)[0]===q?0:id.startsWith(q)?1:2;
    };
    return keys.filter(k=>symbol(k).replace('/','').includes(q)||assets[k].toUpperCase().includes(q))
      .sort((a,b)=>score(a)-score(b));
  },[query,group,assets]);
  function pick(id:string){setOpen(false);setQuery('');setLimit(60);choose(id)}
  return <>
    <select aria-label="市場" value={group} onChange={e=>pick(['BTC','PERP:BTC/USDT','2330.TW','AAPL'][e.target.selectedIndex])}>
      {markets.map(m=><option key={m}>{m}</option>)}
    </select>
    <div className="picker" onBlur={e=>{if(!e.currentTarget.contains(e.relatedTarget))setOpen(false)}}>
      <button className="control font-semibold" aria-label={label ?? "交易標的"} disabled={disabled} aria-expanded={open} onClick={()=>{setOpen(!open);setQuery('');setLimit(60)}}>
        <Search size={15}/>{label??<>{symbol(asset)} <span className="truncate text-secondary">{assets[asset]}</span></>} ▾
      </button>
      {open && <div className="block-panel choices">
        <div className="row">
          <input autoFocus aria-label="搜尋標的" className="min-w-0 flex-1" placeholder="搜尋代碼、交易對或名稱" value={query}
            onChange={e=>{setQuery(e.target.value);setLimit(60)}}
            onKeyDown={e=>{if(e.key==='Escape')setOpen(false); if(e.key==='Enter'&&!e.nativeEvent.isComposing&&matches.length)pick(matches[0])}}/>
          <button aria-label="關閉搜尋" onClick={()=>setOpen(false)}><X size={16}/></button>
        </div>
        <p>{group} · {matches.length.toLocaleString()} 筆　{cryptoAsset(asset)?'Binance':'依來源提供行情'}</p>
        <div className="choice-list">
          {matches.slice(0,limit).map(k=><button key={k} aria-pressed={asset===k} onClick={()=>pick(k)}>
            <strong>{symbol(k)}</strong><span className="truncate text-secondary">{assets[k]}</span>
          </button>)}
          {limit<matches.length&&<button onClick={()=>setLimit(limit+100)}>顯示更多</button>}
          {!matches.length&&<p>找不到標的，請確認市場與代碼。</p>}
        </div>
      </div>}
    </div>
  </>;
}

type Quote={asset:string;tf:string;price:string;timestamp:number;active:boolean;previous:number|null;
  bar:Candle & {is_final:boolean;ends:number}};
export function useQuote(asset:string,tf:string,enabled:boolean){
  const [data,setData]=useState<Quote>();
  const [lost,setLost]=useState(false);
  useEffect(()=>{
    setData(undefined); setLost(false);
    if(!enabled)return;
    const ctl=new AbortController();
    const crypto=cryptoAsset(asset);
    let timer:number;
    let ws:WebSocket|undefined;
    let idle:number;
    // Crypto: one REST snapshot, then Binance kline stream pushes; on disconnect or 15 s of silence, retry from REST.
    function stream(){
      const host=market(asset)==='永續合約'?'wss://fstream.binance.com/market/ws/':'wss://data-stream.binance.vision/ws/';
      const sock=ws=new WebSocket(host+symbol(asset).replace('/','').toLowerCase()+'@kline_'+tf);
      const arm=()=>{clearTimeout(idle);idle=window.setTimeout(()=>sock.close(),15000)};
      arm();
      sock.onmessage=e=>{
        arm();
        const {E,k}=JSON.parse(e.data as string);
        if(!k)return;
        const ends=k.T+1;
        setData({asset,tf,price:k.c,timestamp:E,active:true,previous:k.t-(ends-k.t),bar:{
          ts_event:k.t,time:k.t/1000 as UTCTimestamp,ts_init:Date.now(),ends,
          open:+k.o,high:+k.h,low:+k.l,close:+k.c,volume:+k.v,is_final:k.x,actions:[],hist:null,
        }});
        setLost(false);
      };
      sock.onclose=()=>{
        clearTimeout(idle);
        if(ctl.signal.aborted)return;
        setLost(true);
        timer=window.setTimeout(tick,3000);
      };
    }
    async function tick(){
      try {
        const q=await request<Quote>('quote?asset='+encodeURIComponent(asset)+'&tf='+tf,undefined,ctl.signal);
        if(ctl.signal.aborted)return;
        setData(q);setLost(false);
        if(crypto)return stream();
      }catch{if(!ctl.signal.aborted)setLost(true)}
      if(!ctl.signal.aborted)timer=window.setTimeout(tick,crypto?3000:10000);
    }
    void tick();
    return ()=>{ctl.abort();clearTimeout(timer);clearTimeout(idle);ws?.close()};
  },[asset,tf,enabled]);
  return {data:enabled&&data?.asset===asset&&data.tf===tf?data:undefined,lost};
}
export function Price({quote,asset,precision}:{quote:ReturnType<typeof useQuote>;asset:string;precision?:number}){
  const {data:q,lost}=quote;
  if(!q)return <span className="text-secondary">{lost?'報價中斷，重新連線中':'連接行情中…'}</span>;
  const age=Date.now()-q.timestamp;
  const label=lost?'中斷 · 上次報價':!q.active?'休市 · 最近成交':!cryptoAsset(asset)?'股票 · 可能延遲':age>15000?'最近成交':'即時成交';
  return <span className="live-quote row">
    <span className={lost?'text-warn':'text-secondary'}>{label}</span>
    <b className="mono-data text-base" data-testid="live-price">{number(q.price,precision??Math.min(10,Math.max(2,q.price.split('.')[1]?.length??0)))}</b>
    <time className="text-secondary">{new Date(q.timestamp).toLocaleString('zh-TW',{hour12:false})}</time>
  </span>;
}
