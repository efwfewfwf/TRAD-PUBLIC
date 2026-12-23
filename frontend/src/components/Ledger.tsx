import { csv } from './download';
import { useState } from 'react';
import { CheckCircle2, ChevronLeft, ChevronRight, Info, TriangleAlert } from 'lucide-react';
import { number, tone, type Report } from './studio';

const events: Record<string, string> = {
  CAPITAL_DEPOSIT: '投入本金（暖機起日）', FILL_BUY: '買入', FILL_SELL: '賣出',
  CASH_DIVIDEND: '現金股息', CASH_INTEREST: '現金利息',
  FUNDING_INCOME: '收取資金費', FUNDING_EXPENSE: '支付資金費',
};
const accounts: Record<string, string> = {
  '1000': '現金', '1100': '持倉成本', '1200': '保證金', '2000': '借款負債',
  '3000': '投入資本', '4000': '已實現交易損益', '4100': '股息、利息及資金費收入',
  '5000': '交易手續費', '5100': '交易稅', '5200': '滑點備查', '5299': '滑點備查對抵',
  '5300': '借款及資金費支出',
};

// Keep the original decimal digits, including sub-cent postings.
function amount(value: string) {
  const [whole, fraction = ''] = value.split('.');
  const decimals = fraction.replace(/0+$/, '').padEnd(2, '0');
  return whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + decimals;
}

const pageSize = 25;
export function Ledger({ report }: { report: Report }) {
  const { trial_balance: tb, journal_entries: entries, currency } = report;
  const [page, setPage] = useState(0);
  const pages = Math.ceil(entries.length / pageSize);
  const current = Math.min(page, Math.max(0, pages - 1));
  const start = current * pageSize;
  const rows = entries.slice(start, start + pageSize);
  const metrics = [
    ['期末淨值', tb.nav], ['現金餘額', tb.cash_balance], ['持倉市值', tb.long_market_value],
    ['已實現交易損益', tb.realized_pnl], ['未實現損益', tb.unrealized_pnl],
    ['股息、利息及資金費收入', tb.dividend_funding_income], ['費用合計', tb.total_expenses],
    ['滑點備查', tb.slippage_attribution],
  ];
  return <div className="ledger space-y-3">
    <div className="row justify-between">
      <h2>會計總帳</h2>
      <span className="text-secondary">{report.symbol} · {currency}</span>
    </div>
    <p role="note" className="flex items-start gap-2 rounded-lg bg-accent-soft px-3 py-2.5 leading-relaxed">
      <Info aria-hidden="true" size={16} className="mt-0.5 shrink-0 text-accent"/>
      <span><strong className="text-accent">僅供回測模擬</strong>　本金、餘額、損益與分錄均為模擬結果，不涉及真實資金，也不會實際下單或扣款。</span>
    </p>
    <section className="block-panel">
      <div className="row justify-between">
        <h3>期末試算表</h3>
        {tb.is_balanced
          ? <span className="row text-secondary"><CheckCircle2 size={16}/>借貸平衡</span>
          : <span className="row text-warn" role="alert"><TriangleAlert size={16}/>借貸不平衡</span>}
      </div>
      <dl>{metrics.map(([label, value]) =>
        <div key={label}><dt>{label}</dt>
          <dd className={label.includes('損益') ? tone(+value) : ''} title={amount(value)}>{number(value)}</dd>
        </div>
      )}</dl>
      <div className="row totals">
        <span>借方合計 <strong>{amount(tb.total_debits)}</strong></span>
        <span>貸方合計 <strong>{amount(tb.total_credits)}</strong></span>
      </div>
      <p>滑點已反映在成交價，備查分錄不再扣款。費用合計包含手續費、交易稅和支付的資金費。</p>
    </section>
    <section className="block-panel">
      <div className="row justify-between mb-3">
        <h3>總帳分錄 <span className="text-secondary font-normal">{entries.length} 筆</span></h3>
        <button className="control ml-auto" disabled={!entries.length} onClick={()=>csv('ledger',[
          ['標的','幣別','分錄號','UTC','事件','科目編號','科目','借方','貸方'],
          ...entries.flatMap(e=>e.postings.map(p=>[report.symbol,currency,e.entry_id,new Date(e.ts_booked).toISOString(),
            events[e.event_type]??e.event_type,p.account,accounts[p.account]??p.account,p.debit,p.credit])),
        ])}>匯出全部分錄 CSV</button>
        {pages > 1 && <div className="row">
          <button className="control" aria-label="上一頁分錄" disabled={!current}
            onClick={()=>setPage(current-1)}><ChevronLeft size={16}/></button>
          <span aria-live="polite">{current + 1} / {pages}</span>
          <button className="control" aria-label="下一頁分錄" disabled={current+1>=pages}
            onClick={()=>setPage(current+1)}><ChevronRight size={16}/></button>
        </div>}
      </div>
      <div className="overflow-auto max-h-[55vh]" key={current}>
        <table className="w-full whitespace-nowrap" aria-label="總帳分錄">
          <thead><tr>{['分錄號','時間 (UTC)','事件','會計科目','借方','貸方'].map(h=><th key={h}>{h}</th>)}</tr></thead>
          {rows.map(entry => <tbody key={entry.entry_id}>
            {entry.postings.map((p,i) => <tr key={i}>
              {i===0 && <>
                <td rowSpan={entry.postings.length}>{entry.entry_id}</td>
                <td rowSpan={entry.postings.length}>{new Date(entry.ts_booked).toISOString().slice(0,19).replace('T',' ')}</td>
                <td rowSpan={entry.postings.length}>{events[entry.event_type] ?? entry.event_type}</td>
              </>}
              <td><span className="text-muted">{p.account}</span>　{accounts[p.account]}</td>
              <td>{+p.debit ? amount(p.debit) : '—'}</td>
              <td>{+p.credit ? amount(p.credit) : '—'}</td>
            </tr>)}
          </tbody>)}
        </table>
      </div>
    </section>
  </div>;
}
