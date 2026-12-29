import {useState,useEffect} from 'react'
import {ArrowRight, BookOpen, Film, RotateCcw} from 'lucide-react'
import {request,send,readingLink,sessionLink,portraitLink,errorText} from './model'
import type {Library,Session} from './model'
import {useResource,Notice,PageHeading,Loading,SectionTitle,Empty,ConfirmDialog,Dialog} from './ui'
import {RestoreSummary,type RestoreDifference} from './restoreReview'
import {usageDetails,type TaskUsage} from './taskUsage'

type Props={library:Library,changed:()=>void,page:string,id?:string}
type Folder={path:string,module:string,auto:boolean}
type Watch={enabled:boolean,folders:Folder[],existing:boolean,ignore:string[]}
type Task=TaskUsage&{matches?:Record<string,{options:string[],line:number,text:string}>,hosts?:string[],roles?:string[],ambiguous?:boolean,id:string,name:string,status:string,created:string,error?:string,progress?:number,module:string,sid?:string,source?:string,token:string,quality?:Record<string,number>,encoding:string,candidates:{id:string,title:string,can_continue:boolean,new_messages:number}[],stats?:Record<string,number>}
type Queue={active:(TaskUsage&{id:string,filename:string,status:string,progress:number,error:string})[],config:Watch,tasks:Task[],error:string}
const link=(id:string)=>'#/sessions/'+id+'?view=screening'
const fmt=(n:number)=>(n/1048576).toFixed(2)+' MiB'
function Pairs({values}:{values:Record<string,number>}){
 if(!Object.keys(values).length)return null
 return <div className="caps-stats">{Object.entries(values).map(([k,n])=><span key={k}>{k} <b>{n}</b></span>)}</div>
}

function Usage({task}:{task:TaskUsage & {status:string}}){
 const {text,values}=usageDetails(task,['分析中','running','queued'].includes(task.status))
 if(!text)return null
 if(!task.calls)return <small className="muted">{text}</small>
 return <div className="task-usage"><p>{text}</p><Pairs values={values}/></div>
}

function taskActions(t:Task){
 if(t.report_outdated)return ['重试']
 if(t.status==='分析中'||t.status==='已跳过')return []
 if(t.status==='待确认')return ['确认','暂停','忽略','取消']
 if(t.status==='暂停')return [t.sid?'分析':'恢复','取消']
 if(t.status==='取消'||t.status==='忽略')return ['恢复']
 return t.sid?['分析','重试']:['重试','取消']
}

