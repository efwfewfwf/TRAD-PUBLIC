import { download } from './download';
import { useState } from 'react';
import { CodeXml, FileSpreadsheet, Plus, Trash2, Play } from 'lucide-react';
import { request, symbol, type Catalog, type Group, type Program, type Rule, type Study } from './studio';

const operations = { GT: '>', LT: '<', GTE: '≥', LTE: '≤', EQ: '=', CROSS_ABOVE: '向上穿越', CROSS_BELOW: '向下穿越' };
const trash = <Trash2 size={15} className="text-down" />;

function Conditions({ title, group, update, refs }: {
  title: string; group: Group; update: (value: Group) => void; refs: string[];
}) {
  function patch(index: number, value: Partial<Rule>) {
    update({ ...group, rules: group.rules.map((r, i) => i === index ? { ...r, ...value } : r) });
  }
  return <section className="block-panel">
    <h3>{title}</h3>
    <div className="row mb-3">
      <select aria-label={title + '邏輯'} value={group.logic} onChange={e => update({ ...group, logic: e.target.value as Group['logic'] })}>
        <option value="ALL">全部成立 AND</option><option value="ANY">任一成立 OR</option>
      </select>
      <label>確認 <input type="number" min={1} max={20} required value={group.confirm || ''}
        onChange={e => update({ ...group, confirm: Number(e.target.value) })} /> 根</label>
      <button className="control" type="button" disabled={group.rules.length >= 10}
        onClick={() => update({ ...group, rules: [...group.rules, { left: 'close', op: 'GT', right: refs[5] ?? 'open', lag: 0 }] })}>＋ 條件</button>
    </div>
    {group.rules.map((r, i) => <div className="rule" key={i}>
      <select aria-label="左側數列" value={r.left} onChange={e => patch(i,{ left: e.target.value })}>
        {refs.map(k => <option key={k}>{k}</option>)}
      </select>
      <select aria-label="比較方式" value={r.op} onChange={e => patch(i,{op:e.target.value})}>
        {Object.entries(operations).map(([k,v]) => <option key={k} value={k}>{v}</option>)}
      </select>
      <select aria-label="右側數列" value={typeof r.right === 'number' ? '' : r.right}
        onChange={e => patch(i,{ right: e.target.value || 0, lag: 0 })}>
        <option value="">常數值</option>{refs.map(k => <option key={k}>{k}</option>)}
      </select>
      {typeof r.right === 'number' ? <input required type="number" step="any" aria-label="常數值"
        value={Number.isFinite(r.right) ? r.right : ''} onChange={e => patch(i,{ right: e.target.valueAsNumber })} />
        : <label><input type="number" required min={0} max={100} aria-label="落後根數" value={r.lag}
          onChange={e => patch(i,{ lag: Number(e.target.value) })} /> 根前</label>}
      <button type="button" title="移除條件" disabled={group.rules.length === 1}
        onClick={() => update({ ...group, rules: group.rules.filter((_,j) => j !== i) })}>{trash}</button>
    </div>)}
  </section>;
}

