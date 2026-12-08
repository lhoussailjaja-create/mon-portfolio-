/* Read-only Wafabourse OPCVM capture. Run inside the authenticated browser tab.
   No network requests, credentials, order clicks or account identifiers. */
(function captureWafaOpcvm(){
 const expected='https://clients.wafabourse.com';
 if(location.origin!==expected||location.pathname.replace(/\/+$/,'')!=='/ordres/opcvm')throw Error('Ouvrir Marchés > OPCVM > Actions.');
 const normalize=s=>String(s??'').normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/\s+/g,' ').trim().toUpperCase();
 const funds=new Map([
 ['ATTIJARI ACTIONS','ATTIJARI ACTIONS'],
 ['ATTIJARI AL MOUCHARAKA','ATTIJARI AL MOUCHARAKA'],
 ['ATTIJARI DIVIDEND FUND','ATTIJARI DIVIDEND FUND'],
 ['WG LOW VOLATILITY FACTOR FUND','WG LOW VOLATILITY FACTOR FUND'],
 ['WG LOW VOLATILITY FACTOR FUN','WG LOW VOLATILITY FACTOR FUND'],
 ['WG LOW VOLATILITY FACTOR','WG LOW VOLATILITY FACTOR FUND']]);
 const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Africa/Casablanca'}).format(new Date());
 function parseDate(s){
  const m=String(s).trim().match(/^(\d{2})\/(\d{2})\/(\d{4})$/);
  if(!m)throw Error('Date VL absente ou invalide');
  const d=m[3]+'-'+m[2]+'-'+m[1], t=Date.parse(d+'T00:00:00Z');
  if(!Number.isFinite(t)||new Date(t).toISOString().slice(0,10)!==d||d>today)throw Error('Date VL incohérente');
  return d;
 }
 function number(s){
  const t=String(s).replace(/[\s\u00a0\u202f]/g,'').replace(',','.');
  if(!/^\d+(?:\.\d+)?$/.test(t)||!Number.isFinite(Number(t))||Number(t)<=0)throw Error('VL invalide');
  return Number(t);
 }
 const candidates=[];
 for(const table of document.querySelectorAll('table,[role="table"],[role="grid"]')){
  const rows=[...table.querySelectorAll('tr,[role="row"]')];
  const cells=row=>[...row.querySelectorAll(':scope > th,:scope > td,:scope > [role="columnheader"],:scope > [role="gridcell"],:scope > [role="cell"]')];
  for(const row of rows){
   const labels=cells(row).map(c=>normalize(c.innerText||c.textContent));
   const vi=labels.findIndex(x=>x==='DERNIERE VL'),di=labels.findIndex(x=>x==='DATE'||x==='DATE VL');
   if(vi>=1&&di>=1&&vi!==di){candidates.push({rows,cells,vi,di});break;}
  }
 }
 if(candidates.length!==1)throw Error('Tableau OPCVM absent ou ambigu.');
 const {rows,cells,vi,di}=candidates[0], result=new Map();
 for(const row of rows){
  const c=cells(row);if(c.length<=Math.max(vi,di))continue;
  const name=funds.get(normalize(c[0].innerText||c[0].textContent));
  if(!name)continue;
  if(result.has(name))throw Error('Doublon: '+name);
  result.set(name,{name,vl:number(c[vi].innerText||c[vi].textContent),vl_date:parseDate(c[di].innerText||c[di].textContent)});
 }
 if(result.size!==4)throw Error('Capture incomplète: '+result.size+'/4 OPCVM.');
 return {schema:'wafa-opcvm-v1',source:'Wafabourse OPCVM',currency:'MAD',captured_at:new Date().toISOString(),funds:[...result.values()]};
})();