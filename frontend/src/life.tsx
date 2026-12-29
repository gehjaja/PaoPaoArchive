import {useEffect, useState} from 'react'
import {BookOpen, Camera, Clock, Download, Feather, Film, HeartPulse, Library, Quote, ScrollText, ChartColumn} from 'lucide-react'
import {request,send,investigatorLink,portraitVersionLink,sessionLink} from './model'
import type {Investigator} from './model'
import {Empty,JumpLinks,Dialog,Feedback,Loading,Notice,useAction,useResource} from './ui'
import {ImageButton} from './imageButton'
import './life.css'

type Note={sid?:string;title?:string;text?:string;notes?:string;kind?:string;date?:string;refs?:number[];locked?:boolean;hidden?:boolean;favorite?:boolean;turn?:boolean;origin?:string;analysis?:string;summary?:string;usage?:Record<string,number>;start?:string;end?:string;asset?:string;before?:number;after?:number}
type Item=Note & {sid:string;id:string;time?:string}
type Point={ref:number;value:number|null;delta:number|null}
type Roll={ref:number;skill:string;result:string;roll:number;target:number}
type Round={sid:string;title:string;module:string;date:string;story:string;era:string;status:string;appearance:string;portrait:string;events:Item[];quotes:Item[];checks:Roll[];skills:Note[];san:Point[];hp:Point[];lastAction:string;minutes:number|null;refs:number[];text:string;speech:number;limit:number;observations:Record<string,{value:string;refs:number[]}>}
type Shelf=Record<string,Note>
type Edits={gender:string;belief:string;style:string;prompt:string;auto:boolean;cover:string;motto:string;ending?:Note;chapters:Shelf;history:Record<string,Note[]>;order:string[];events:Shelf;photos:Shelf;quotes:Shelf;clips:Note[];skills:Shelf;hidden_analysis:string[];periods:Record<string,string>;conditions:string[];issues:string[]}
type Archive={revision:number;data:Partial<Edits>;rounds:Round[];photos:(Item & {url:string;created?:string})[];person:Investigator;highlights:Note[]}
type Field=[string,string,string[]?]
type Form={name:string;initial:Note;fields:Field[];done:(v:Note)=>void}
const tabs=['人生概览','个人传记','人生时间线','心理与成长','人生相册','生涯统计','经典语录','个人名场面','生涯纪念册','导出与分享']
const icons=[Library,BookOpen,Clock,HeartPulse,Camera,ChartColumn,Quote,Film,Feather,Download]
const kinds=['初次登场','模组经历','重要发现','重大抉择','神话接触','身体变化','精神变化','能力成长','外貌变化','人生转折','最终归宿','团末记录']
const endings=['存活','死亡','失踪','退役','永久疯狂']
const styles=['纪实传记','第一人称回忆录','第三人称小说','秘密调查档案','克苏鲁文学风格','自定义风格']
const toggle=(a:string[],k:string)=>a.includes(k)?a.filter(v=>v!==k):[...a,k]
const move=<T,>(a:T[],i:number,n:number)=>{const b=a.slice();b.splice(i+n,0,...b.splice(i,1));return b}
const consent='将发送调查员姓名、所选团次的角色发言、关联原文片段及写作偏好至已配置的文本渠道，可能消耗额度。请先核对原文及授权。'
const fmt=(n?:number|null)=>n==null?'未知':n
function plot(points:Point[],name:string){
 const vals=points.flatMap(p=>p.value==null?[]:[p.value]),lo=Math.min(...vals),hi=Math.max(...vals)
 const ds=points.map(p=>p.delta??0)
 return <div className="life-box"><h3>{name} · {fmt(points.at(-1)?.value)}</h3>
 {vals.length?<svg viewBox="0 0 440 130" role="img" aria-label={name+' 历史折线图'}>
 {[25,65,105].map(y=><path key={y} d={'M14 '+y+'H428'} stroke="#48584b"/>)}
 {points.map((p,i)=>{
 const x=14+i*410/Math.max(1,points.length-1),y=(v:number)=>105-80*(v-lo)/Math.max(1,hi-lo),last=points[i-1]?.value
 return p.value==null?null:<g key={i}>{last!=null&&<line x1={14+(i-1)*410/Math.max(1,points.length-1)} y1={y(last)} x2={x} y2={y(p.value)} stroke="#cea765" strokeWidth="2"/>}<circle cx={x} cy={y(p.value)} r="4" fill="#ebd29c"><title>{p.value}</title></circle></g>})}</svg>:<p>缺少绝对数值，保留空缺。</p>}
 <p>初始 {fmt(points[0]?.value)}　最高 {vals.length?hi:'—'}　最低 {vals.length?lo:'—'}</p>
 <p>损失 {ds.reduce((a,v)=>a-Math.min(0,v),0)}　恢复 {ds.reduce((a,v)=>a+Math.max(0,v),0)}　最大损失 {-Math.min(0,...ds)}</p></div>
}
export function LifePage({id}:{id:string}){
 const base='/investigators/'+id+'/life'
 const {value,error,refresh}=useResource<Archive>(base)
 return value?<Life id={id} base={base} lib={value} refresh={refresh}/>:error?<Notice>{error} <button type="button" className="inline-link" onClick={()=>void refresh().catch(()=>{})}>重试</button></Notice>:<Loading label="正在读取人生档案…"/>
}
function Life({id,base,lib,refresh}:{id:string;base:string;lib:Archive;refresh:()=>Promise<unknown>}){
 const {person:p,rounds:all}=lib
 const d:Edits={gender:'',belief:'',style:styles[0],prompt:'',auto:false,cover:'',motto:'',chapters:{},history:{},order:[],events:{},photos:{},quotes:{},clips:[],skills:{},hidden_analysis:[],periods:{},conditions:[],issues:[],...lib.data}
 const [tab,T]=useState(Number(sessionStorage.getItem('life-tab-'+id)||0)),[mod,M]=useState(''),[kind,K]=useState(''),[photoKind,P]=useState(''),[fav,F]=useState(false)
 const [form,edit]=useState<Form>(),[full,B]=useState(false),[index,I]=useState(-1),[compare,C]=useState<string[]>([])
 const [left,L]=useState(all[0]?.sid),[right,R]=useState(all.at(-1)?.sid),[progress,G]=useState('')
 const [view,V]=useState('public'),[through,U]=useState(''),[hide,H]=useState(true),[parts,A]=useState(['传记','时间线','语录','统计']),[chosen,D]=useState(all.map(r=>r.sid))
 const [preview,W]=useState(''),[movie,Y]=useState('')
 useEffect(()=>sessionStorage.setItem('life-tab-'+id,String(tab)),[tab,id])
 const a=useAction()
 const get=(sid?:string)=>all.find(r=>r.sid===sid)
 const modules=[...new Set(all.map(r=>r.module).filter(Boolean))]
 const rs=all.filter(r=>!mod||r.module===mod)
 const rolls=rs.flatMap(r=>r.checks.map(c=>({...c,sid:r.sid})))
 const points=(field:'san'|'hp')=>rs.flatMap(r=>r[field].map(x=>({...x,sid:r.sid})))
 const book=[...new Set([...d.order,...all.map(r=>r.sid)])].flatMap(k=>get(k)?[get(k)!]:[])
 const events=Object.values({...Object.fromEntries(all.flatMap(r=>r.events.map(e=>[e.id,e]))),...Object.fromEntries(Object.entries(d.events).map(([id,e])=>[id,{...e,id}]))}) as Item[]
 const items=events.filter(e=>!e.hidden&&rs.some(r=>r.sid===e.sid)).sort((a,b)=>Number(!!b.favorite)-Number(!!a.favorite)||all.indexOf(get(a.sid)!)-all.indexOf(get(b.sid)!)||(a.refs?.[0]||0)-(b.refs?.[0]||0))
 const quotes=rs.flatMap(r=>r.quotes)
 const motto=all.flatMap(r=>r.quotes).find(q=>q.id===d.motto)
 const photos=lib.photos.map(photo=>({...photo,...d.photos[photo.id]})).sort((a,b)=>all.findIndex(r=>r.sid===a.sid)-all.findIndex(r=>r.sid===b.sid))
 const gallery=photos.filter(t=>(!photoKind||t.kind===photoKind)&&(!fav||t.favorite))
 useEffect(()=>{
  if(!full&&!movie&&index<0)return
  const onKey=(e:KeyboardEvent)=>{
   if(e.key==='Escape'){
    if(index>=0)I(-1)
    else if(movie)Y('')
    else if(full)B(false)
   }else if(index>=0&&gallery.length>1){
    if(e.key==='ArrowLeft')I(n=>(n+gallery.length-1)%gallery.length)
    else if(e.key==='ArrowRight')I(n=>(n+1)%gallery.length)
   }
  }
  addEventListener('keydown',onKey)
  return ()=>removeEventListener('keydown',onKey)
 },[full,movie,index,gallery.length])
 const cover=photos.find(t=>t.id===d.cover)?.url || (p.portrait_version_id?portraitVersionLink(id,p.portrait_version_id):'')
 const last=all.at(-1),first=all[0],end=d.ending
 const quote=motto||all.flatMap(r=>r.quotes).filter(q=>q.text?.includes('说')).at(-1)
 const total=rs.filter(r=>r.minutes!=null)
 const duration=total.length?'约 '+total.reduce((n,r)=>n+(r.minutes||0),0)+' 分钟':'未知'
 const state=end?.kind||d.conditions.join(' · ')||(/存活|幸存|生还|活下来/.test(last?.status||'')?'存活':'未知')
 const change=(patch:Partial<Edits>,consent=false)=>a.run(async()=>{
  await send(base,'PUT',{revision:lib.revision,data:{...d,...patch},consent})
  await refresh()
 },'已保存到本机。')
 const set=(field:'quotes'|'chapters'|'events'|'photos'|'skills',k:string,e:Note)=>change({[field]:{...d[field],[k]:e}})
 function generate(rounds:Round[]){
  const target=rounds.filter(r=>!d.chapters[r.sid]?.locked)
  if(!target.length||!confirm(consent+'\n共 '+target.length+' 章，锁定章节将跳过。'))return
  void a.run(async()=>{
   try{for(const [i,r] of target.entries()){
    G('正在撰写 '+(i+1)+' / '+target.length+' · '+r.title)
    await send(base+'/generate/'+r.sid,'POST',{consent:true})
   }}finally{G('');await refresh()}
  },'传记已更新。')
 }
 const [digest,setDigest]=useState('')
 async function file(format:string,options:object){
  const response=await fetch('/api'+base+'/export/'+format,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(options)})
  if(!response.ok)throw Error((await response.json()).detail||'导出失败')
  if(format==='html')setDigest(response.headers.get('X-Preview-Hash')||'')
  return response.blob()
 }
 const play=(options:object)=>a.run(async()=>Y(await (await file('movie',{view:'keeper',hide:false,parts:['回放'],...options})).text()))
 const opts={view,through,hide,parts,chapters:chosen}
 useEffect(()=>W(''),[view,through,hide,parts,chosen,lib.revision])
 const download=(fmt:string)=>a.run(async()=>{
  const blob=await file(fmt,{...opts,preview_hash:digest}),link=document.createElement('a')
  link.href=URL.createObjectURL(blob);link.download=(view==='keeper'?'守密人完整版-':'')+'人生档案.'+(fmt==='movie'?'html':fmt)
  link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000)
 })
 const filter=<select aria-label="按模组筛选" value={mod} onChange={e=>M(e.target.value)}><option value="">全部模组</option>{modules.map(n=><option key={n}>{n}</option>)}</select>
 const roundOptions=all.map((r,i)=><option key={r.sid} value={r.sid}>{i+1} · {r.title}</option>)
 const reference=(r:Round,refs?:number[]) =><JumpLinks id={r.sid} refs={refs}/>
 const shot=(r:Round)=>r.portrait?<img loading="lazy" className="life-small" alt={r.title} src={portraitVersionLink(id,r.portrait)}/>:null
 const title=(r:Round)=>r.story||r.era||'故事时间未知'
 const chapter=(r:Round):Note=>d.chapters[r.sid]||{sid:r.sid,title:r.title,text:r.text,refs:r.refs,origin:'卷宗摘要'}
 const extra=(r:Round)=>d.chapters[r.sid]?.analysis
 const scene=(item:Note)=>edit({name:'收藏名场面',initial:{sid:item.sid||first?.sid,title:item.title||'个人片段',start:item.start||String(item.refs?.[0]||1),end:item.end||String(item.refs?.[0]||1)},fields:[['sid','团次'],['title','片段标题'],['start','起始原文编号'],['end','结束原文编号'],['notes','标签与备注']],done:v=>change({clips:[...d.clips,v]})})
 const event=(e?:Item)=>edit({name:e?'修订事件':'补充事件',initial:e||{sid:rs[0]?.sid,kind:'人生转折'},fields:[['sid','团次'],['kind','类型',kinds],['text','事件内容'],['date','故事时间'],['refs','原文编号，以逗号分隔']],done:v=>set('events',e?.id||crypto.randomUUID(),{...v,origin:'人工确认'})})
 const skill=(v?:Note,k?:string)=>edit({name:'校对技能成长',initial:v||{sid:rs[0]?.sid},fields:[['sid','团次'],['title','技能名称'],['before','原值'],['after','现值'],['refs','原文编号']],done:x=>set('skills',k||crypto.randomUUID(),x)})
 const allSkills={...Object.fromEntries(all.flatMap(r=>r.skills.map((v,i)=>[r.sid+':'+i,v]))),...d.skills}
 const skills=Object.entries(allSkills).filter(([,v])=>!v.hidden&&rs.some(r=>r.sid===v.sid)).sort(([,a],[,b])=>all.indexOf(get(a.sid)!)-all.indexOf(get(b.sid)!))
 const stages=rs.map(r=>({sid:r.sid,title:r.title,n:r.checks.length}))
 const distribution=(values:string[])=>Object.entries(values.reduce<Record<string,number>>((map,v)=>{map[v]=(map[v]||0)+1;return map},Object.create(null))).sort((a,b)=>b[1]-a[1])
 const wins=rolls.filter(x=>x.result.includes('成功')).length
 function streak(success:boolean){let count=0,max=0;for(const r of rolls){count=r.result.includes('成功')===success?count+1:0;max=Math.max(max,count)}return max}
 const metrics=(pairs:[string,string|number][]) => <div className="life-metrics">{pairs.map(([label,v])=><div key={label}><small>{label}</small><strong>{v}</strong></div>)}</div>
 const finalRound=get(end?.sid)||last
 const terminal=(v:Note={})=>edit({name:'守密人确认结局',initial:{sid:last?.sid,kind:'退役',...v},fields:[['sid','离场团次'],['kind','状态',endings],['date','离场时间'],['title','地点'],['text','离场原因与生平总结'],['summary','墓志铭'],['notes','纪念寄语']],done:x=>{if(confirm('确认此结局并暂停自动续写？可随时重新开启。'))void change({ending:x,auto:false})}})
 const [validation,invalid]=useState('')
 function editor(f:Form){
  const draftKey='life:'+id+':'+lib.revision+':'+f.name+':'+JSON.stringify(f.initial)
  const draft=JSON.parse(sessionStorage.getItem(draftKey)||'{}')
  const hasDraft=Object.keys(draft).length>0
  const closeEditor=()=>{
   if(sessionStorage.getItem(draftKey)&&!confirm('编辑尚未保存，关闭后将在本次会话中保留草稿。继续吗？'))return
   edit(undefined);invalid('')
  }
  return <Dialog title={f.name} close={closeEditor}><form className="life-form" onInput={e=>sessionStorage.setItem(draftKey,JSON.stringify(Object.fromEntries(new FormData(e.currentTarget))))} onSubmit={e=>{
   e.preventDefault()
   const values=Object.fromEntries(new FormData(e.currentTarget))
   const v={...f.initial,...values} as Note
   if('refs' in values)v.refs=[...new Set(String(values.refs).split(/[,，\s]+/).filter(Boolean).map(Number))]
   if('before' in values){v.before=Number(v.before);v.after=Number(v.after)}
   const max=get(v.sid)?.limit||0
   if(v.refs?.some(r=>!Number.isInteger(r)||r<1||r>max)||('start' in values&&(!Number.isInteger(+v.start!)||!Number.isInteger(+v.end!)||+v.start!<1||+v.start!>+v.end!||+v.end!>max))){invalid('请填写有效的原文编号，范围 1 至 '+max);return}
   invalid('');edit(undefined);f.done(v);sessionStorage.removeItem(draftKey)
  }}>{hasDraft&&<Notice tone="info">已恢复上次编辑草稿。 <button type="button" className="inline-link" onClick={()=>{sessionStorage.removeItem(draftKey);edit(undefined);invalid('')}}>放弃草稿</button></Notice>}
  {f.fields.map(([k,label,options])=>{
   const value=String(draft[k]??f.initial[k as keyof Note]??'')
   return <label key={k}>{label}{k==='sid'||options?<select name={k} defaultValue={value} required>{k==='sid'?roundOptions:options?.map(x=><option key={x}>{x}</option>)}</select>:['text','notes','analysis','summary'].includes(k)?<textarea rows={k==='text'?7:3} name={k} defaultValue={value}/>:<input name={k} defaultValue={value} type={['before','after','start','end'].includes(k)?'number':'text'} required={['start','end','before','after'].includes(k)}/>}</label>
  })}{validation&&<Notice onDismiss={()=>invalid('')}>{validation}</Notice>}
  <div className="actions dialog-actions">
   <button type="button" className="button quiet" onClick={closeEditor}>取消</button>
   <button className="button primary">保存</button>
  </div></form></Dialog>
 }
 return <div className={'life '+(full?'life-read ':'')+(state==='死亡'?'life-bw':'')}>
 <div className="life-crumb"><a href={investigatorLink(id)}>← 调查员档案</a>　/　人生档案</div>
 {!full&&<header className="life-hero">
 <div className="life-print">{cover?<img src={cover} alt={p.name+'的档案照片'}/>:<span>{p.name.slice(0,1)}</span>}<small>调查员　№ {id.slice(0,6).toUpperCase()}</small></div>
 <div><div className="life-kicker">此 生 留 痕　 /　 人 生 档 案</div>
 <h1>{p.name} <small className="life-stamp">{state}</small></h1><p>{[p.occupation,p.age&&p.age+' 岁',state].filter(Boolean).join('　·　')}</p>
 <blockquote>{quote?.text||(last&&chapter(last).summary)||'还没有代表台词。'}</blockquote>
 <div className="life-actions"><button className="accent" onClick={()=>T(1)}>阅读传记</button><button disabled={!all.length} onClick={()=>play({mode:'short'})}>播放生涯回顾</button><button onClick={()=>T(9)}>导出档案</button></div></div>
 <aside><small>首次登场</small><strong>{first?title(first):'未知'}</strong><small>已知模组</small><strong>{modules.length} 个</strong><small>累计跑团</small><strong>{all.length} 次</strong></aside>
 </header>}
 {!full&&<nav className="life-tabs">{tabs.map((t,i)=>{const Icon=icons[i];return <button key={t} aria-current={tab===i?'page':undefined} onClick={()=>{T(i);M('');F(false)}}><Icon size={16}/>{t}</button>})}</nav>}
 {form&&editor(form)}
 {movie&&<div className="life-screen"><button onClick={()=>Y('')}>关闭回放 ×</button><iframe title="生涯回放" sandbox="allow-scripts" allowFullScreen srcDoc={movie}/></div>}
 <Feedback action={a}/>{progress&&<Notice tone="info">{progress}</Notice>}
 <fieldset key={tab} className="life-body" disabled={a.busy}>
 {tab===0&&<>
 {metrics([['首次跑团',first?.date||'未知'],['最近跑团',last?.date||'未知'],['最初模组',first?.module||'未知'],['累计时长',duration],['检定',rolls.length],['最近记录 SAN / HP',fmt(points('san').at(-1)?.value)+' / '+fmt(points('hp').at(-1)?.value)]])}
 <div className="life-grid"><article className="life-paper"><small>01　/　人物卷宗</small><h2>人物生平</h2>
 <p>{last&&chapter(last).summary||p.bio||'尚无背景记录。'}</p>
 <dl className="life-kv">{([['玩家',p.player],['性别',d.gender],['外貌',p.appearance],['性格',p.personality],['信念',d.belief],['团末原记录',last?.status]] as const).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v||'未知'}</dd></div>)}</dl>
 <button onClick={()=>edit({name:'补充个人设定',initial:{title:d.gender,notes:d.belief},fields:[['title','性别'],['notes','信念与价值观']],done:v=>change({gender:v.title,belief:v.notes})})}>补充设定</button>
 <h3>当前状态</h3><div className="life-conditions">{['存活','受伤','疯狂'].map(k=><label key={k}><input type="checkbox" disabled={!!end} checked={d.conditions.includes(k)} onChange={()=>change({conditions:toggle(d.conditions,k)})}/>{k}</label>)}</div>
 </article><article className="life-box"><h2>人生轨迹</h2>{all.length?all.map(r=><section className="life-stop" key={r.sid}>{shot(r)}<small>{title(r)} · {r.date}</small><h3>{r.title}</h3><p>{r.text||'经历待补充'}</p>{reference(r,r.refs)}</section>):<Empty compact icon="file" title="暂无出场团次" description="导入并归档包含该调查员的跑团日志后，将在此生成轨迹。"/>}
 {all.length>0&&<button onClick={()=>T(2)}>查看完整时间线 →</button>}</article></div>
 <div className="life-box life-issues-list"><h3>待核对</h3>{d.issues.map((t,i)=><p key={i}>{t}</p>)}{p.conflicts?.map((c,i)=><p key={i}>{c.field} · {String(c.current)} → {String(c.suggested)} <JumpLinks id={c.session_id} refs={c.refs}/></p>)}
 {all.filter(r=>/死亡|退役|失踪|永久疯狂|化作.*食物/.test(r.status)).map(r=><p key={r.sid}>团末记录含结局线索，尚需守密人核对 · {r.status} <button onClick={()=>T(8)}>查看纪念册</button></p>)}
 <p>未写传记 {all.filter(r=>!d.chapters[r.sid]).length} 章 · {(p as Investigator & {appearance_suggestions?:unknown[]}).appearance_suggestions?.length||0} 条外貌建议。<a href={investigatorLink(id)}>返回原档案处理设定</a></p></div>
 </>}
 {tab===1&&<>
 <div className="life-actions"><button onClick={()=>B(!full)}>{full?'退出沉浸阅读':'沉浸阅读'}</button>
 {!full&&<><button onClick={()=>edit({name:'传记写作设置',initial:{kind:d.style,notes:d.prompt},fields:[['kind','写作风格',styles],['notes','独立提示词']],done:v=>change({style:v.kind,prompt:v.notes})})}>{d.style} · 设置</button>
 <button className="accent" onClick={()=>generate(book.filter(r=>!d.chapters[r.sid]))}>补写缺章</button>
 <button onClick={()=>generate(book)}>生成完整传记</button>
 <label><input type="checkbox" disabled={!!end} checked={!!d.auto} onChange={e=>{const on=e.target.checked;if(!on||confirm(consent+'\n开启后，每次确认分析新日志，将另外为本角色自动续写缺失的新章。'))void change({auto:on},on)}}/>新增团次自动续写</label></>}</div>
 <article className="life-paper book"><small>序章　/　最初设定</small><h2>{p.name}</h2><p>{p.bio||'人物背景未知。'}</p>
 {book.map((r,i)=>{const v=chapter(r)
 return <section key={r.sid}><small>第 {i+1} 章　·　{v.origin}　{r===last?'当前篇章':''}　{v.locked?'已锁定':''}</small>
 <h2>{v.title}</h2><p>{v.text||'暂无可核实的经历。'}</p>
 {reference(r,v.refs)}{v.analysis&&!d.hidden_analysis.includes(r.sid)&&<aside>AI 变化分析 · {v.analysis}</aside>}
 {!!Object.keys(v.usage||{}).length&&<small>服务商用量 {JSON.stringify(v.usage)}</small>}
 {!full&&<div className="life-actions"><button disabled={v.locked} onClick={()=>edit({name:'编辑章节',initial:v,fields:[['title','章名'],['text','正文'],['summary','一句话概括'],['analysis','变化分析'],['refs','原文编号']],done:x=>set('chapters',r.sid,{...x,origin:'人工确认',locked:true})})}>编辑并锁定</button>
 <button onClick={()=>set('chapters',r.sid,{...v,locked:!v.locked})}>{v.locked?'解锁':'锁定'}</button>
 <button disabled={v.locked} onClick={()=>generate([r])}>重写此章</button>
 {[-1,1].map(n=><button key={n} disabled={!book[i+n]} onClick={()=>change({order:move(book.map(r=>r.sid),i,n)})}>{n<0?'上移':'下移'}</button>)}
 </div>}
 {!full&&d.history[r.sid]?.map((old,j)=><details key={j}><summary>历史版本 {j+1} · {old.title}</summary><p>{old.text}</p><button disabled={v.locked} onClick={()=>set('chapters',r.sid,{...old,origin:'人工确认'})}>恢复该版</button></details>)}
 </section>})}
 {items.some(e=>e.turn)&&<section><h2>人生转折</h2>{items.filter(e=>e.turn).map(e=><p key={e.id}>{e.text}</p>)}</section>}
 {end&&<section><small>终章</small><h2>{end.kind}</h2><p>{end.text}</p></section>}</article></>}
 {tab===2&&(()=>{const visibleEvents=items.filter(e=>!kind||e.kind===kind||kind==='人生转折'&&e.turn);return <>
 <div className="life-actions">{filter}<select aria-label="事件类型" value={kind} onChange={e=>K(e.target.value)}><option value="">全部类型</option>{kinds.map(k=><option key={k}>{k}</option>)}</select>
 {(mod||kind)&&<button onClick={()=>{M('');K('')}}>清除筛选</button>}
 <button disabled={!rs.length} onClick={()=>event()}>＋ 补充事件</button></div>
 {visibleEvents.length?visibleEvents.map(e=>{const r=get(e.sid)!
 return <article className="life-stop life-box" key={e.id}>{shot(r)}
 <small>{e.date||title(r)}　/　跑团 {r.date}　·　{r.title}</small>
 <h3>{e.favorite?'★ ':''}{e.kind}　{e.turn?'人生转折':''}</h3><p>{e.text}</p><small>{e.origin}</small>{reference(r,e.refs)}
 <div className="life-actions">
 {!!e.refs?.length&&<button onClick={()=>play({sid:e.sid,ref:e.refs![0]})}>回放片段</button>}
 <button onClick={()=>event(e)}>修改</button><button onClick={()=>set('events',e.id,{...e,favorite:!e.favorite})}>{e.favorite?'取消置顶':'置顶'}</button>
 <button onClick={()=>set('events',e.id,{...e,turn:!e.turn})}>{e.turn?'取消转折':'标为转折'}</button>
 <button onClick={()=>edit({name:'本团故事时间',initial:{date:r.story},fields:[['date','故事日期，如 1927-03-14，留空按团次']],done:v=>change({periods:{...d.periods,[r.sid]:v.date||''}})})}>调整故事时间</button>
 <button onClick={()=>set('events',e.id,{...e,hidden:true})}>删除</button></div></article>}):<div className="life-box"><Empty compact icon="file" title={mod||kind?'没有符合筛选条件的事件':'还没有时间线事件'} description={mod||kind?'试试切换模组或事件类型，或清除筛选条件。':'可以点击上方「＋ 补充事件」记录角色的关键经历。'} action={(mod||kind)?<button onClick={()=>{M('');K('')}}>清除筛选</button>:undefined}/></div>}
 {events.filter(e=>e.hidden).map(e=><button key={e.id} onClick={()=>set('events',e.id,{...e,hidden:false})}>恢复 · {e.text?.slice(0,18)}</button>)}</>})()}
 {tab===3&&<>
 <div className="life-actions">{filter}<small>显示最后一次有据可查的读数。未记录的绝对值留空。</small></div>
 <div className="life-grid">{plot(points('san'),'SAN 理智')}{plot(points('hp'),'HP 生命')}</div>
 {rs.map(r=><section key={r.sid} className="life-box">{shot(r)}<h3>{r.title}</h3>
 {(['san','hp'] as const).map(k=><div key={k}>{r[k].map((v,i)=><span key={i}>{k.toUpperCase()} {fmt(v.value)}（变化 {fmt(v.delta)}）{reference(r,[v.ref])} </span>)}</div>)}
 {items.filter(e=>e.sid===r.sid&&['精神变化','身体变化','外貌变化'].includes(e.kind||'')).map(e=><p key={e.id}>{e.text}{reference(r,e.refs)}</p>)}
 {extra(r)&&!d.hidden_analysis.includes(r.sid)&&<p>AI 分析 · {extra(r)}{reference(r,chapter(r).refs)}</p>}
 {extra(r)&&<button onClick={()=>change({hidden_analysis:toggle(d.hidden_analysis,r.sid)})}>{d.hidden_analysis.includes(r.sid)?'显示分析':'隐藏分析'}</button>}
 </section>)}
 <h2>技能成长</h2><button disabled={!rs.length} onClick={()=>skill()}>补充成长</button>
 {skills.length?<p>单次提升最大 · {skills.slice().sort(([,a],[,b])=>(b.after!-b.before!)-(a.after!-a.before!))[0][1].title}</p>:<p>未发现明确的技能成长记录，普通检定不计入提升。</p>}
 {skills.map(([k,v])=><p key={k}>{v.title}　{v.before} → {v.after}　{get(v.sid)?.title} <JumpLinks id={v.sid!} refs={v.refs}/><button onClick={()=>skill(v,k)}>修正</button><button onClick={()=>set('skills',k,{...v,hidden:true})}>移除</button></p>)}
 <h2>阶段对比</h2><div className="life-grid">{[left,right].map((sid,i)=>{const r=get(sid);return r&&<article key={i} className="life-box"><select value={sid} onChange={e=>(i?R:L)(e.target.value)}>{roundOptions}</select>
 {shot(r)}<p>{r.appearance||'外貌未知'}</p><p>SAN {fmt(r.san.at(-1)?.value)} · HP {fmt(r.hp.at(-1)?.value)}</p><p>{r.status||'状态未知'}</p><p>{r.observations.personality?.value||'性格未知'}</p>{reference(r,r.observations.personality?.refs)}</article>})}</div>
 </>}
 {tab===4&&<>
 <div className="life-actions"><select aria-label="相册分类" value={photoKind} onChange={e=>P(e.target.value)}><option value="">全部照片</option>{[...new Set(photos.map(t=>t.kind))].map(k=><option key={k}>{k}</option>)}</select>
 <label><input type="checkbox" checked={fav} onChange={()=>F(!fav)}/>只看收藏</label>
 <select value={right} onChange={e=>R(e.target.value)}>{roundOptions}</select>
 <label>上传照片<input type="file" accept="image/png,image/jpeg,image/webp" onChange={e=>{
 const f=e.target.files?.[0];if(!f)return
 const body=new FormData();body.append('file',f)
 void a.run(async()=>{await send(base+'/photo?sid='+(right||'')+'&revision='+lib.revision,'POST',body);await refresh()})
 e.target.value=''
 }}/></label>
 <ImageButton disabled={!right} onClick={()=>{if(confirm('将发送所选时期的职业、年龄、外貌、画风及参考图片，可能产生费用。确认生成？'))void a.run(()=>send('/investigators/'+id+'/portrait','POST',{consent:true,regenerate:true,session_id:right,scope:'single'}),'已提交，生成后请刷新相册。')}}>生成该时期画像</ImageButton>
 <button onClick={()=>refresh()}>刷新相册</button><button onClick={()=>{T(9);V('keeper');A(['相册'])}}>批量导出</button></div>
 {compare.length===2&&<div className="life-grid">{compare.map(k=><img key={k} className="life-compare" src={photos.find(t=>t.id===k)?.url}/>)}</div>}
 {!gallery.length&&<div className="life-box"><Empty compact icon="person" title="暂无此类照片" description="可以直接上传图片，不需要开启生图。" action={(photoKind||fav)?<button onClick={()=>{P('');F(false)}}>查看全部照片</button>:undefined}/></div>}
 <div className="life-album">{gallery.map((t,i)=><article className="life-paper" key={t.id}>
 <img loading="lazy" onClick={()=>I(i)} src={t.url} alt={t.title}/>
 <small>{t.kind}　{get(t.sid)?.date||t.created?.slice(0,10)}</small><h3>{t.title}</h3><p>{t.notes||get(t.sid)?.appearance}</p>
 <div className="life-actions">
 <button onClick={()=>set('photos',t.id,{...t,favorite:!t.favorite})}>{t.favorite?'★ 已收藏':'☆ 收藏'}</button>
 <button onClick={()=>C(toggle(compare,t.id).slice(-2))}>{compare.includes(t.id)?'已选':'对比'}</button>
 <button onClick={()=>change({cover:t.id})}>{d.cover===t.id?'当前封面':'设为封面'}</button>
 <button onClick={()=>edit({name:'相册注释',initial:t,fields:[['title','标题'],['kind','分类',['初始画像','历次画像','外貌变化','纪念画像','团体合照','场景插画','上传图片']],['notes','说明']],done:v=>set('photos',t.id,v)})}>编辑</button>
 {t.asset&&<button onClick={()=>{const photos={...d.photos};delete photos[t.id];void change({photos,cover:d.cover===t.id?'':d.cover})}}>删除上传</button>}</div></article>)}</div>
 {gallery[index]&&<div className="life-screen" role="dialog" aria-modal="true" aria-label="照片大图预览" onClick={e=>{if(e.target===e.currentTarget)I(-1)}}>
 <img src={gallery[index].url} alt={gallery[index].title}/>
 <div className="life-screen-caption">{gallery[index].title} · {index+1} / {gallery.length}（← / → 切换，Esc 关闭）</div>
 <div className="life-screen-bar"><button onClick={()=>I((index+gallery.length-1)%gallery.length)}>上一张</button><button onClick={()=>I(-1)}>关闭</button><button onClick={()=>I((index+1)%gallery.length)}>下一张</button></div>
 </div>}</>}
 {tab===5&&<>{filter}
 {metrics([['已知模组',new Set(rs.map(r=>r.module).filter(Boolean)).size],['参团',rs.length],['估算时长',duration],['角色发言',rs.reduce((n,r)=>n+r.speech,0)],['明确幸存模组',new Set(rs.filter(r=>r.module&&/幸存结局|存活结局|活下来/.test(r.status)).map(r=>r.module)).size],['总检定',rolls.length],['成功',wins+' 次 · '+(rolls.length?(100*wins/rolls.length).toFixed(1)+'%':'—')],['失败',(rolls.length-wins)+' 次 · '+(rolls.length?(100-100*wins/rolls.length).toFixed(1)+'%':'—')],['最长连续成功',streak(true)],['最长连续失败',streak(false)],['技能成长',skills.length],['受伤记录',points('hp').filter(v=>Number(v.delta)<0).length],['SAN 损失',points('san').reduce((n,v)=>n-Math.min(0,v.delta||0),0)],['HP 损失',points('hp').reduce((n,v)=>n-Math.min(0,v.delta||0),0)],['疯狂候选',items.filter(e=>e.kind==='精神变化'&&e.text?.includes('疯狂')).length],['濒死候选',items.filter(e=>e.kind==='身体变化'&&e.text?.includes('濒死')).length]])}
 <div className="life-grid">{['技能频率与成功率','检定结果分布'].map((t,i)=><article className="life-box" key={t}><h3>{t}</h3>
 {distribution(rolls.map(c=>i?c.result:c.skill||'未知')).map(([k,n])=>{const subset=rolls.filter(c=>(i?c.result:c.skill||'未知')===k)
 return <details key={k}><summary>{k}　{n} 次　{!i&&(subset.filter(c=>c.result.includes('成功')).length/n*100).toFixed(1)+'%'}<progress max={rolls.length} value={n}/></summary>
 {subset.map((c,j)=><p key={j}>{c.skill} {c.roll}/{c.target} · {c.result} <JumpLinks id={c.sid} refs={[c.ref]}/></p>)}</details>})}</article>)}</div>
 <h3>各团检定次数</h3>{stages.map(x=><p key={x.sid}><a href={sessionLink(x.sid)+'?view=statistics'}>{get(x.sid)?.module} · {x.title}</a>　{x.n} 次</p>)}</>}
 {tab===6&&(()=>{const visibleQuotes=quotes.filter(q=>!fav||d.quotes[q.id]?.favorite);return <><div className="life-actions">{filter}<label><input type="checkbox" checked={fav} onChange={()=>F(!fav)}/>只看收藏</label></div>
 {visibleQuotes.length?visibleQuotes.map(q=>{const v=d.quotes[q.id]||{}
 return <article className="life-box" key={q.id}><small>{get(q.sid)?.title}　{q.time}</small><blockquote>{q.text}</blockquote><p>{v.title}　{v.notes}</p><JumpLinks id={q.sid} refs={q.refs}/>
 <div className="life-actions"><button onClick={()=>set('quotes',q.id,{...v,sid:q.sid,favorite:!v.favorite})}>{v.favorite?'★ 已收藏':'收藏'}</button><button onClick={()=>edit({name:'台词笔记',initial:{...v,sid:q.sid},fields:[['title','标签'],['notes','备注']],done:x=>set('quotes',q.id,x)})}>标签与备注</button><button onClick={()=>change({motto:q.id})}>{q.id===d.motto?'代表台词':'设为代表台词'}</button><button onClick={()=>scene(q)}>收藏片段</button></div></article>}):<div className="life-box"><Empty compact icon="file" title={fav?'还没有收藏的台词':'暂无提取到的台词'} description={fav?'关闭「只看收藏」即可浏览全部角色语录。':'在包含角色发言的团次卷宗中可自动整理经典语录。'} action={fav?<button onClick={()=>F(false)}>查看全部语录</button>:undefined}/></div>}</>})()}
 {tab===7&&<><div className="life-actions"><button onClick={()=>play({mode:'short'})}>约一分钟</button><button onClick={()=>play({mode:'long'})}>约三分钟</button><button onClick={()=>play({mode:'full'})}>完整生涯</button><button disabled={!d.clips.length} onClick={()=>play({mode:'clips'})}>播放精选合集</button><button onClick={()=>scene({})}>＋ 选择片段</button></div>
 {d.clips.map((v,i)=><article className="life-box" key={i}><h3>{v.title}</h3><p>{get(v.sid)?.title} · #{v.start} — #{v.end}　{v.notes}</p>
 <div className="life-actions"><button onClick={()=>play({sid:v.sid,ref:Number(v.start),end:Number(v.end)})}>播放</button>{[-1,1].map(n=><button key={n} disabled={!d.clips[i+n]} onClick={()=>change({clips:move(d.clips,i,n)})}>{n<0?'上移':'下移'}</button>)}<button onClick={()=>change({clips:d.clips.filter((_,j)=>i!==j)})}>移除</button></div></article>)}
 <h3>放映室收藏与推荐</h3>
 {[...lib.highlights,...items.filter(e=>e.turn||e.kind==='重大抉择'||e.kind==='重要发现').map(v=>({...v,title:v.text?.slice(0,35)})),...rolls.filter(c=>['大成功','大失败','失败'].includes(c.result)).map(c=>({sid:c.sid,title:c.skill+' · '+c.result,refs:[c.ref]}))].map((v,i)=><p key={i}>{get(v.sid)?.title}　{v.title} <button onClick={()=>scene(v)}>加入精选</button></p>)}</>}
 {tab===8&&<article className="life-paper memorial">
 <small>生 涯 纪 念 册　 /　{end?'守密人已确认':'等待确认'}</small><h2>{p.name} · {end?.kind||'生涯未封存'}</h2>
 {cover&&<img className="life-compare" src={cover}/>}
 <blockquote>{end?.summary||quote?.text}</blockquote><p>{end?.date}　{end?.title}</p><p>{end?.text||'仅由守密人确认重大结局，不根据生命值或台词自动判定。'}</p>
 {finalRound&&<><h3>{finalRound.module} · {finalRound.title}</h3>
 <p>团末记录　{finalRound.status||'未知'}</p><p>最后行动　{finalRound.lastAction||'未知'}</p>
 <p>最后检定　{finalRound.checks.at(-1)?.skill||'未知'} {finalRound.checks.at(-1)?.result}</p><p>最后发言　{finalRound.quotes.at(-1)?.text||'未知'}</p><p>SAN {fmt(finalRound.san.at(-1)?.value)}　HP {fmt(finalRound.hp.at(-1)?.value)}</p></>}
 <p>{end?.notes}</p>
 <div className="life-actions"><button disabled={!all.length} onClick={()=>terminal(end)}>{end?'修改结局':'确认结局'}</button>{end&&<button onClick={()=>{if(confirm('撤销结局并重新开启档案？'))void change({ending:undefined})}}>撤销并重新开启</button>}<button onClick={()=>play({mode:'long'})}>播放生涯回顾</button></div></article>}
 {tab===9&&<>
 <section className="life-box"><h2>选择分享范围</h2>
 <div className="life-actions"><select value={view} onChange={e=>V(e.target.value)}><option value="public">公开分享版</option><option value="personal">调查员个人版</option><option value="keeper">守密人完整版</option></select>
 <select value={through} onChange={e=>U(e.target.value)}><option value="">截至最新一团</option>{roundOptions}</select>
 <label><input type="checkbox" checked={hide} onChange={()=>H(!hide)}/>遮盖玩家昵称和常见敏感标识</label></div>
 <p>{view==='keeper'?'含守密人私有内容，请勿直接发给玩家。':'仅使用玩家卷宗授权的原文和放映室素材，不分享人工私注、AI 传记或未授权照片。'} 预览后请核对原文中的名字和敏感内容。</p>
 <div className="life-actions">{['概览','传记','时间线','成长','语录','统计','相册','纪念册','回放'].map(k=><label key={k}><input type="checkbox" disabled={view!=='keeper'&&['成长','概览','纪念册'].includes(k)} checked={parts.includes(k)} onChange={()=>A(toggle(parts,k))}/>{k}</label>)}</div>
 <details><summary>选择章节（{chosen.length}）</summary>{all.map(r=><label key={r.sid}><input type="checkbox" checked={chosen.includes(r.sid)} onChange={()=>D(toggle(chosen,r.sid))}/>{r.title}</label>)}</details>
 <div className="life-actions"><button className="accent" onClick={()=>a.run(async()=>W(await (await file('html',opts)).text()))}>生成分享预览</button>
 {preview&&['html','pdf','md','png','zip',...(parts.includes('回放')?['movie']:[])].map(k=><button key={k} onClick={()=>download(k)}>{k==='movie'?'独立回放':k.toUpperCase()}</button>)}</div>
 <small>互动回放请用 HTML 或 ZIP。Markdown 只含文字，PDF 和 PNG 为静态版。</small></section>
 {preview&&<iframe className="life-preview" sandbox="allow-scripts" title="分享预览" srcDoc={preview}/>}</>}
 </fieldset></div>
}