function Imports({ asset, add, upload, csv, draft }: {
  draft:Program; asset: string; add: (s: Study) => void; upload: (text: string | null) => void; csv: string | null;
}) {
  const [formula, setFormula] = useState('(ema(close, fast) - ema(close, slow)) / atr(14)');
  const [python, setPython] = useState(false);
  const [pane, setPane] = useState<Study['pane']>('oscillator');
  const [alias, setAlias] = useState('vol_momentum');
  const [json, setJson] = useState('{"fast":12,"slow":26}');
  const [message,setMessage] = useState('');
  const [text, setText] = useState(csv ?? '');
  const [csvMessage, setCsvMessage] = useState('');
  async function certify(importIt: boolean) {
    try {
      const params = JSON.parse(json);
      const data = await request<{cuts:number[]}>('formula', { code: formula, params });
      if (importIt) add({alias, name:'FORMULA',code:formula,params,pane});
      setMessage('已通過 ' + data.cuts.length + ' 次截斷檢查' + (importIt ? '，已掛載到目前策略。' : '。'));
    } catch (err) { setMessage(err instanceof Error ? err.message : '請檢查公式'); }
  }
  return <div className="space-y-3 min-w-0">
    <section className="block-panel space-y-3">
      <h3><CodeXml size={18} />自訂指標匯入</h3>
      <div className="row">
        {[false,true].map(mode => <button className="control" key={String(mode)} aria-pressed={python === mode}
          onClick={() => {
            if (mode === python) return;
            setFormula(mode ? 'def indicator(close):\n    return ' + formula : formula.split('return ').pop() ?? '');
            setPython(mode); setMessage('');
          }}>{mode ? 'Python 公式' : '公式表達式'}</button>)}
      </div>
      <div className="row">
        <input aria-label="自訂指標代號" className="flex-1 min-w-0" value={alias} onChange={e => setAlias(e.target.value)} />
        <select aria-label="指標位置" value={pane} onChange={e => setPane(e.target.value as Study['pane'])}>
          <option value="oscillator">副圖震盪器</option><option value="overlay">主圖疊加</option>
        </select>
      </div>
      <textarea aria-label="公式" value={formula} rows={4} onChange={e=>{setFormula(e.target.value);setMessage('')}}/>
      <p>支援 sma、ema、rsi、atr、shift 與四則運算。Python 僅接受單一 return，不執行外部程式。</p>
      <label>預設參數 JSON<input className="w-full mt-1" value={json} onChange={e=>{setJson(e.target.value);setMessage('')}}/></label>
      <div className="row">
        <button className="control" onClick={()=>void certify(false)}>截斷檢查</button>
        <button className="control primary" onClick={()=>void certify(true)}>檢查並掛載</button>
      </div>
      <p role="status">{message}</p>
    </section>
    {asset.startsWith("PERP:")?<section className="block-panel"><h3>永續合約行情</h3><p>使用 Binance 合約 K 線和歷史資金費。CSV 匯入適用於股票和現貨日線。</p></section>:<section className="block-panel space-y-3">
      <h3><FileSpreadsheet size={17}/>匯入 CSV 日線</h3>
      <p>套用 {symbol(asset)} 的市場成本。請使用已收盤日線，日期按時間遞增，股息可加 dividend 欄。自行選股可能有存活者偏差。</p>
      <input className="w-full" aria-label="選取 CSV" type="file" accept=".csv,text/csv" onChange={async e => {
        const file=e.target.files?.[0]; if (!file) return;
        if (file.size > 1000000) {setCsvMessage('檔案上限為 1 MB');return;}
        setText(await file.text()); setCsvMessage('');
      }}/>
      <textarea rows={4} aria-label="CSV 日線" placeholder={'timestamp,open,high,low,close,volume\n2024-01-01,100,105,98,102,3000'} value={text} onChange={e=>setText(e.target.value)}/>
      <div className="row"><button className="control" disabled={!text.trim()} onClick={async()=>{
        try {await request('backtest',{asset,csv:text,program:draft});upload(text);setCsvMessage('已載入，按「套用並回測」開始。');}
        catch(e){setCsvMessage(String(e))}
      }}>載入本次行情</button>
      {csv && <button className="control" onClick={()=>{upload(null);setText('');setCsvMessage('已切回內建行情')}}>使用內建行情</button>}</div>
      <p role="status">{csvMessage}</p>
    </section>}
  </div>;
}