export function Intake({page,changed,library}:Props){
 const {value,error,refresh}=useResource<Queue>('/intake',undefined,3000)
 const [local,set]=useState<Watch>()
 const [msg,note]=useState('')
 const [msgTone,setMsgTone]=useState<'error'|'success'>('error')
 const [busy,wait]=useState(false)
 // The intake and library timers are independent. Don't offer links until
 // their destination exists in the current library snapshot.
 const available=new Set(library.sessions.map(s=>String(s.id)))
 const missing=value?.tasks.find(t=>t.sid&&!available.has(t.sid)&&t.status!=='已被新版替代')?.sid
 useEffect(()=>{if(missing)changed()},[missing,changed])
 const cfg=local||value?.config
 if(!cfg||!value)return error?<Notice>{error} <button type="button" className="inline-link" onClick={()=>void refresh().catch(()=>{})}>重试</button></Notice>:<Loading label="正在读取归档任务…"/>
 const update=(i:number,f:Partial<Folder>)=>set({...cfg,folders:cfg.folders.map((x,j)=>j===i?{...x,...f}:x)})
 async function run(job:()=>Promise<unknown>, okText=''){
  wait(true);note('')
  try {await job(); await refresh(); changed();set(undefined); if(okText){setMsgTone('success');note(okText)}}
  catch(e){setMsgTone('error');note(errorText(e));await refresh()}finally{wait(false)}
 }
 const tasks=value.tasks.filter(t=>t.status!=='已被新版替代'&&(page!=='pending'||['待确认','失败','暂停'].includes(t.status)))
 if(page==='pending')tasks.reverse()
 return <div className="caps">
 <PageHeading title={page==='pending'?'待确认事项':page==='tasks'?'后台任务':'自动归档'} details={page==='auto'?'监控只在档案馆运行时生效。日志保留在原目录，默认在本机处理。':page==='pending'?'核对原文件、发言人身份与续导来源，确认后再写入档案。':'正在排队或分析中的任务，可在此暂停、取消或从断点继续。'}/>
 {msg&&<Notice tone={msgTone} onDismiss={()=>note('')}>{msg}</Notice>}
 {(error||value.error)&&<Notice>{error||value.error}</Notice>}
 {page==='auto'&&<section className="panel intake-settings">
 <div className="intake-head"><div><h2>{value.config.enabled?'正在监控':'监控已暂停'}</h2><p className="muted">监控已添加的本地目录，发现新的 TXT 日志时自动整理。</p></div>
 <label className="intake-switch"><input type="checkbox" role="switch" checked={cfg.enabled} onChange={e=>set({...cfg,enabled:e.target.checked})}/> 启用托盘监控</label></div>
 {cfg.folders.length ? <div className="intake-folders">{cfg.folders.map((f,i)=><div className="intake-folder" key={i}>
 <div className="intake-folder-fields">
 <input aria-label="日志目录" placeholder="本机 TXT 日志目录完整路径" value={f.path} onChange={e=>update(i,{path:e.target.value})}/>
 <input aria-label="模组" placeholder="所属模组" value={f.module} onChange={e=>update(i,{module:e.target.value})}/>
 <label><input type="checkbox" checked={f.auto} onChange={e=>update(i,{auto:e.target.checked})}/> 清晰匹配时自动入库</label>
 </div>
 <button className="button quiet" type="button" onClick={()=>set({...cfg,folders:cfg.folders.filter((_,j)=>j!==i)})}>移除</button></div>)}</div>
 : <div className="intake-no-folders"><p className="muted">还没有监控目录。添加本机日志目录，填写所属模组后即可启用。</p></div>}
 <div className="actions"><button type="button" onClick={()=>set({...cfg,folders:[...cfg.folders,{path:'',module:'',auto:false}]})}>＋ 添加目录</button>
 <label><input type="checkbox" checked={cfg.existing} onChange={e=>set({...cfg,existing:e.target.checked})}/> 新增目录时也扫描已有日志</label></div>
 <label>忽略文件名或通配符，每行一条<textarea value={cfg.ignore.join('\n')} onChange={e=>set({...cfg,ignore:e.target.value.split('\n')})}/></label>
 <button className="button primary" disabled={busy} onClick={()=>{
  if(cfg.folders.some(f=>!f.path.trim())){setMsgTone('error');note('请填写已添加目录的完整路径，或先移除空白目录。');return}
  void run(()=>send('/intake','PUT',cfg),'监控设置已保存。')
 }}>{busy?'正在保存…':'保存监控设置'}</button>
 </section>}
 {page==='tasks'&&<small className="muted">用量按本次分析统计，包含自动续写。重试前的请求也可能计费，实际费用以渠道账单为准。</small>}
 {page==='tasks'&&value.active.map(j=><section className="panel" key={j.id}><h3>{j.filename} · {j.status==='queued'?'排队中':j.status==='failed'?'等待重试':'分析中'}</h3>
 <progress value={j.progress} max="100"/> {j.progress}% {j.error}
 <Usage task={j}/>
 <div className="actions">{(j.status==='failed'?['分析']:['暂停','取消']).map(action=><button key={action} disabled={busy} onClick={()=>{
 if(action==='分析'&&!confirm('将未完成的日志分段交给当前模型。已提交过的请求可能重复计费，继续吗？'))return
 run(()=>send('/jobs/'+j.id,'POST',{action,consent:action==='分析'}))
 }}>{action==='分析'?'从断点继续':action}</button>)}<a href={sessionLink(j.id)}>查看卷宗</a></div></section>)}
 <nav className="intake-nav panel" aria-label="归档视图">
  <strong>归档记录 · {tasks.length}</strong>
  <a href="#/auto" aria-current={page==='auto'?'page':undefined}>监控设置</a>
  <a href="#/pending" aria-current={page==='pending'?'page':undefined}>待确认</a>
  <a href="#/tasks" aria-current={page==='tasks'?'page':undefined}>全部任务</a>
 </nav>
 {!tasks.length&&<section className="panel intake-empty"><Empty icon="folder" title={page==='pending'?'没有待确认事项':'暂无归档任务'} description={page==='pending'?'自动归档发现歧义或需要核对的日志时，会出现在这里。':'可前往自动归档添加日志目录，或手动导入 TXT 日志。'} action={<a className="button secondary" href="#/import">手动导入</a>} /></section>}
 {tasks.map(t=><form className="panel" key={t.id+t.token} onSubmit={e=>e.preventDefault()}>
 <small>{t.created}　{t.encoding}　{t.module}</small><h3>{t.name}　<em>{t.report_outdated?'报告待更新':t.status}{t.status==='分析中'?' '+(t.progress??0)+'%':''}</em></h3>
 {t.report_outdated?<p role="status">团次卷宗已完成。点「更新变化报告」即可同步，无需再次调用模型。</p>:t.error&&<Notice>{t.error}</Notice>}
 {t.report_outdated&&t.error?.startsWith('卷宗已完成')&&<Notice>{t.error}</Notice>}
 {t.quality&&<p>识别为 {t.quality.format} · 发言 {t.quality.messages} 条 · 发言人 {t.quality.speakers} 位 · 检定 {t.quality.checks} 次 · 未匹配 {t.quality.unmatched} 行</p>}
 {t.hosts&&<p>主持人 · {t.hosts.join('、')||'待核对'}　角色 · {t.roles?.join('、')||'待核对'}</p>}
 {t.ambiguous&&<Notice>发现身份或模组歧义，请先核对后再确认。</Notice>}
 {t.status==='待确认'&&Object.entries(t.matches||{}).map(([name,m])=><label key={name}>第 {m.line} 行 · {m.text}
 <select name={'identity:'+name} defaultValue=""><option value="">请选择调查员</option>
 {m.options.map(n=><option key={n} value={n}>沿用 {n}</option>)}<option value={name}>保留原名 {name}</option></select></label>)}
 {!t.report_outdated&&t.stats&&<Pairs values={t.stats}/>}
 {!(page==='tasks'&&value.active.some(j=>j.id===t.sid))&&<Usage task={t}/>}
 {t.status==='待确认'&&<div className="actions"><input name="module" defaultValue={t.module} placeholder="填写或核对模组名称"/>
 <select name="source" defaultValue={t.source||''}><option value="">作为独立团次</option>{t.candidates.map(c=><option key={c.id} value={c.id} disabled={!c.can_continue}>{c.title} · {c.can_continue?'续导 '+c.new_messages+' 条':'范围不明确'}</option>)}</select></div>}
 <div className="actions">{t.sid&&(available.has(t.sid)
   ? <><a href={sessionLink(t.sid)}>核对卷宗</a><a href={'#/time/'+t.sid}>核对变化</a><a href={'#/paper/'+t.sid}>查看团报</a><a href={link(t.sid)}>播放本团</a><a href="#/lives">查看生涯</a><a href="#/">返回首页</a></>
   : <span role="status" className="muted">正在同步团次列表… <button type="button" className="inline-link" onClick={changed}>重新载入</button></span>)}
 {taskActions(t).map(action=><button key={action} disabled={busy} onClick={e=>{
 const data=new FormData(e.currentTarget.form!)
 if(action==='分析'&&!confirm('将把该团日志发送给当前文本模型，可能消耗额度。确认继续？'))return
 const identities=Object.fromEntries(Object.keys(t.matches||{}).map(name=>[name,data.get('identity:'+name)||'']))
 const retryOnly=action==='分析'&&value.active.some(j=>j.id===t.sid&&j.status==='failed')
 run(()=>send('/intake/'+t.id,'POST',{action,identities,source:data.get('source')||null,module:data.get('module')||t.module,token:t.token||'',consent:action==='分析',retry_only:retryOnly}))
 }}>{action==='分析'?'授权模型分析':action==='重试'&&t.sid?'更新变化报告':action}</button>)}</div>
 </form>)}</div>
}

