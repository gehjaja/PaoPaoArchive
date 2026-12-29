import {useEffect,useState,useRef} from 'react'
import {Download} from 'lucide-react'
import {errorText} from './model'
import {Dialog,Notice} from './ui'
type Review={pages:{name:string,html:string}[],token:string}

function download(blob: Blob, response: Response, fallback: string) {
  const filename = response.headers.get('Content-Disposition')?.split("UTF-8''").pop()
  const a = document.createElement('a')
  a.download = filename && !filename.includes(';') ? decodeURIComponent(filename) : fallback
  a.href = URL.createObjectURL(blob)
  a.click()
  setTimeout(() => URL.revokeObjectURL(a.href), 30000)
}

// An ordinary download link can save the server's conflict message as a file.
// Keep it on the page and allow the keeper to review the changed projection.
export function PreviewDownload({url, label, refresh}: {url: string, label: string, refresh: () => void}) {
  const pending = useRef<AbortController | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => () => pending.current?.abort(), [])
  async function save() {
    if (pending.current) return
    const control = new AbortController()
    pending.current = control
    setBusy(true)
    setError('')
    try {
      const response = await fetch(url, {signal: control.signal, cache: 'no-store'})
      if (!response.ok) throw Error((await response.json()).detail)
      const blob = await response.blob()
      if (!control.signal.aborted) download(blob, response, label + '.html')
    } catch (reason) {
      if (!control.signal.aborted) setError(errorText(reason))
    } finally {
      pending.current = null
      setBusy(false)
    }
  }
  return <>
    <button type="button" className="button primary" disabled={busy} onClick={save}>
      <Download aria-hidden />{busy ? '正在核对并下载…' : label}
    </button>
    {busy && <button type="button" className="button quiet" onClick={() => pending.current?.abort()}>取消下载</button>}
    {error && <Notice>{error} <button type="button" className="inline-link" onClick={() => {setError(''); refresh()}}>重新预览</button></Notice>}
  </>
}

export function ShareReview({url,label,keeper=false}:{url:string,label:string,keeper?:boolean}){
 const [review,set]=useState<Review>()
 const [index,pick]=useState(0)
 const [busy,wait]=useState(false)
 const [error,fail]=useState('')
 const abort=useRef<AbortController|null>(null)
 useEffect(()=>{
   set(undefined);fail('')
   return ()=>abort.current?.abort()
 },[url])
 const zip=label.includes('ZIP')
 const md=url.endsWith('=md')
 async function load(save=false){
 wait(true);fail('')
 const control=new AbortController()
 abort.current=control
 try{
 const response=await fetch(url+(zip?(save?'&token='+review?.token:'&review=true'):''),{signal:control.signal})
 if(!response.ok)throw Error((await response.json()).detail)
 if(zip&&!save){
 const result:Review=await response.json()
 if(!result.pages.length)throw Error('所选范围没有可导出的成员。')
 set(result);pick(0);return
 }
 const blob=await response.blob()
 if(!zip){
 const html=await blob.text()
 if(!save){set({pages:[{name:label,html}],token:''});return}
 if(html!==review?.pages[0].html)throw Error('内容已变化，请重新预览。')
 }
 if(!control.signal.aborted)download(blob,response,label+(zip?'.zip':md?'.md':'.html'))
 }catch(e){if(!control.signal.aborted)fail(errorText(e))}finally{wait(false)}
 }
 const current=review?.pages[index]
 return <><button type="button" className="button secondary" disabled={busy} onClick={()=>load()}>{busy?'正在生成预览…':'预览 '+label}</button>
 {busy&&<button type="button" className="button quiet" onClick={()=>abort.current?.abort()}>取消处理</button>}
 {error&&!review&&<Notice onDismiss={()=>fail('')}>{error}</Notice>}
 {review&&current&&<Dialog title={keeper?'守密人完整版 · 含未公开资料':'分享前核对'} close={()=>set(undefined)} dismissible={!busy}>
 <section className="share-preview-dialog"><div className="actions share-preview-bar">
 {zip&&<select aria-label="预览成员" value={index} onChange={e=>pick(+e.target.value)}>{review.pages.map((p,i)=><option key={i} value={i}>{p.name}</option>)}</select>}
 <button type="button" className="button primary" disabled={busy} onClick={()=>load(true)}>{busy?'正在下载…':'确认下载 '+label}</button></div>
 {error&&<Notice onDismiss={()=>fail('')}>{error} <button type="button" className="inline-link" disabled={busy} onClick={()=>load()}>重新预览</button></Notice>}
 {/私聊|私信|不公开|密语|暗骰|未公开|密钥|sk-[a-z0-9]{10}/i.test(current.html)&&<Notice tone="info">发现可能的敏感内容，请核对分享对象。</Notice>}
 {md?<pre className="share-preview-pre">{current.html}</pre>:<iframe className="share-preview-frame" title="分享前预览" sandbox="allow-scripts" srcDoc={current.html}/>}</section></Dialog>}</>
}
