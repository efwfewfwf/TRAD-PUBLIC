import type { Candle } from './SpotChart';

export interface Study {
  alias: string; name: string; params: Record<string, number>; code?: string; pane?: 'overlay' | 'oscillator';
}
export interface Rule { left: string; op: string; right: number | string; lag: number }
export interface Group { logic: 'ALL' | 'ANY'; confirm: number; rules: Rule[] }
export interface Program {
  title: string; description: string; studies: Study[]; entry: Group; exit: Group;
}
export interface Spec {
  name: string; label: string; pane: string; outputs: string[];
  params: { name: string; default: number; min_value: number; max_value: number; step: number }[];
}
export interface Catalog {
  assets: Record<string,string>; specs: Record<string,Spec>; programs: Program[]; new_titles:string[]; snapshot_assets:string[];
}
export const markets = ['加密貨幣','永續合約','台股','美股'];
export const market = (asset: string) => asset.startsWith('PERP:')?'永續合約':
  /\.TWO?$/.test(asset)?'台股':asset.startsWith('SPOT:')||['BTC','ETH','SOL','BNB','XRP','DOGE'].includes(asset)?'加密貨幣':'美股';
export const cryptoAsset=(asset:string)=>['加密貨幣','永續合約'].includes(market(asset));
export const symbol = (asset:string) => asset.includes(':')?asset.split(':')[1]:market(asset)==='加密貨幣'?asset+'/USDT':asset;
export const currency = (asset:string) => market(asset)==='台股'?'TWD':market(asset)==='美股'?'USD':symbol(asset).split('/')[1];
export const frames:Record<string,string>={'1m':'1 分','5m':'5 分','15m':'15 分','30m':'30 分','1h':'1 小時','4h':'4 小時','1d':'日線'};
export const number = (n: number | string, digits = 2) =>
  Number(n).toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: digits });
export const pct = (n: number) => (n > 0 ? '+' : '') + (n * 100).toFixed(2) + '%';
export const tone = (n: number) => n > 0 ? 'text-up' : n < 0 ? 'text-down' : 'text-primary';
export const defaults = { years: 3, volatility: 20, stop: 2.5, take_profit: null as number | null,
  capital: 100000, cap: 95, leverage: 1, fee_bps: 10, slip_bps: 5, cooldown: 1 };
export type Settings = typeof defaults;
export function assetChange(asset:string,next:string,tf:string,settings:Settings){
  const group=market(next);
  return {
    asset:next,csv:null,tf:tf==='4h'&&!cryptoAsset(next)?'1h':tf,
    settings:{...settings,leverage:group==='永續合約'?settings.leverage:1,
      capital:market(asset)===group?settings.capital:group==='台股'?1000000:100000},
  };
}
interface Trade {
  id: string; return_on_capital:number; entry: number; exit: number; buy: string; sell: string; qty: string; net: string;
  leverage:number; margin:string; funding:string; cost: string; mae: string; mfe: string; r: string; equity: string; reason: string; held: number; regime: string;
}
interface Posting { account:string; debit:string; credit:string }
interface Entry { entry_id:string; event_type:string; ts_booked:number; postings:Posting[] }
interface TrialBalance {
  is_balanced:boolean; total_debits:string; total_credits:string; nav:string; cash_balance:string;
  long_market_value:string; realized_pnl:string; unrealized_pnl:string; dividend_funding_income:string;
  total_expenses:string; slippage_attribution:string;
}
export interface Report {
  trial_balance:TrialBalance; journal_entries:Entry[];
  notices:string[]; warmup:number; leverage:number; liquidations:number; avg_exposure:number;
  offline:boolean;source:string;perp:boolean;bars: Candle[]; precision:number; trades: Trade[]; currency: string; symbol: string; ending_equity: string;
  gross: number; net: number; win: number; drawdown: number; long: number; short: number; edge: number;
  gate: 'PASS' | 'WARN_LOW_SAMPLE' | 'FAIL'; reasons: string[]; benchmark: number; sharpe: number;
  sortino: number; profit_factor: number; payoff: number; cagr: number;
  custom: {key: string; overlay: boolean}[];
}

export async function request<T>(path: string, payload?: unknown, signal?: AbortSignal): Promise<T> {
  const response = await fetch('/api/' + path, payload === undefined ? {signal} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload), signal,
  });
  if (!response.ok) {
    const detail = (await response.json().catch(() => ({}))).detail;
    throw new Error(typeof detail === 'string' ? detail : '請檢查參數、條件與輸入的數值範圍。');
  }
  return response.json();
}