type VaultInfo={sizes:Record<string,number>,points:{name:string,size:number}[],current?:{
 directory:string,sessions:number,investigators:number
}}
export function Vault({changed}:{changed:()=>void}){
 const {value,error,refresh}=useResource<VaultInfo>('/vault')
 const [review,setReview]=useState<{name:string,diff:RestoreDifference}>()
 const [msg,note]=useState('')
 const [msgTone,setMsgTone]=useState<'success'|'error'>('success')
 const [busy,set]=useState(false)
 async function act(name?:string){
 set(true);note('')
 try{
 if(name){
 const diff=await send<RestoreDifference>('/vault/'+encodeURIComponent(name)+'/preview','POST')
 setReview({name,diff})
 return
 }else if(confirm('清理未被引用的放映室素材？清理前会创建恢复点。'))await send('/vault/clean','POST')
 else return
 changed();await refresh();setMsgTone('success');note('未用素材已清理。')
 }catch(e){setMsgTone('error');note(errorText(e))}finally{set(false)}
 }
 const reasons:Record<string,string>={session:'删除团次',merge:'合并调查员',portrait:'删除画像',restore:'恢复前',daily:'每日备份',auto:'自动归档',before140:'升级前',upgrade:'升级前',clean:'清理前'}
 return <section className="vault-section">
 <div className="vault-heading">
  <div><h2>空间与恢复点</h2><p className="muted">恢复点保留整个档案库。自动归档和每日备份各保留最近七份。</p></div>
  <button className="button secondary" type="button" disabled={busy||!value?.sizes['可清理素材']} onClick={()=>act()}><RotateCcw /> 清理未用素材</button>
 </div>
 {msg&&<Notice tone={msgTone} onDismiss={()=>note('')}>{msg}</Notice>}
 {error&&<Notice>{error} <button type="button" className="inline-link" disabled={busy} onClick={()=>void refresh().catch(()=>{})}>重试</button></Notice>}
 {value&&<>
  {value.current&&<details className="vault-library">
   <summary>当前档案与升级 <span>{value.current.sessions} 团 · {value.current.investigators} 名调查员</span></summary>
   <p>正在使用的档案目录</p>
   <code>{value.current.directory}</code>
   <p>安装版更新时，先保存编辑，等任务完成后右键托盘图标退出。运行安装包，点「保留档案并更新」。新版会先保存恢复点，再打开原档案。</p>
   <p>便携版换目录时会查找本机安装版。核对数量后点「继承并打开」即可。要换一份档案，点「更多选项」。新旧档案各自保存，副本的自动归档监控需重新开启。</p>
   <p className="muted">若这里的团次与预期不符，先对照旧版的档案目录。恢复备份会替换当前档案，请先备份并预览差异。</p>
  </details>}
  <dl className="vault-sizes">{Object.entries(value.sizes).map(([k,v])=><div key={k}><dt>{k}</dt><dd>{fmt(v)}</dd></div>)}</dl>
  {value.points.length ? <ul className="vault-points" aria-label="恢复点">
   {value.points.map(p=>{
    const key=p.name.split('-').pop()!.split('.')[0]
    return <li key={p.name}>
     <span className="vault-point-icon"><RotateCcw aria-hidden /></span>
     <div><strong>{reasons[key]||'恢复点'}</strong><small>{p.name.slice(0,15)} · {fmt(p.size)}</small></div>
     <button className="button quiet" type="button" disabled={busy} onClick={()=>act(p.name)}>预览差异并恢复</button>
    </li>
   })}
  </ul> : <p className="vault-no-points muted">还没有恢复点。自动备份或删除前会在这里留下记录。</p>}
 </>}
 {review&&<ConfirmDialog close={()=>setReview(undefined)} confirmation={{
   title:'恢复到这个时间点？',label:'确认恢复',danger:true,
   text:<RestoreSummary name={review.name} diff={review.diff}/>,
   run:async()=>{
     await send('/vault/'+encodeURIComponent(review.name)+'/restore?guard='+review.diff.guard,'POST')
     setMsgTone('success');note('已恢复至所选恢复点。')
     changed();void refresh().catch(()=>{})
   },
 }}/>}
 </section>
}

