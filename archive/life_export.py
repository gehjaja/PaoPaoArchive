"""Build a new scoped document, including only assets actually selected."""
import hashlib
import html
import io
import re
import zipfile
from collections import Counter
from typing import Literal
from fastapi.responses import Response
from pydantic import BaseModel,Field
from PIL import Image,ImageDraw,ImageFont
from . import screening
from .exports import attachment
from .life_data import read
from .statistics import SUCCESS
from .store import known

class Selection(BaseModel):
    preview_hash:str=''
    view:Literal['keeper','personal','public']='public'
    through:str=''
    hide:bool=True
    parts:list[str]=Field(default_factory=lambda:['传记','时间线','语录','统计'])
    chapters:list[str]|None=None
    mode:Literal['full','short','long','clips']='full'
    sid:str=''
    ref:int=0
    end:int=0

def mask(text, nicknames):
    for name in sorted(nicknames,key=len,reverse=True):
        text=text.replace(name,'某人')
    return re.sub(r'(?i)(?:sk-[\w-]{8,}|(?:api[_ -]?key|authorization|bearer|密钥)\s*[:：= ]\s*\S+|\b\d{7,13}\b|[\w.+-]+@[\w.-]+\.\w+)','[已隐去]',text)

def bundle(store,pid,opt):
    from .life import build
    context=build(store,pid)
    rounds=context['rounds']
    person=context['person']
    keeper=opt.view=='keeper'
    view=pid if opt.view=='personal' else opt.view
    nicknames=set()
    if opt.hide:
        for session in person['sessions']:
            for p in session.get('investigators',[]):
                if known(p.get('player')) and p['player']!=p['name']:
                    nicknames.add(p['player'])
        if known(person.get('player')) and person['player']!=person['name']:
            nicknames.add(person['player'])
    title=(person['name'] if keeper else '调查员')+' · 此生留痕'+(' · 守密人完整版' if keeper else '')
    ids=[r['sid'] for r in rounds]
    if opt.through:
        if opt.through not in ids:
            raise ValueError('截止团次无效。')
        from .memoir import _order as played
        cutoff=played(next(r for r in rounds if r['sid']==opt.through))
        rounds=[r for r in rounds if played(r)<=cutoff]
    if opt.chapters is not None:
        rounds=[r for r in rounds if r['sid'] in opt.chapters]
    if opt.sid:
        rounds=[r for r in rounds if r['sid']==opt.sid]
    selected={r['sid'] for r in rounds}
    complete=keeper and selected==set(ids)
    lines=[]
    assets={}
    rows=[]
    images={}
    parts=set(opt.parts)
    def section(name,values):
        values=[v for v in values if v]
        if name in parts and values:
            lines.extend(['## '+name,*values])
    with store.connect() as db:
        _,data=read(db,pid)
        if opt.hide:
            for sid in ids:
                for _,pairs in screening._round_roster(db,sid,[]):
                    for n,p in pairs:
                        if known(p) and p!=n and p!=person['name']:
                            nicknames.add(p)
        if complete:
            section('概览',[person.get('occupation'),person.get('age') and str(person['age']),data.gender,
                            '' if opt.hide else person.get('player'),person.get('appearance'),person.get('personality'),person.get('bio'),data.belief])
        ordered={k:i for i,k in enumerate(dict.fromkeys(data.order))}
        narrative=[]
        for i,r in enumerate(rounds,1):
            sid=r['sid']
            mod=r['module'] or '@session:'+sid
            # Project from permission-checked frames, never by redacting the keeper narrative.
            movie=screening.project(db,store,mod,view,through=sid,only=sid,focus=pid)
            own=[]
            for frame in movie['rows']:
                if not keeper and screening.SENSITIVE.search(frame['text']) and view=='public':
                    continue
                mine=frame.pop('_focus',False)
                if not keeper and not mine and frame['kind']!='旁白':
                    continue
                if keeper and not opt.sid and opt.mode!='clips' and not mine and frame['ref'] not in r['refs'] and frame['ref'] not in {x['ref'] for x in r['checks']}:
                    continue
                if opt.sid and opt.ref and not opt.ref<=frame['ref']<=(opt.end or opt.ref+5):
                    continue
                if not keeper:
                    frame.update(title=f'第 {i} 团',source='',adaptation='',adapted_by='',intro=frame['text'][:80])
                if opt.hide:
                    for field in ('text','source','intro','speaker','title','adaptation','npc','place','clue'):
                        frame[field]=mask(frame.get(field,'') or '',nicknames)
                    if frame.get('check'):
                        frame['check']={k:mask(v,nicknames) if isinstance(v,str) else v for k,v in frame['check'].items()}
                frame['round']=i
                own.append(frame)
            if own:
                own[0]['split']=True
            rows.extend(own)
            for f in own:
                for field in ('portrait','background','music','ambience'):
                    asset=f.get(field)
                    if asset and asset in movie['assets']:
                        assets[asset]=movie['assets'][asset]
                        if field in ('portrait','background'):
                            images[asset]=assets[asset]
            if keeper:
                heading=f"第 {i} 团 · {r['title']}　{r['date']}"
                ch=data.chapters.get(sid)
                text=ch.text if ch else r['text']
                refs=ch.refs if ch else r['refs']
                narrative.append((ordered.get(sid,len(ordered)+i),[heading,((ch.title+' · '+ch.origin) if ch else '卷宗摘要'),
                    ch.summary if ch else '',text,*[f'原文 #{ref}　'+r['sources'][ref] for ref in refs if ref in r['sources']]]))
                events={e['id']:e for e in r['events'] if e['id'] not in data.events}
                for token,entry in data.events.items():
                    if entry.sid==sid:
                        events[token]=entry.model_dump()
                section('时间线',[heading]+[('★ ' if e.get('turn') else '')+(e.get('date') or r['story'] or '')+' '+e['kind']+' · '+e['text'] for e in events.values() if not e.get('hidden')])
                section('语录',[q['text'] for q in r['quotes']])
                section('成长',[heading]+[f"{v.upper()} #{p['ref']}　{p.get('value') if p.get('value') is not None else '未知'}　变化 {p.get('delta') if p.get('delta') is not None else '未知'}" for v in ('san','hp') for p in r[v]]+
                        ([ch.analysis] if ch and sid not in data.hidden_analysis else []))
            elif own:
                heading=f'第 {i} 团 · 可见原文'
                visible=[f"#{f['ref']}　{f['text']}" for f in own]
                section('传记',[heading,*visible])
                section('时间线',[heading,*[f['text'] for f in own if f['highlight'] or f['clue']]])
                section('语录',[f['text'] for f in own if f['kind']=='对话'])
        for _,chapter in sorted(narrative):
            section('传记',chapter)
        if '相册' in parts and keeper:
            for photo in context['photos']:
                k=photo['id']
                if not complete and photo['sid'] not in selected:
                    continue
                p=data.photos.get(k)
                image=None
                if k.startswith('group:'):
                    if complete:
                        image=store.get_module_feature_image(k[6:],'portrait')
                elif k.startswith('scene:'):
                    image=db.execute('SELECT mime,data FROM screening_assets WHERE digest=?',(k[6:],)).fetchone()
                elif p and p.asset:
                    image=db.execute('SELECT mime,data FROM life_assets WHERE digest=?',(p.asset,)).fetchone()
                else:
                    image=store.get_image(pid,'portrait',version_id=k)
                if image:
                    images[k]=screening.data_uri(*image)
        if keeper and data.ending and (complete or data.ending.sid in selected):
            e=data.ending
            last=next((r for r in rounds if r['sid']==e.sid),None)
            details=[]
            if last:
                details=[last['title'],last['status'],'最后行动　'+(last['lastAction'] or '未知'),
                         '最后发言　'+(last['quotes'][-1]['text'] if last['quotes'] else '未知')]
                if last['checks']:
                    c=last['checks'][-1]
                    details.append(f"最后检定　{c['skill']} {c['roll']}/{c['target']} · {c['result']}")
                for field in ('san','hp'):
                    if last[field] and last[field][-1].get('value') is not None:
                        details.append(f"{field.upper()} {last[field][-1]['value']}")
            section('纪念册',[e.kind,e.date,e.title,e.text,*details,e.notes,e.summary])
    checks=[x for r in rounds for x in r['checks']] if keeper else [f['check'] for f in rows if f['check']]
    if keeper or rows:
        section('统计',[f"可见检定 {len(checks)} 次，成功 {sum(c['result'] in SUCCESS for c in checks)} 次",
                        *[f'{name}　{n} 次' for name,n in Counter(x['skill'] for x in checks).most_common()]])
    if not keeper:
        label=next((f['speaker'] for f in reversed(rows) if f['speaker'] and f['kind']!='旁白'),'调查员')
        title=label+' · 此生留痕'
    if opt.mode=='clips':
        rows=[f for clip in data.clips for f in rows if f['sid']==clip.sid and int(clip.start)<=f['ref']<=int(clip.end)]
    seconds={'short':60,'long':180}.get(opt.mode,0)
    if seconds and rows:
        count=min(len(rows),seconds//5)
        indices=sorted(range(len(rows)),key=lambda n:(n not in (0,len(rows)-1),not rows[n]['highlight'],not rows[n]['check'],n))
        rows=[rows[n] for n in sorted(indices[:count])]
    if rows:
        rows[0]['split']=True
    used={f.get(k) for f in rows for k in ('portrait','background','music','ambience')}
    movie=dict(module=title,mode='life',seconds=seconds,rows=rows,assets={k:v for k,v in assets.items() if k in used})
    if '相册' not in parts:
        images={}
    if opt.hide:
        lines=[mask(str(t),nicknames) for t in lines]
        title=mask(title,nicknames)
        movie['module']=title
    return title,lines,images,screening.render(movie) if '回放' in parts and rows else ''

def document(title,lines,images,play):
    esc=html.escape
    body=''.join('<h2>'+esc(t[3:])+'</h2>' if t.startswith('## ') else '<p>'+esc(t)+'</p>' for t in lines)
    body+=''.join('<img alt="人生相册" src="'+esc(uri)+'">' for uri in images.values())
    if play:
        body+='<iframe title="个人回放" sandbox="allow-scripts" allowfullscreen srcdoc="'+esc(play)+'"></iframe>'
    return ('<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            '<style>body{margin:4% auto;padding:4%;max-width:760px;background:#f5efdf;color:#223b32;font:18px/1.9 SimSun,serif}'
            'p{white-space:pre-wrap;overflow-wrap:anywhere}h2{color:#805620;border-bottom:1px solid #bcaa85}img,iframe{width:100%;border:0}iframe{height:76vh}</style>'
            '<title>'+esc(title)+'</title><h1>'+esc(title)+'</h1>'+body+'</html>')

def raster(title,lines,images,pdf,palette=('#f6f0e2','#1e3730','#755323')):
    import base64
    font=ImageFont.truetype('msyh.ttc',27)
    head=ImageFont.truetype('msyhbd.ttc',39)
    pages=[]
    out=io.BytesIO()
    def flush():
        if pdf and pages:
            im=pages[-1]
            out.seek(0)
            im.save(out,'PDF',append=len(pages)>1,resolution=135)
            im.close()
            pages[-1]=None

    def page():
        if len(pages)>=(50 if pdf else 18):
            raise ValueError('页数过多，请分章导出。')
        flush()
        im=Image.new('RGB',(1100,1556),palette[0])
        pages.append(im)
        return ImageDraw.Draw(im),85
    draw,y=page()
    for t in ['## '+title,*lines]:
        big=t.startswith('## ')
        size=23 if big else 34
        for para in (t[3:] if big else t).splitlines():
            for start in range(0,len(para),size):
                if y>1440:
                    draw,y=page()
                draw.text((75,y),para[start:start+size],font=head if big else font,fill=palette[2] if big else palette[1])
                y+=68 if big else 48
        y+=14
        if len(pages)>50:
            raise ValueError('内容过长，请分章导出。')
    for uri in images.values():
        if len(pages)>=50:
            raise ValueError('图片过多，请分批导出。')
        photo=Image.open(io.BytesIO(base64.b64decode(uri.split(',',1)[1])))
        photo.thumbnail((960,1360))
        draw,y=page()
        pages[-1].paste(photo,((1100-photo.width)//2,90))
    if pdf:
        flush()
    else:
        if len(pages)>18:
            raise ValueError('长图超过 18 页，请分章导出。')
        poster=Image.new('RGB',(1100,len(pages)*1556))
        for i,p in enumerate(pages):
            poster.paste(p,(0,i*1556))
        poster.save(out,'PNG')
    return out.getvalue()

def register_exports(app,store,base):
    @app.post(base+'/export/{fmt}')
    def export(pid:str,fmt:Literal['html','md','zip','movie','png','pdf'],opt:Selection):
        prefix='守密人完整版-' if opt.view=='keeper' else ''
        with store.lock:
            title,lines,images,play=bundle(store,pid,opt)
        if fmt=='movie' and not play:
            raise ValueError('此范围没有可播放的原文。')
        if not (lines or images or play):
            raise ValueError('该视角下没有可分享的内容，请调整范围或先校对玩家卷宗。')
        content=document(title,lines,images,play)
        digest=hashlib.sha256(content.encode()).hexdigest()
        if opt.preview_hash and opt.preview_hash!=digest:
            raise ValueError('分享内容已变化，请重新预览。')
        if (fmt=='md' and not lines) or (fmt in ('pdf','png') and not (lines or images)):
            raise ValueError('该格式没有可导出的内容，互动回放请选 HTML 或 ZIP。')
        md='# '+html.escape(title)+'\n\n'+'\n\n'.join(html.escape(t) for t in lines)
        if fmt=='zip':
            import base64
            from tempfile import SpooledTemporaryFile
            from fastapi.responses import StreamingResponse
            output=SpooledTemporaryFile(max_size=4*1024*1024)
            with zipfile.ZipFile(output,'w',zipfile.ZIP_DEFLATED) as z:
                z.writestr('档案.html',content)
                z.writestr('传记.md',md)
                if play:
                    z.writestr('个人回放.html',play)
                for n,uri in enumerate(images.values()):
                    mime,encoded=uri.split(',',1)
                    ext=mime.split('/')[1].split(';')[0]
                    if ext in ('png','jpeg','webp','gif'):
                        z.writestr(f'相册/{n+1}.{ext}',base64.b64decode(encoded))
            output.seek(0)
            def chunks():
                with output:
                    while chunk:=output.read(1024*1024):
                        yield chunk
            return StreamingResponse(chunks(),media_type='application/zip',
                       headers={'X-Preview-Hash':digest,'Content-Disposition':attachment(prefix+'人生档案.zip')})
        elif fmt in ('png','pdf'):
            body=raster(title,lines,images,fmt=='pdf')
        else:
            body={'html':content,'md':md,'movie':play}[fmt]
        return Response(body,media_type={'html':'text/html','movie':'text/html','md':'text/markdown','png':'image/png','pdf':'application/pdf','zip':'application/zip'}[fmt],
                        headers={'X-Preview-Hash':digest,'Content-Disposition':attachment(prefix+'人生档案.'+('html' if fmt=='movie' else fmt))})

