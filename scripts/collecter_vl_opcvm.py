"""ASFIM NAV collector. Keep existing name-keyed archive and all historical NAVs."""
import argparse
import io
import json
import math
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from openpyxl import load_workbook

BASE = 'https://asfim.ma/api/fundshare.php?endpoint=performances%2Fexport&date='
ARCHIVE = Path('vl-opcvm.json')

def read_xlsx(data, today, expected=None):
    wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    try:
        rows = iter(wb.active.values)
        title = str(next(rows)[0])
        match = re.fullmatch(r'Tableau des performances (quotidiennes|hebdomadaires) au (\d{2}-\d{2}-\d{4})', title.strip(), re.I)
        if not match:
            raise ValueError('Titre ASFIM non reconnu')
        day = datetime.strptime(match[2], '%d-%m-%Y').date()
        if day > today or (expected is not None and day != expected):
            raise ValueError('Date XLSX incoherente')
        headers = [str(x).strip().upper() for x in next(rows)]
        cols = [headers.index(k) for k in ('CODE ISIN','OPCVM','PÉRIODICITÉ VL','VL')]
        records = {}; rejected = 0
        for row in rows:
            isin, name, period, value = (row[i] for i in cols)
            if not isin and not name: continue
            isin, name, period = (str(x or '').strip().upper() for x in (isin,name,period))
            if not re.fullmatch(r'MA[A-Z0-9]{10}',isin) or not name or period not in ('QUOTIDIENNE','HEBDOMADAIRE') or type(value) not in (int,float) or not math.isfinite(value) or value <= 0:
                rejected += 1; continue
            if match[1].lower() == 'quotidiennes' and period != 'QUOTIDIENNE':
                raise ValueError('Periodicite incoherente')
            record = (name, period, value)
            if isin in records and records[isin] != record:
                raise ValueError('ISIN contradictoire: '+isin)
            records[isin] = record
        if not records: raise ValueError('Aucune VL exploitable')
        if len({r[0] for r in records.values()}) != len(records):
            raise ValueError('Noms ambigus: archive non modifiee')
        print(f'{day}: {len(records)} OPCVM; {rejected} lignes rejetees; {match[1]}')
        return day, match[1].lower(), records
    finally:
        wb.close()

def download(day):
    url = BASE + day.isoformat()
    req = Request(url, headers={'User-Agent':'MonPortfolio/3.0','Accept':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet','Referer':'https://asfim.ma/publications/tableaux-des-performances/'})
    with urlopen(req, timeout=15) as response:
        if not response.geturl().startswith('https://asfim.ma/'):
            raise ValueError('Redirection non autorisee')
        data = response.read(8_000_001)
        if len(data)>8_000_000 or not data.startswith(b'PK\x03\x04'):
            raise ValueError('Reponse non XLSX')
        return data

def collect(today):
    batches=[]; kinds=set()
    # Recheck every business date, including holes in the archive.
    # Scheduled runs retry missing/empty files without inventing NAVs.
    for n in range(10):
        day=today-timedelta(days=n)
        if day.weekday()>=5: continue
        try:
            batch=read_xlsx(download(day),today,day)
        except Exception as exc:
            print(f'::warning::ASFIM {day}: {exc}'); continue
        batches.append(batch); kinds.add(batch[1])
    if not batches: print('::warning::ASFIM indisponible: anciennes VL conservees')
    if len(kinds)!=2: print('::warning::Une periodicite de publication manque')
    return batches

def mark_freshness(archive, batches, today):
    checked_at=datetime.now(ZoneInfo('Africa/Casablanca')).isoformat()
    # Require at least the preceding working day's daily NAV, or the
    # preceding Friday's weekly NAV. Same-day publication is not assumed.
    daily=today-timedelta(days=1)
    while daily.weekday()>=5: daily-=timedelta(days=1)
    weekly=today-timedelta(days=1)
    while weekly.weekday()!=4: weekly-=timedelta(days=1)
    seen={}
    for day,kind,records in batches:
        for isin,(_,period,value) in records.items():
            seen.setdefault(isin,{})[day.isoformat()]=value
    for item in archive.values():
        period=item.get('periodicity')
        expected=(daily if period=='QUOTIDIENNE' else weekly).isoformat()
        values=item.get('values',{})
        verified=[d for d,v in seen.get(item.get('isin'),{}).items()
                  if d in values and math.isclose(values[d],v,rel_tol=0,abs_tol=0.000001)]
        latest=max(verified,default=None)
        status='verified' if latest and latest>=expected else 'pending' if batches else 'unavailable'
        item['asfim_check']={'checked_at':checked_at,'expected_date':expected,
                             'latest_verified_date':latest,'status':status}
    return archive

def merge(archive, batches, today):
    index={}
    for name, item in archive.items():
        if item.get('isin'):
            if item['isin'] in index: raise ValueError('ISIN archive en double')
            index[item['isin']]=name
    changes=0; conflicts=0; seen=set()
    for day, kind, records in sorted(batches,key=lambda b:b[0]):
        key=day.isoformat(); url=BASE+key
        for isin,(name,period,value) in records.items():
            old_name=index.get(isin,name)
            if old_name != name:
                # Keep existing name key for compatibility with portfolio positions.
                name=old_name
            item=archive.setdefault(name,{'values':{}})
            if item.get('isin',isin)!=isin:
                raise ValueError('Collision de nom: '+name)
            index[isin]=name; seen.add(isin)
            values=item.setdefault('values',{}); sources=item.setdefault('sources_by_date',{})
            for d in values:
                if item.get('source'): sources.setdefault(d,item['source'])
            if key in values and not math.isclose(values[key],value,rel_tol=0,abs_tol=0.000001):
                conflicts+=1; print(f'::warning::Conflit {name} {key}: archive={values[key]}, ASFIM={value}'); continue
            if key not in values: changes+=1
            values[key]=value; sources[key]=url
            item.update(isin=isin,periodicity=period,source=sources.get(max(values),item.get('source',url)))
    stale=0
    for name,item in archive.items():
        values=item.get('values',{})
        if not values: continue
        latest=max(values); age=(today-date.fromisoformat(latest)).days
        threshold=3 if item.get('periodicity')=='QUOTIDIENNE' else 10
        if age>threshold or item.get('isin') not in seen: stale+=1
    print(f'BILAN fonds={len(archive)} vus={len(seen)} nouvelles_VL={changes} conflits={conflicts} a_verifier={stale}')
    return archive

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--file',action='append',type=Path,default=[])
    parser.add_argument('--archive',type=Path,default=ARCHIVE)
    parser.add_argument('--output',type=Path)
    args=parser.parse_args()
    if args.file and (not args.output or args.output.resolve()==args.archive.resolve()):
        parser.error('Test local: --output distinct obligatoire')
    today=datetime.now(ZoneInfo('Africa/Casablanca')).date()
    # Local fixtures are historical and never published automatically.
    batches=[read_xlsx(p.read_bytes(),today) for p in args.file] if args.file else collect(today)
    archive=json.loads(args.archive.read_text(encoding='utf-8')) if args.archive.exists() else {}
    result=merge(archive,batches,today)
    if not args.file: mark_freshness(result,batches,today)
    output=args.output or args.archive
    temp=output.with_suffix('.tmp')
    temp.write_text(json.dumps(result,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    temp.replace(output)

if __name__=='__main__': main()
