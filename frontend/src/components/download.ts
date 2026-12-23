export function download(name:string,contents:string,type:string) {
  const url=URL.createObjectURL(new Blob([contents],{type}));
  const a=document.createElement('a');
  a.href=url;
  a.download=name;
  a.click();
  window.setTimeout(()=>URL.revokeObjectURL(url),1000);
}

type Cell=string|number;
export function csv(name:string,rows:Cell[][]) {
  const escape=(cell:Cell)=>{
    const text=String(cell);
    const safe=/^\s*[=+@-]/.test(text)&&!Number.isFinite(Number(text))?"'"+text:text;
    return '"'+safe.replaceAll('"','""')+'"';
  };
  download('TRAD-'+name+'.csv','\ufeff'+rows.map(row=>row.map(escape).join(',')).join('\r\n'),'text/csv;charset=utf-8');
}
