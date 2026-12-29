"""Suggest links for review without changing the identities used by dossiers."""
import json
import re
from itertools import combinations

from .store import key, known, portrait_module, KEEPER_PROFILES


def nickname(name):
    # Keep letters and digits: version suffixes distinguish separate characters.
    return re.sub(r'(?:同学|先生|小姐|老师|酱|桑|君|哥|姐)$', '',
                  re.sub(r'^[小阿老]', '', re.sub(r'[·・\\s_－-]', '', name)))


def relation(left, right, corroborated):
    a,b=sorted((left,right),key=len)
    if re.search(r'[a-z0-9]$',b) and re.search(r'[a-z0-9]$',a) and a!=b:
        return ''
    x,y=nickname(a),nickname(b)
    if not x or not y:
        return ''
    if x==y:
        return '称呼或写法相近'
    if len(x)>len(y):
        x,y=y,x
    if y.startswith(x) or y.endswith(x):
        if len(x)>=2 or corroborated:
            return '姓名包含简称'
    if corroborated and len(x)==len(y)>=2 and sum(i!=j for i,j in zip(x,y))==1:
        return '姓名只差一字'
    return ''


def suggest(db):
    people={}
    for pid,raw in db.execute('SELECT id,profile FROM investigators'):
        p=json.loads(raw)
        if not known(p.get('name')) or p.get(KEEPER_PROFILES):
            continue
        people[pid]=dict(id=pid,name=p['name'],rounds=[],excluded=p.get('_alias_exclusions',[]),
                         aliases=sorted({n for n,_ in p.get('_identity',[]) if n!=key(p['name']) and known(n)}))
    for pid,sid,raw,module in db.execute("""SELECT a.investigator_id,a.session_id,a.record,
            json_extract(s.document,'$.module') FROM appearances a JOIN sessions s ON s.id=a.session_id"""):
        if pid not in people:
            continue
        r=json.loads(raw)
        pairs=r.get('_dossier_identities',[])
        people[pid]['rounds'].append(dict(sid=sid,module=portrait_module(module),
            players=sorted({key(p) for _,p in pairs if known(p)}),
            ref=next(iter(r.get('refs',[]) or r.get('status_refs',[]) or
                          r.get('observations',{}).get('name',{}).get('refs',[])),None)))
    matches=[]
    for left,right in combinations(people.values(),2):
        a,b=sorted((left,right),key=lambda p:(len(p['name']),len(p['rounds'])))
        if not a['rounds'] or not b['rounds']:
            continue
        name,other=key(a['name']),key(b['name'])
        if name==other:
            continue
        common=set()
        for x in a['rounds']:
            for y in b['rounds']:
                same=x['sid']==y['sid']
                module=x['module'] and x['module']==y['module']
                shared=set(x['players']).intersection(y['players'])
                if not (same or module or shared):
                    continue
                if x['players'] and y['players'] and not shared:
                    continue
                if shared:
                    common.add('玩家一致')
                if same:
                    common.add('同团出场')
                elif module:
                    common.add('同一模组')
        linked='玩家一致' in common
        reason=relation(name,other,linked)
        if not common or not (reason or linked and '同团出场' in common):
            continue
        if re.search(r'[a-z0-9]$',name) and re.search(r'[a-z0-9]$',other):
            continue
        if reason:
            common.add(reason)
        matches.append(dict(source=a['id'],target=b['id'],reasons=sorted(common),
            separate=b['id'] in a['excluded'] or a['id'] in b['excluded']))
    for p in people.values():
        del p['excluded']
    return dict(people=people,matches=sorted(matches,key=lambda r:-len(r['reasons'])))