export function Composer({catalog,index,draft,change,choose,apply,asset,csv,upload,create,builtins}:{
  catalog:Catalog;index:number;draft:Program;change:(p:Program)=>void;choose:(i:number)=>void;
  create:(copy:boolean)=>void;builtins:number;apply:()=>Promise<void>;asset:string;csv:string|null;upload:(text:string|null)=>void;
}) {
  const personal=index<0||index>=builtins;
  const [saving,setSaving]=useState(false);
  const [kind,setKind]=useState('EMA');
  const [warning,setWarning]=useState('');
  const refs=['close','open','high','low','volume', ...draft.studies.flatMap(s =>
    (catalog.specs[s.name]?.outputs ?? ['value']).map(k=>s.alias+'.'+k))];
  function add(study:Study) {
    if (draft.studies.length>=12) throw new Error('最多掛載 12 個指標');
    if (!/^[A-Za-z][A-Za-z0-9_]{0,24}$/.test(study.alias) || draft.studies.some(s=>s.alias===study.alias))
      throw new Error('請使用不同的英文指標代號');
    change({...draft,studies:[...draft.studies,study]}); setWarning('');
  }
  return <div className="composer">
    <section className="block-panel">
      <div className="row justify-between"><h3>策略庫（{catalog.programs.length} 套）</h3>
      <button className="control" onClick={()=>{create(false);setWarning('')}}>＋ 新增策略</button></div>
      <div className="row my-2">
        <button type="button" className="control" onClick={async()=>{
          try {
            const program=await request<Program>('strategy',draft);
            download('TRAD-strategy.json',JSON.stringify(program,null,2),'application/json');
            setWarning('');
          } catch(e){setWarning(String(e))}
        }}>匯出策略 JSON</button>
        <label className="control cursor-pointer relative has-[:focus-visible]:outline">匯入策略 JSON
          <input type="file" className="sr-only" accept=".json,application/json" onChange={async e=>{
            const file=e.target.files?.[0];e.target.value='';
            if(!file)return;
            try {
              if(file.size>100000)throw Error('策略檔上限 100 KB。');
              const program=await request<Program>('strategy',JSON.parse(await file.text()));
              let title=program.title.trim(),n=1;
              while(catalog.programs.some(p=>p.title===title))title=program.title.slice(0,38)+' 匯入 '+n++;
              create(false);change({...program,title});setWarning('');
            } catch(err){setWarning('匯入失敗，請確認策略 JSON 格式。 '+String(err))}
          }}/>
        </label>
      </div>
      {catalog.programs.map((p,i)=><button className="preset" key={p.title} aria-pressed={i===index} onClick={()=>{choose(i);setWarning('')}}>
        <span className="row font-semibold">{i>=builtins?"我的 · ":""}{p.title}
          {i<builtins && catalog.new_titles.includes(p.title) && <span className="new-tag">NEW</span>}
          <small className="ml-auto whitespace-nowrap text-secondary">僅做多</small>
        </span>
        <span className="block mt-2 text-secondary">{p.description}</span>
      </button>)}
    </section>
    <form className="space-y-3 min-w-0" onSubmit={async e=>{e.preventDefault();setSaving(true);setWarning("");try{await apply()}catch(err){setWarning(String(err))}finally{setSaving(false)}}}>
      <section className="block-panel">
        <div className="row justify-between mb-3">
          <h3>1. 掛載指標與參數</h3>
          <button type="button" className="control" onClick={()=>create(true)}>另存新策略</button>
          <button disabled={saving} className="control primary"><Play size={14}/>{personal?'儲存並回測':'套用並回測'}</button>
        </div>
        {personal&&<div className="space-y-2 mb-3">
          <input required aria-label="策略名稱" placeholder="策略名稱" className="w-full" value={draft.title} maxLength={50} onChange={e=>change({...draft,title:e.target.value})}/>
          <input aria-label="策略說明" placeholder="策略說明（選填）" className="w-full" value={draft.description} maxLength={150} onChange={e=>change({...draft,description:e.target.value})}/>
          <p>儲存在目前瀏覽器，可從首頁選擇此策略。</p>
        </div>}
        <div className="row">
          <select className="flex-1 min-w-0" aria-label="掛載指標" value={kind} onChange={e=>setKind(e.target.value)}>
            {Object.values(catalog.specs).map(s=><option key={s.name} value={s.name}>{s.name} · {s.label}</option>)}
          </select>
          <button type="button" className="control" disabled={draft.studies.length>=12} onClick={()=>{
            let n=1;while (draft.studies.some(s=>s.alias===kind.toLowerCase()+n)) n++;
            add({name:kind,alias:kind.toLowerCase()+n,params:Object.fromEntries(catalog.specs[kind].params.map(p=>[p.name,p.default]))});
          }}><Plus size={14}/>加入指標</button>
        </div>
        {draft.studies.map((s,i)=><div key={s.alias} className="study row">
          <strong className="text-accent">{s.alias}</strong> {s.name}
          {s.code && <>
            {!personal && catalog.programs[index].studies.some(study=>study.code===s.code)
              && catalog.new_titles.includes(draft.title) && <span className="new-tag">NEW</span>}
            <code className="text-secondary break-all">{s.code}</code>
          </>}
          {Object.entries(s.params).map(([key,value])=>{
            const spec=catalog.specs[s.name]?.params.find(p=>p.name===key);
            return <label key={key}>{key} <input required type="number" step={spec?.step??'any'} min={spec?.min_value} max={spec?.max_value}
              value={Number.isFinite(value)?value:''} onChange={e=>change({...draft,studies:draft.studies.map((v,j)=>i!==j?v:{...s,params:{...s.params,[key]:e.target.valueAsNumber}})})}/></label>;
          })}
          <button type="button" className="ml-auto" aria-label={'移除 '+s.alias} onClick={()=>{
            if ([...draft.entry.rules,...draft.exit.rules].some(r=>[r.left,r.right].some(k=>String(k).startsWith(s.alias+'.')))) {
              setWarning('請先修改引用 '+s.alias+' 的進出場條件。');return;
            }
            change({...draft,studies:draft.studies.filter((_,j)=>j!==i)});setWarning('');
          }}>{trash}</button>
        </div>)}
        {warning && <p className="text-warn">{warning}</p>}
      </section>
      <Conditions title="2. 自動做多進場條件" refs={refs} group={draft.entry} update={entry=>change({...draft,entry})}/>
      <Conditions title="3. 自動做多出場條件" refs={refs} group={draft.exit} update={exit=>change({...draft,exit})}/>
    </form>
    <Imports key={asset} draft={draft} asset={asset} csv={csv} upload={upload} add={add}/>
  </div>;
}
