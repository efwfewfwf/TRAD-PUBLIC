import { useEffect, useState } from 'react';
import { Activity, BookOpen, Briefcase, CandlestickChart, FlaskConical, Radar, ShieldCheck, SlidersHorizontal, Workflow } from 'lucide-react';

const reviews = [
  {page:'chart', label:'圖表復盤', icon:CandlestickChart},
  {page:'portfolio', label:'投資組合', icon:Briefcase},
  {page:'ledger', label:'會計總帳', icon:BookOpen},
] as const;
const studies = [
  {page:'research', label:'訊號雷達', icon:Radar},
  {page:'walk', label:'分段驗證', icon:Workflow},
  {page:'risk', label:'風險情境', icon:ShieldCheck},
] as const;
type Review = typeof reviews[number]['page'];
type Study = typeof studies[number]['page'];
export type Page = Review | Study | 'editor' | 'paper';

function currentPage():Page {
  const key = location.hash.slice(1);
  if (key === 'editor' || key === 'paper') return key;
  return [...reviews, ...studies].find(item => item.page === key)?.page ?? 'chart';
}
export function useWorkspacePage() {
  const [page, setPage] = useState(currentPage);
  const [review, rememberReview] = useState<Review>('chart');
  const [study, rememberStudy] = useState<Study>('research');
  const reviewing = page === 'chart' || page === 'portfolio' || page === 'ledger';
  const researching = page === 'research' || page === 'walk' || page === 'risk';

  useEffect(() => {
    const sync = () => setPage(currentPage());
    window.addEventListener('hashchange', sync);
    return () => window.removeEventListener('hashchange', sync);
  }, []);
  useEffect(() => {
    if (reviewing) rememberReview(page);
    if (researching) rememberStudy(page);
  }, [page, reviewing, researching]);
  function go(next:Page) {
    if (next === page) return;
    location.hash = next;
    setPage(next);
    window.scrollTo(0,0);
  }
  return {page, go, reviewing, researching, review, study};
}

type Navigation = ReturnType<typeof useWorkspacePage>;

export function WorkspaceNav({nav, draft}:{nav:Navigation;draft:boolean}) {
  const groups = [
    {label:'策略開發', icon:SlidersHorizontal, page:'editor', active:nav.page==='editor'},
    {label:'回測驗證', icon:CandlestickChart, page:nav.review, active:nav.reviewing},
    {label:'量化研究', icon:FlaskConical, page:nav.study, active:nav.researching},
    {label:'模擬交易', icon:Activity, page:'paper', active:nav.page==='paper'},
  ] as const;
  return <nav className="workspace-nav" aria-label="工作區">
    {groups.map(({label, icon:Icon, page, active}) =>
      <button key={label} aria-label={label} aria-pressed={active}
        aria-description={page==='editor'&&draft?'有尚未套用的草稿':undefined} onClick={()=>nav.go(page)}>
        <Icon size={17}/>{label}
        {page==='editor'&&draft&&<i aria-hidden="true" title="有尚未套用的草稿"/>}
      </button>)}
  </nav>;
}

export function ViewNav({nav}:{nav:Navigation}) {
  const choices = nav.reviewing ? reviews : studies;
  return <nav className="view-nav" aria-label={nav.reviewing?'回測工具':'研究工具'}>
    {choices.map(({label, icon:Icon, page}) =>
      <button key={page} aria-pressed={nav.page===page} onClick={()=>nav.go(page)}>
        <Icon size={15}/>{label}
      </button>)}
  </nav>;
}
