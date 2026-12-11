#!/usr/bin/env python3
"""Women's CBB score-based research model. No men's data or fitted men's parameters."""
import argparse, datetime as dt, json, math, time, urllib.request, urllib.parse, csv
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo
API='https://site.api.espn.com/apis/site/v2/sports/basketball/womens-college-basketball/scoreboard'
ET=ZoneInfo('America/New_York'); CT=ZoneInfo('America/Chicago')
VERSION='WCBB 1.0 research'; HCA=3.0; PRIOR=4; RIDGE=5; MIN=3

def fetch(day, cache, fresh=False):
    path=cache/(day.isoformat()+'.json')
    if path.exists() and not fresh: return json.loads(path.read_text())
    groups=(50,100) if day.month in (3,4) else (50,)
    for i in range(4):
        try:
            events={}
            for group in groups:
                url=API+'?'+urllib.parse.urlencode({'dates':day.strftime('%Y%m%d'),'groups':group,'limit':500})
                with urllib.request.urlopen(urllib.request.Request(url,headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'}),timeout=40) as r: data=json.load(r)
                if not isinstance(data.get('events'),list) or len(data['events'])>=500: raise ValueError('Invalid or potentially truncated scoreboard')
                events.update({str(e['id']):e for e in data['events']})
            rows=[]
            for e in events.values():
                c=e['competitions'][0]; teams={x['homeAway']:x for x in c['competitors']}; h,a=teams['home'],teams['away']; status=e['status']['type']; kick=dt.datetime.fromisoformat(e['date'].replace('Z','+00:00')).astimezone(ET)
                if kick.date()!=day: continue
                g=dict(id=str(e['id']),date=str(day),home_id=str(h['team']['id']),away_id=str(a['team']['id']),home=h['team']['displayName'],away=a['team']['displayName'],neutral=c.get('neutralSite') if isinstance(c.get('neutralSite'),bool) else None,venue=(c.get('venue') or {}).get('fullName','Unknown venue'),status=status.get('name',''),tip=kick.astimezone(CT).strftime('%I:%M %p CT'),final=status.get('name')=='STATUS_FINAL')
                if g['final']:
                    g.update(hs=int(h['score']),as_=int(a['score']))
                    if min(g['hs'],g['as_'])<0 or max(g['hs'],g['as_'])==0: raise ValueError('Invalid score')
                rows.append(g)
            cache.mkdir(parents=True,exist_ok=True); path.write_text(json.dumps(rows)); time.sleep(.12); return rows
        except Exception as e:
            if i==3: raise RuntimeError(f'Feed failure {day}: {e}') from e
            time.sleep(2**i)

def span(start,end,cache,refresh_from):
    seen={}
    while start<=end:
        for g in fetch(start,cache,start>=refresh_from): seen[g['id']]=g
        start+=dt.timedelta(days=1)
    return sorted(seen.values(),key=lambda g:(g['date'],g['id']))

def fit(games):
    games=[g for g in games if g['final'] and g['neutral'] is not None]; n=len(games)
    if not n:return {}
    mu=sum(g['hs']+g['as_'] for g in games)/(2*n); rec=defaultdict(list); names={}
    for g in games:
        h,a=g['home_id'],g['away_id']; names[h]=g['home'];names[a]=g['away']; v=0 if g['neutral'] else HCA/2
        rec[h].append((g['hs']-mu-v,g['as_']-mu+v,a));rec[a].append((g['as_']-mu+v,g['hs']-mu-v,h))
    o={t:0. for t in rec};d=o.copy()
    for _ in range(35):
        no={t:sum(s-d[x] for s,b,x in r)/(len(r)+RIDGE) for t,r in rec.items()};nd={t:sum(b-o[x] for s,b,x in r)/(len(r)+RIDGE) for t,r in rec.items()}
        o={t:(o[t]+no[t])/2 for t in rec};d={t:(d[t]+nd[t])/2 for t in rec}
    return {t:dict(name=names[t],n=len(r),off=o[t],defense=d[t],raw_off=sum(s for s,b,x in r)/(len(r)+RIDGE),raw_def=sum(b for s,b,x in r)/(len(r)+RIDGE),mean=mu,sos=sum(o[x]-d[x] for s,b,x in r)/len(r)) for t,r in rec.items()}

def blend(old,new):
    if not old or old['n']<MIN:return new if new and new['n']>=MIN else None
    if not new:return old
    w=new['n']/(new['n']+PRIOR)
    return {k:old[k]*(1-w)+new[k]*w for k in ('off','defense','raw_off','raw_def','mean','sos')}|{'name':new['name'],'n':new['n']}

def scores(h,a,neutral,raw=False):
    if not h or not a or neutral is None:return None
    m=(h['mean']+a['mean'])/2;v=0 if neutral else HCA/2
    hs=max(0,m+h['raw_off' if raw else 'off']+a['raw_def' if raw else 'defense']+v); away=max(0,m+a['raw_off' if raw else 'off']+h['raw_def' if raw else 'defense']-v)
    return dict(home=round(hs,1),away=round(away,1),spread=round(away-hs,1),total=round(hs+away,1))

def projection(g,old,new):
    h,a=g['home_id'],g['away_id']; oh,oa=old.get(h),old.get(a); nh,na=new.get(h),new.get(a); bh,ba=blend(oh,nh),blend(oa,na); neutral=g['neutral']
    eligible=lambda x:x if x and x['n']>=MIN else None
    primary=scores(bh,ba,neutral); raw=scores(bh,ba,neutral,True)
    return dict(primary=primary,historical=scores(eligible(oh),eligible(oa),neutral),current=scores(eligible(nh),eligible(na),neutral),raw=raw,home_current=nh['n'] if nh else 0,away_current=na['n'] if na else 0,home_sos=nh['sos'] if nh else None,away_sos=na['sos'] if na else None,sos_spread_change=round(primary['spread']-raw['spread'],1) if primary and raw else None)

def backtest(old, games):
    history=[]; metrics={k:[] for k in ('primary','historical','current','raw')}; all_count=0
    for day in sorted({g['date'] for g in games}):
        batch=[g for g in games if g['date']==day and g['final']]; r=fit(history)
        for g in batch:
            all_count+=1; p=projection(g,old,r); actual=g['hs']-g['as_']; total=g['hs']+g['as_']
            # identical matched sample for fair comparison
            if all(p[k] is not None for k in metrics):
                for k in metrics:
                    x=p[k]; metrics[k].append((abs(-x['spread']-actual),abs(x['total']-total),int((-x['spread'])*actual>0)))
        history+=batch
    return {'eligible_finals':all_count,'matched_games':len(metrics['primary']),'models':{k:dict(margin_mae=round(sum(x[0] for x in v)/len(v),2),total_mae=round(sum(x[1] for x in v)/len(v),2),winner_accuracy=round(sum(x[2] for x in v)/len(v)*100,1)) if v else None for k,v in metrics.items()}}

def main():
    p=argparse.ArgumentParser();p.add_argument('--cache',default='cache/wcbb');p.add_argument('--out',default='docs/wcbb-data.json');p.add_argument('--day',default=dt.datetime.now(ET).date().isoformat());p.add_argument('--backtest',action='store_true');args=p.parse_args();day=dt.date.fromisoformat(args.day);year=day.year if day.month>=7 else day.year-1;cache=Path(args.cache);cut=day-dt.timedelta(days=1)
    if day>dt.datetime.now(ET).date():raise ValueError('Future snapshot would violate completed-game cutoff')
    prior_games=span(dt.date(year-1,11,1),dt.date(year,4,15),cache,day); current_games=span(dt.date(year,11,1),cut,cache,day-dt.timedelta(days=3)); old=fit(prior_games);new=fit(current_games)
    if len(old)<100 or len(new)<50:raise RuntimeError('Insufficient league coverage; refusing publication')
    slates={}
    for date in (day,day+dt.timedelta(days=1)):
        rows=fetch(date,cache,True); games=[]
        for g in rows:
            if g['status']!='STATUS_SCHEDULED':continue
            games.append(g|projection(g,old,new))
        slates[str(date)]=games
        print(date,'scheduled',len(games),'primary',sum(g['primary'] is not None for g in games),'comparison',sum(g['historical'] is not None and g['current'] is not None for g in games))
        if games and not any(g['primary'] for g in games):raise RuntimeError('No projections for scheduled slate')
    out=Path(args.out)
    if out.exists():
        prev=json.loads(out.read_text())
        # Empty tomorrow may be genuine; protect against transient empty response replacing known future slate.
        for date,rows in slates.items():
            if date>str(day) and not rows and prev.get('slates',{}).get(date):raise RuntimeError('Empty tomorrow slate; previous snapshot retained')
    payload=dict(version=VERSION,updated=dt.datetime.now(dt.timezone.utc).isoformat(),through=str(cut),prior_games=sum(g['final'] for g in prior_games),current_games=sum(g['final'] for g in current_games),prior=old,current=new,slates=slates,parameters=dict(hca=HCA,prior=PRIOR,ridge=RIDGE,min=MIN),validation=backtest(old,current_games) if args.backtest else None)
    out.parent.mkdir(parents=True,exist_ok=True);tmp=out.with_suffix('.tmp');tmp.write_text(json.dumps(payload,allow_nan=False,separators=(',',':')));tmp.replace(out); print('Historical finals',payload['prior_games'],'current finals',payload['current_games']); print('Validation',json.dumps(payload['validation']))
if __name__=='__main__':main()