export function Collection({library,page}:Props){
 if(page==='lives')return <div className="caps">
  <PageHeading title="人生档案" details={`从调查员照片墙翻开个人生涯。${library.investigators.length ? '共 '+library.investigators.length+' 份档案。' : ''}`}/>
  {library.investigators.length ? <div className="caps-wall collection-wall">{library.investigators.map(p=><a key={p.id} href={'#/investigators/'+p.id+'?view=life'}>
   {p.portrait?<img loading="lazy" alt={p.name} src={portraitLink(p.id)+'&thumb=true'}/>:<strong>{p.name.slice(0,1)}</strong>}
   <small>NO. {String(p.id).slice(0,8).toUpperCase()}</small><h3>{p.name}</h3><em>{p.status||'状态未知'}</em> · {p.session_count} 团</a>)}</div>
   : <section className="panel"><Empty icon="person" title="还没有调查员档案" description="导入并分析日志后，调查员会出现在这里。" action={<a className="button primary" href="#/import">导入首份日志</a>} /></section>}
 </div>
 const modules=[...new Set(library.sessions.map(x=>x.module).filter(x=>x&&x!=='未知'))]
 const title=page==='memoir'?'跑团回忆录':'泡泡放映室'
 const Icon=page==='memoir'?BookOpen:Film
 return <div className="caps collection-page">
  <PageHeading title={title} details="选择要回顾的模组"/>
  {modules.length ? <div className="collection-modules">{modules.map(m=>{
   const entries=library.sessions.filter(x=>x.module===m)
   return <a className="panel collection-module" key={m} href={'#/modules?name='+encodeURIComponent(m)+'&view='+page}>
    <span className="collection-icon"><Icon aria-hidden /></span>
    <span className="collection-copy"><strong>{m}</strong><small>{entries.length} 个团次 · 最近 {entries[0]?.date||'日期未知'}</small></span>
    <ArrowRight aria-hidden />
   </a>
  })}</div> : <section className="panel"><Empty icon="folder" title="还没有可回顾的模组" description="选好模组名称后，这里会出现对应的回顾入口。" action={<a className="button secondary" href="#/sessions">前往卷宗设置模组</a>} /></section>}
  {page==='screening'&&library.sessions.filter(s=>!modules.includes(s.module)).map(s=><a className="panel collection-module" key={s.id} href={link(String(s.id))}><span className="collection-icon"><Film aria-hidden /></span><span className="collection-copy"><strong>{s.title}</strong><small>未归属模组</small></span><ArrowRight aria-hidden /></a>)}
 </div>
}

