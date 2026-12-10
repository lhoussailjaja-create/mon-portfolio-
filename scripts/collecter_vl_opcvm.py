"""Collect dated NAVs without silently replacing conflicting or newer values."""
import json
import math
import re
import unicodedata
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ARCHIVE = Path('vl-opcvm.json')
BANK = 'https://attijarinet.attijariwafa.com/particulier/public/valeurliquidative'
FUNDS = {
    'ATTIJARI ACTIONS': ('attijari-actions-75', 3),
    'ATTIJARI AL MOUCHARAKA': ('attijari-al-moucharaka-76', 10),
    'ATTIJARI DIVIDEND FUND': ('attijari-dividend-fund-79', 10),
    'WG LOW VOLATILITY FACTOR FUND': ('wg-low-volatility-factor-fund-613', 10),
}

def fetch(url):
    with urlopen(Request(url, headers={'User-Agent':'MonPortfolio/1.1', 'Cache-Control':'no-cache'}), timeout=20) as response:
        return response.read(4_000_000).decode(response.headers.get_content_charset() or 'utf-8')

def valid(value):
    return type(value) in (int,float) and math.isfinite(value) and value > 0

def read_nav(html, name, today):
    text = unicodedata.normalize('NFC', html.replace(r'\"','"'))
    label = re.escape('Évolution de la valeur liquidative — ' + name)
    matches = re.findall(rf'"points":(\[\{{[^\[\]]*\}}\]),"defaultRange":"[^"]+","label":"{label}"', text)
    if len(set(matches)) != 1:
        raise ValueError('Graphique VL introuvable ou ambigu')
    points = {}
    for point in json.loads(matches[0]):
        day = date.fromisoformat(point['date']); value = point['value']
        if day <= today and valid(value):
            key = day.isoformat()
            if key in points and points[key] != value:
                raise ValueError('VL contradictoires dans le graphique')
            points[key] = value
    if not points:
        raise ValueError('Aucune VL valide')
    return dict(sorted(points.items())[-2:])

class Rows(HTMLParser):
    def __init__(self):
        super().__init__(); self.rows=[]; self.row=None; self.cell=None
    def handle_starttag(self, tag, attrs):
        if tag=='tr': self.row=[]
        elif tag in ('td','th') and self.row is not None: self.cell=[]
    def handle_data(self, data):
        if self.cell is not None: self.cell.append(data)
    def handle_endtag(self, tag):
        if tag in ('td','th') and self.cell is not None and self.row is not None:
            self.row.append(' '.join(''.join(self.cell).split())); self.cell=None
        elif tag=='tr' and self.row is not None:
            self.rows.append(self.row); self.row=None; self.cell=None

def bank_points(html, today):
    parser=Rows(); parser.feed(html); out={}; conflicts=set()
    for row in parser.rows:
        for i, cell in enumerate(row):
            name=re.sub(r'^(FCP|SICAV)\s+', '', cell.upper()).strip()
            if name not in FUNDS or i+3>=len(row): continue
            try:
                day=datetime.strptime(row[i+2], '%d.%m.%Y').date()
                raw=row[i+3].replace(' ','').replace(',', '.')
                if not re.fullmatch(r'\d+(?:\.\d+)?',raw): continue
                value=float(raw)
                if day>today or not valid(value): continue
            except ValueError: continue
            key=day.isoformat(); points=out.setdefault(name,{})
            if key in points and points[key]!=value: conflicts.add(name)
            points[key]=value
    return {k:v for k,v in out.items() if k not in conflicts}

def merge(old, observations):
    history=dict(old.get('values',{})); sources=dict(old.get('sources_by_date',{})); conflicts=[]
    for day, value in history.items():
        if old.get('source'): sources.setdefault(day,old['source'])
    candidates={}
    for source, points in observations:
        for day,value in points.items(): candidates.setdefault(day,[]).append((source,value))
    for day, values in sorted(candidates.items()):
        amounts=[v for _,v in values]+([history[day]] if day in history else [])
        if max(amounts)-min(amounts)>0.000001:
            conflicts.append(day); continue
        if day not in history:
            history[day]=values[0][1]; sources[day]=values[0][0]
    history=dict(sorted(history.items())[-90:]); latest=max(history,default=None)
    result=dict(old); result['values']=history
    result['sources_by_date']={k:sources[k] for k in history if k in sources}
    if latest and latest in sources: result['source']=sources[latest]
    return result, conflicts

def main():
    today=datetime.now(ZoneInfo('Africa/Casablanca')).date()
    archive=json.loads(ARCHIVE.read_text()) if ARCHIVE.exists() else {}
    try: bank=bank_points(fetch(BANK),today)
    except (OSError,ValueError) as exc:
        bank={}; print(f'::warning::Attijarinet indisponible: {exc}')
    counts={'nouvelle':0,'inchangee':0,'a_verifier':0}; successes=0
    for name,(slug,threshold) in FUNDS.items():
        url=f'https://opcvm.ma/fonds/{slug}/'; observations=[]
        if name in bank: observations.append((BANK,bank[name]))
        try: observations.append((url,read_nav(fetch(url),name,today)))
        except (OSError,ValueError,KeyError,TypeError) as exc: print(f'::warning::{name}: {exc}')
        old=archive.get(name,{}); previous=max(old.get('values',{}),default='')
        if observations: successes+=1
        result,conflicts=merge(old,observations); latest=max(result['values'],default='')
        seen=max((d for _,p in observations for d in p),default='')
        age=(today-date.fromisoformat(latest)).days if latest else None
        suspect=not latest or not observations or seen<latest or bool(conflicts) or age>threshold
        if suspect:
            status='A_VERIFIER'; counts['a_verifier']+=1
            print(f'::warning::{name}: {status}; archive={latest or "absente"}; source={seen or "absente"}; age={age}; conflits={conflicts}; seuil indicatif={threshold} jours')
        else:
            status='NOUVELLE' if latest>previous else 'INCHANGEE'; counts[status.lower()]+=1
            print(f'{name}: {status}; VL={latest}; age={age} jours; source={result.get("source")}')
        if result['values']: archive[name]=result
    print('BILAN '+json.dumps(counts,ensure_ascii=False))
    if not successes: raise SystemExit('Aucune source exploitable; archive conservee.')
    temp=ARCHIVE.with_suffix('.tmp'); temp.write_text(json.dumps(archive,ensure_ascii=False,indent=2,sort_keys=True)+'\n'); temp.replace(ARCHIVE)
    # A warning is not a confirmation of latest publication. Keep partial valid data publishable.

if __name__=='__main__': main()