type Field={sid:string,ref?:number,value:string}
type Snapshot={history:{sid:string,number:number,date:string,story:string,text:string,refs:{ref:number,text:string}[]}[],fields:Record<string,Field>,photos:Record<string,string>,number:number,date:string,play:string}
function Travel({rows,sid,view}:{rows:Session[],sid:string,view:string}){
 const [other,compare]=useState('')
 const [story,chronological]=useState(false)
 const [play,show]=useState(false)
 const query='?view='+encodeURIComponent(view)
 const current=useResource<Snapshot>('/time/'+sid+query)
 const prior=useResource<Snapshot>(other?'/time/'+other+query:'')
 if(current.error||other&&prior.error)return <Notice>{current.error||prior.error} <button type="button" className="inline-link" onClick={()=>{void current.refresh().catch(()=>{});if(other)void prior.refresh().catch(()=>{})}}>重试</button></Notice>
 const a=other?prior.value:undefined,b=current.value
 if(other&&a?.number!==rows.findIndex(s=>s.id===other)+1)return <Loading label="正在读取对比团次…"/>
 if(!b)return <Loading label="正在还原历史状态…"/>
 const fields=[...new Set([...Object.keys(a?.fields||{}),...Object.keys(b.fields)])]
 function evidence(f?:Field){
 if(!f)return '未知'
 const label='第 '+(rows.findIndex(s=>s.id===f.sid)+1)+' 团'+(f.ref?' · #'+f.ref:'')
 return <>{f.value} <small>{view==='keeper'&&f.ref?<a href={sessionLink(f.sid,true,f.ref)}>{label}</a>:label}</small></>
 }
 function download(){
 if(!b)return
 const csv=[['记录','对照团次','当前团次','依据'],...fields.map(k=>[k,a?.fields[k]?.value||'未知',b.fields[k]?.value||'未知',String(b.fields[k]?.ref||'')])]
 const url=URL.createObjectURL(new Blob(['\ufeff'+csv.map(row=>row.map(v=>'"'+v.replace(/^[=+@-]/,"'$&").replaceAll('"','""')+'"').join(',')).join('\n')],{type:'text/csv'}))
 const x=document.createElement('a');x.download=(view==='keeper'?'守密人完整版-':'')+'团次对比.csv';x.href=url;x.click();setTimeout(()=>URL.revokeObjectURL(url),2000)
 }
 return <><div className="actions"><label>对比 <select value={other} onChange={e=>compare(e.target.value)}><option value="">只看该团</option>{rows.map((s,i)=><option key={s.id} value={s.id}>第 {i+1} 团 · {s.date}</option>)}</select></label>
 {a&&<button onClick={download}>导出对比表</button>}
 {b.play&&<button onClick={()=>show(!play)}>{play?'关闭回放':'从头回放至此团'}</button>}</div>
 {play&&<iframe className="caps-film" title="历史回放" sandbox="allow-scripts" srcDoc={b.play}/>}
 <div className="caps-pair">{[a,b].map((snap,i)=>snap&&<div key={i}><h3>第 {snap.number} 团 · {snap.date}</h3>
 {Object.entries(snap.photos).map(([name,url])=><img key={name} src={url} alt={name} title={name}/>)}</div>)}</div>
 <section className="panel"><div className="actions"><h2>截至本团的经历</h2>
 <button aria-pressed={!story} onClick={()=>chronological(false)}>跑团日期</button>
 {view==='keeper'&&<button aria-pressed={story} onClick={()=>chronological(true)}>故事时间</button>}</div>
 {[...b.history].sort((x,y)=>story?(x.story||'未知').localeCompare(y.story||'未知'):x.number-y.number).map(h=><details key={h.sid}><summary>第 {h.number} 团 · {story?h.story||'故事日期未知':h.date}</summary>
 <p>{h.text}</p>{h.refs.map((r,i)=><p key={i}>{view==='keeper'?<a href={sessionLink(h.sid,true,r.ref)}>#{r.ref}</a>:'#'+r.ref}　{r.text}</p>)}</details>)}</section>
 <section className="panel"><h2>团末状态 · 第 {b.number} 团</h2>
 {!fields.length&&<p>该视角暂无已确认记录。缺失字段保持未知。</p>}
 {fields.map(k=><div className={'caps-row '+(a&&a.fields[k]?.value!==b.fields[k]?.value?'different':'')} key={k}><b>{k}</b>{a&&<span>{evidence(a.fields[k])}</span>}<span>{evidence(b.fields[k])}</span></div>)}</section></>
}

type Draft={view:string,template:string,edits:Record<string,string>,locked:string[],paper:string,watermark:string,signature:string}
type Issue={scope:string,issue:string,lines:Record<string,string>,versions:{date:string,draft:Draft}[]}
const templates=['旧时代报纸','机密调查报告','调查员手记','欢乐团报','恐怖纪实','现代新闻']
function Paper({sid,view}:{sid:string,view:string}){
 const path='/paper/'+sid
 const {value,error,refresh}=useResource<Issue>(path+'?view='+encodeURIComponent(view))
 if(error)return <Notice>{error} <button type="button" className="inline-link" onClick={()=>void refresh().catch(()=>{})}>重试</button></Notice>
 return value?<Editor key={value.scope} issue={value} path={path} view={view} reload={refresh}/>:<Loading label="正在准备团报编辑器…"/>
}
function Editor({issue,path,view,reload}:{issue:Issue,path:string,view:string,reload:()=>Promise<unknown>}){
 const storage='paper-'+view+'-'+path+'-'+issue.scope
 const initial:Draft={view,template:templates[0],edits:{},locked:[],paper:'泡泡档案馆',signature:'',watermark:''}
 const [draft,set]=useState<Draft>(()=>JSON.parse(sessionStorage.getItem(storage)||'null')||issue.versions.at(-1)?.draft||initial)
 const [preview,display]=useState<{html:string,token:string,sensitive:boolean}>()
 const [msg,note]=useState('')
 const [busy,wait]=useState(false)
 const [undo,remember]=useState<Draft[]>([])
 const [mobile,narrow]=useState(false)
 function edit(change:Partial<Draft>){
 const next={...draft,...change}
 remember(h=>[...h.slice(-29),draft]);set(next);sessionStorage.setItem(storage,JSON.stringify(next));display(undefined);note('')
 }
 async function act(action:string){
 wait(true);note('')
 try{
 const payload={...draft,view,scope:issue.scope,token:preview?.token||''}
 if(action==='preview')display(await send(path+'/preview','POST',payload))
 else if(action==='save'){await send(path+'/save','POST',payload);await reload();note('已保存独立版本。')}
 else if(action==='polish'){
 if(!confirm('将本视角的原始剧情摘要发送到当前文本模型润色，可能产生费用。继续？'))return
 const res=await send<{text:string}>(path+'/polish','POST',{...payload,consent:true})
 edit({edits:{...draft.edits,'剧情摘要':res.text}})
 }else{
 const response=await fetch('/api'+path+'/'+action,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
 if(!response.ok)throw new Error((await response.json()).detail)
 const url=URL.createObjectURL(await response.blob())
 const a=document.createElement('a');a.href=url;a.download=(view==='keeper'?'守密人完整版-':'')+'本团团报.'+action;a.click();setTimeout(()=>URL.revokeObjectURL(url),5000)
 }
 }catch(e){
 const message=errorText(e)
 if(message.includes('团报知情范围')){
 sessionStorage.removeItem(storage);display(undefined);remember([]);set(initial)
 await reload()
 }
 note(message)
 }finally{wait(false)}
 }
 useEffect(()=>{void act('preview')},[])
 return <div className="caps-paper"><fieldset className="panel" disabled={busy}><legend>{issue.issue}</legend>
 <div className="actions"><select aria-label="团报模板" value={draft.template} onChange={e=>edit({template:e.target.value})}>{templates.map(t=><option key={t}>{t}</option>)}</select>
 <select aria-label="版本" value="" onChange={e=>e.target.value&&edit(issue.versions[Number(e.target.value)].draft)}><option value="">已存版本 · {issue.versions.length}</option>{issue.versions.map((v,i)=><option key={i} value={i}>#{i+1} {v.date}</option>)}</select></div>
 {(['paper','signature','watermark'] as const).map((k,i)=><label key={k}>{['报社名称','落款','水印'][i]} <input maxLength={100} value={draft[k]} onChange={e=>edit({[k]:e.target.value})}/></label>)}
 {Object.entries(issue.lines).map(([k,v])=><details key={k}><summary>{k} · {draft.locked.includes(k)?'已锁定':k in draft.edits?'改编':'原始记录'}</summary>
 <textarea disabled={draft.locked.includes(k)} rows={5} value={draft.edits[k]??v} onChange={e=>edit({edits:{...draft.edits,[k]:e.target.value}})}/>
 <div className="actions"><button onClick={()=>edit({locked:draft.locked.includes(k)?draft.locked.filter(x=>x!==k):[...draft.locked,k]})}>{draft.locked.includes(k)?'解锁':'锁定'}</button>
 <button disabled={draft.locked.includes(k)} onClick={()=>{const edits={...draft.edits};delete edits[k];edit({edits})}}>重新提取</button>
 {k==='剧情摘要'&&<button disabled={draft.locked.includes(k)} onClick={()=>act('polish')}>AI 润色</button>}</div></details>)}
 <div className="actions"><button disabled={!undo.length} onClick={()=>{edit(undo.at(-1)!);remember(undo.slice(0,-1))}}>撤销</button><button className="button primary" onClick={()=>act('preview')}>更新预览</button>
 <button disabled={!preview} onClick={()=>act('save')}>保存版本</button></div></fieldset>
 <section>{msg&&<Notice tone={msg==='已保存独立版本。'?'success':'error'} onDismiss={()=>note('')}>{msg}</Notice>}{preview?.sensitive&&<Notice>含敏感内容，请核对文字和素材。</Notice>}
 <div className="actions"><button onClick={()=>narrow(!mobile)}>{mobile?'桌面预览':'手机预览'}</button>{['html','pdf','png'].map(fmt=><button disabled={!preview||busy} key={fmt} onClick={()=>act(fmt)}>导出 {fmt.toUpperCase()}</button>)}</div>
 {preview?<iframe sandbox="" title="团报预览" style={{maxWidth:mobile?390:'100%'}} srcDoc={preview.html}/>:<p>{busy?'处理中…':'编辑已暂存，请更新预览后再导出。'}</p>}</section></div>
}

export function Timeline({page,library,id}:Props){
 const sessions=library.sessions
 const [view,pick]=useState(page==='paper'?'public':'keeper')
 const s=id?sessions.find(x=>x.id===id):sessions[0]
 const roster=useResource<{name:string,id:string}[]>(s?'/time/roster/'+s.id:'')
 if(!s)return <div className="panel"><Empty icon="file" title={id?'找不到这个截止团次':'还没有团次可回顾'}
  description={id?'该团次可能已被移除，请重新选择其他团次。':'导入并归档跑团日志后，即可在这里回溯历史状态或制作团报。'}
  action={<a className="button primary" href={id?'#/'+page:'#/import'}>{id?'重新选择':'导入日志'}</a>}/></div>
 const rows=sessions.filter(x=>x.id===s.id||s.module&&s.module!=='未知'&&x.module===s.module).sort((a,b)=>[a.date||a.created?.slice(0,10),a.created,a.id].join().localeCompare([b.date||b.created?.slice(0,10),b.created,b.id].join()))
 const index=rows.indexOf(s)
 const go=(v:unknown)=>location.hash='#/'+page+'/'+v
 return <div className="caps"><PageHeading title={page==='paper'?'团报收藏':'时光回溯'} details="按实际跑团顺序截止。未知资料不会从以后的团次补入。"/>
 <section className="panel timeline-panel">
  <div className="timeline-controls">
   <label className="timeline-field"><span>当前团次</span><select aria-label="当前团次" value={s.id} onChange={e=>go(e.target.value)}>{sessions.map(x=><option key={x.id} value={x.id}>{x.module} · {x.date||'日期未知'} {view==='keeper'?x.title:''}</option>)}</select></label>
   <label className="timeline-field"><span>知情范围</span><select aria-label="知情范围" value={view} onChange={e=>pick(e.target.value)}><option value="keeper">守密人完整版</option><option value="public">公共视角</option>{(roster.value||[]).map(p=><option key={p.id} value={p.id}>{p.name} · 个人视角</option>)}</select></label>
   <a className="button secondary timeline-switch" href={'#/'+(page==='time'?'paper':'time')+'/'+s.id}>{page==='time'?'制作团报':'回到当时'}</a>
  </div>
  <div className="timeline-track">
   <button type="button" disabled={!index} onClick={()=>go(rows[index-1].id)}>上一团</button>
   <div className="timeline-position"><b>第 {index+1} / {rows.length} 团</b><small>{s.date||'日期未知'} · {s.module||'未命名模组'}</small></div>
   <button type="button" disabled={index===rows.length-1} onClick={()=>go(rows[index+1].id)}>下一团</button>
   <button type="button" onClick={()=>go(rows.at(-1)!.id)}>返回现在</button>
  </div>
  <input aria-label="拖动选择团次" className="timeline-slider" type="range" min="0" max={rows.length-1} value={index} onChange={e=>go(rows[Number(e.target.value)].id)}/>
  <div className="timeline-ends"><small>第 1 团 · {rows[0]?.date||'日期未知'}</small><small>第 {rows.length} 团 · {rows.at(-1)?.date||'日期未知'}</small></div>
 </section>
 {page==='time'?<Travel key={s.id+view} rows={rows} sid={String(s.id)} view={view}/>:<Paper key={s.id+view} sid={String(s.id)} view={view}/>}</div>
}

function PublicSummary({sid,close}:{sid:string,close:()=>void}){
 const {value,error,refresh}=useResource<Issue>('/paper/'+sid+'?view=public')
 return <Dialog title="最新团报 · 公共摘要" close={close}>
  {error?<Notice>{error} <button type="button" className="inline-link" onClick={()=>void refresh().catch(()=>{})}>重试</button></Notice>
   :!value?<Loading compact label="正在核对公共视角…"/>
   :<div className="home-public-summary">
    <p className="muted">{value.issue}</p>
    {value.lines['标题']&&value.lines['标题']!==value.issue&&<h3>{value.lines['标题']}</h3>}
    <p>{value.lines['剧情摘要']||'本团暂时没有可公开的剧情。'}</p>
    {value.lines['散团时刻']&&value.lines['散团时刻']!==value.lines['剧情摘要']&&
      <blockquote><small>散团时刻</small>{value.lines['散团时刻']}</blockquote>}
    <a className="button secondary" href={'#/paper/'+sid}>打开团报</a>
   </div>}
 </Dialog>
}

function LatestSession({latest,simple,position}:{latest:Session,simple:boolean,position?:number}){
 const {value}=useResource<Queue>('/intake',undefined,10000)
 const {value:recent}=useResource<{id:string,name:string}[]>(simple?'':'/time/recent/'+latest.id)
 const [preview,showPreview]=useState(false)
 const pending=value?.tasks.filter(t=>t.status==='待确认').length||0
 const running=value?.active.find(t=>t.status==='running'||t.status==='queued')
 if(simple) return <>
  {(pending>0 || running) && <div className="home-work">
    {running&&<a href="#/tasks">正在生成档案 · {running.progress||0}% <ArrowRight /></a>}
    {pending>0&&<a href="#/pending">{pending} 件归档待确认 <ArrowRight /></a>}
  </div>}
  <section className="panel continue-story" aria-label="继续上次跑团">
   <Cover module={latest.module||''}/>
   <div className="continue-body">
    <div className="home-latest-meta">{position?'上次读到':'最近一团'}{latest.module&&latest.module!=='未知'?' · '+latest.module:''}{latest.date?' · '+latest.date:''}</div>
    <h2>{latest.title}</h2>
    <p>{position ? '第 '+position+' 条 · ' : ''}共 {latest.messages_count} 条发言</p>
    {!!position && <progress aria-label="上次阅读进度" value={position} max={latest.messages_count}/>} 
   </div>
   <a className="button secondary" href={readingLink(latest.id)}>继续阅读 <ArrowRight /></a>
  </section>
 </>
 return <section className="panel home-latest" aria-label="最近归档">
 <div className="home-latest-feature">
 <Cover module={latest.module||''}/>
 <div className="home-latest-main">
  <p className="home-latest-meta">最近归档{latest.module&&latest.module!=='未知'?' · '+latest.module:''}{latest.date?' · '+latest.date:''}</p>
  <h2><a href={sessionLink(latest.id)}>{latest.title}</a></h2>
  <p className="muted home-latest-summary">{latest.ending&&latest.ending!=='未知'?latest.ending:latest.summary?.slice(0,150)||'这份卷宗还没有摘要。'}</p>
  <div className="actions home-latest-links">
   <a className="button primary" href={sessionLink(latest.id)}>继续阅读</a>
   <a className="button secondary" href={'#/paper/'+latest.id}>最新团报</a>
   <button type="button" className="inline-link" onClick={()=>showPreview(true)}>查看公共摘要</button>
  </div>
 </div>
 </div>
 <div className="home-latest-side">
  <div className="home-latest-stats">
   <a href="#/pending"><span>待确认事项</span><strong>{pending}</strong></a>
   <a href="#/tasks"><span>后台任务</span><strong>{running?.progress!==undefined?running.progress+'%':'0'}</strong></a>
  </div>
  {!!recent?.length&&<div className="home-latest-people" aria-label="最近出场调查员">
   <a href="#/lives" className="muted">最近出场 · {recent.length} 人</a>
   {recent.slice(0,4).map(person=><a key={person.id} href={'#/investigators/'+person.id+'?view=life'}>{person.name} ↗</a>)}
   {recent.length>4&&<a href={sessionLink(latest.id)}>查看全部</a>}
  </div>}
 </div>
 {preview&&<PublicSummary sid={String(latest.id)} close={()=>showPreview(false)}/>}
 </section>
}

export function Highlights({library,simple=false}:{library:Library,simple?:boolean}){
 const last=simple && library.reading ? library.sessions.find(s=>s.id===library.reading?.session_id):undefined
 const latest=last||library.sessions[0]
 return latest?<LatestSession key={JSON.stringify([latest.id,latest.module,simple])} latest={latest} simple={simple}
   position={last?library.reading?.position:undefined}/>:null
}

const themes=['密斯卡托尼克大学','秘密调查局','旧日之梦','现代调查局','泛黄回忆录']
const defaults={theme:0,size:16,zoom:100,motion:true,background:'',sound:false,music:false}
function prefs(){return {...defaults,...JSON.parse(localStorage.getItem('archive-theme')||'{}')} as typeof defaults}
function apply(v:typeof defaults){
 const root=document.documentElement
 root.dataset.theme=String(v.theme);root.dataset.motion=String(v.motion)
 root.style.fontSize=v.size+'px';root.style.zoom=v.zoom+'%'
 root.style.setProperty('--custom-cover',v.background?'url("'+v.background+'")':'none')
 document.querySelector<HTMLMetaElement>('meta[name="theme-color"]')?.setAttribute('content',getComputedStyle(root).backgroundColor)
}
apply(prefs())
void request<typeof defaults>('/appearance').then(v=>{apply(v);localStorage.setItem('archive-theme',JSON.stringify(v))}).catch(()=>{})
let ctx:AudioContext|undefined
let track=0
function tone(freq:number,duration:number){
 ctx??=new AudioContext()
 const osc=ctx.createOscillator(),gain=ctx.createGain()
 osc.frequency.value=freq
 gain.gain.setValueAtTime(0.012,ctx.currentTime)
 gain.gain.exponentialRampToValueAtTime(.0001,ctx.currentTime+duration)
 osc.connect(gain);gain.connect(ctx.destination);osc.start();osc.stop(ctx.currentTime+duration)
}
function ambient(){
 if(!prefs().music){clearInterval(track);track=0;return}
 if(!track){let i=0;track=window.setInterval(()=>{if(!document.hidden)tone([146,220,261,196,164,220,293,196][i++%8],4)},1800)}
}
document.addEventListener('click',e=>{
 if(prefs().sound&&(e.target as Element)?.closest('button,a'))tone(520,.08)
 ambient()
})

export function Cover({module,editable=false}:{module:string,editable?:boolean}){
 const [rev,bump]=useState(0)
 const [visible,show]=useState(true)
 const [coverErr,setCoverErr]=useState('')
 const url='/cover?module='+encodeURIComponent(module)
 useEffect(()=>{show(true);setCoverErr('')},[module])
 if(!module||module==='未知')return null
 return <>{visible&&<img key={url} className="module-cover" alt={editable?'':module+'的模组封面'} loading="lazy" src={'/api'+url+'&v='+rev} onError={()=>show(false)}/>}
 {editable&&<label className="inline-link">选择模组封面<input hidden type="file" accept="image/jpeg,image/webp,image/png" onChange={async e=>{
 const file=e.target.files?.[0];if(!file)return
 const form=new FormData();form.append('file',file)
 setCoverErr('')
 try{await send(url,'POST',form);bump(rev+1);show(true)}catch(err){setCoverErr(errorText(err))}
 }}/></label>}
 {coverErr&&<Notice onDismiss={()=>setCoverErr('')}>{coverErr}</Notice>}</>
}
export function Appearance(){
 const [v,set]=useState(prefs)
 const [err,setErr]=useState('')
 function change(p:Partial<typeof defaults>){
 const next={...v,...p}
 setErr('')
 try{localStorage.setItem('archive-theme',JSON.stringify(next));set(next);apply(next);ambient();void send('/appearance','PUT',next).catch(e=>setErr(errorText(e)))}catch{setErr('图片过大，请换用较小的背景。')}
 }
 const previews=['#1d241e,#d8b777,#101611','#30221d,#efb283,#180f0d','#21203c,#c9adff,#101023','#152230,#87caff,#070e16','#dfcfb3,#7d4418,#392a21']
 return <div className="caps appearance-page"><PageHeading title="外观设置" details="外观只保存在本机，可随时恢复默认。"/>{err&&<Notice onDismiss={()=>setErr('')}>{err}</Notice>}<div className="appearance-grid">
 <section className="panel appearance-panel">
 <h2>主题配色</h2><p className="muted">选择整套配色，所有页面会一起更新。</p>
 <div className="appearance-themes">{themes.map((t,i)=>{const [page,accent,side]=previews[i].split(',');return <button key={t} type="button" className="appearance-theme" aria-pressed={v.theme===i} onClick={()=>change({theme:i})}>
 <span className="appearance-swatch" style={{background:page,borderColor:accent}}><i style={{background:side}}/><b style={{background:accent}}/></span><span>{t}</span></button>})}</div>
 </section>
 <section className="panel appearance-panel">
 <h2>阅读尺寸</h2><p className="muted">调整字号与整体缩放，适合长时间阅读。</p>
 <div className="appearance-field"><label>字号 <output>{v.size}px</output><input type="range" min="13" max="23" value={v.size} onChange={e=>change({size:+e.target.value})}/></label>
 <label>缩放 <output>{v.zoom}%</output><input type="range" min="75" max="140" step="5" value={v.zoom} onChange={e=>change({zoom:+e.target.value})}/></label></div>
 </section>
 <section className="panel appearance-panel">
 <h2>声音与动效</h2><p className="muted">提示音与环境音乐默认关闭。</p>
 <div className="appearance-toggles">
 <label className="appearance-toggle"><span><strong>页面动效</strong><small>页面切换与内容展开时的轻微动画</small></span><input type="checkbox" role="switch" checked={v.motion} onChange={e=>change({motion:e.target.checked})}/></label>
 <label className="appearance-toggle"><span><strong>操作提示音</strong><small>点击按钮或链接时的短促提示音</small></span><input type="checkbox" role="switch" checked={v.sound} onChange={e=>change({sound:e.target.checked})}/></label>
 <label className="appearance-toggle"><span><strong>环境音乐</strong><small>钟楼氛围音乐，仅在页面可见时播放</small></span><input type="checkbox" role="switch" checked={v.music} onChange={e=>change({music:e.target.checked})}/></label>
 </div>
 </section>
 <section className="panel appearance-panel">
 <h2>背景图片</h2><p className="muted">浅色叠加在页面下方，建议使用深色或低对比图片。</p>
 {v.background&&<div className="appearance-bg"><img src={v.background} alt="当前背景预览"/><div className="actions"><span className="muted">已设置自定义背景</span><button type="button" onClick={()=>change({background:''})}>移除背景</button></div></div>}
 <label className="appearance-upload">更换背景图片<input type="file" accept="image/jpeg,image/png,image/webp" onChange={e=>{const f=e.target.files?.[0];if(!f)return;const reader=new FileReader();reader.onload=()=>change({background:String(reader.result)});reader.readAsDataURL(f);e.target.value=''}}/></label>
 <div className="actions"><button type="button" onClick={()=>change(defaults)}>恢复默认外观</button></div>
 </section>
 </div></div>
}
