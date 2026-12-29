import {createServer} from 'node:http'
import {randomBytes, randomUUID, createHmac} from 'node:crypto'
import {execFileSync} from 'node:child_process'
import {mkdirSync, writeFileSync, renameSync} from 'node:fs'
import {join} from 'node:path'

export const name = 'paopao-connector'
export const inject = ['llm', 'webServer']
const valid = s => typeof s === 'string' && s.trim() && s.length <= 512
async function body(req, limit) {
  const chunks = []
  for await (const chunk of req) {
    if ((limit -= chunk.length) < 0) throw Error('size')
    chunks.push(chunk)
  }
  return JSON.parse(Buffer.concat(chunks).toString())
}

export async function infer(llm, input, signal) {
  const {provider, model, system, user} = input
  if (!valid(provider) || !valid(model) || typeof user !== 'string' || typeof system !== 'string') throw Error('invalid')
  const call = await llm.prepareCall({provider, model}, signal)
  if (call.config.provider !== provider || call.config.model !== model) throw Error('route')
  const messages = [{id:randomUUID(), role:'user', source:{kind:'paopao'}, content:[{type:'text', text:user}]}]
  let text = ''
  for await (const chunk of call.stream({...call.config, system, messages, tools:[], signal})) {
    if (chunk.type === 'text-delta') text += chunk.text
    if (chunk.type === 'finish') {
      if (chunk.reason.kind !== 'stop' || !text.trim()) throw Error(JSON.stringify(chunk.reason))
      return {text}
    }
  }
  throw Error('incomplete')
}

export function apply(ctx) {
  let selected, revision = 0
  ctx.effect(() => ctx.webServer.register({kind:'exact', path:'/api/paopao-selection', handler:async (req,res) => {
    try {
      if (req.method !== 'POST' || req.headers['x-paopao'] !== 'selection' ||
          new URL(req.headers.origin).host !== req.headers.host ||
          !['127.0.0.1','::1','::ffff:127.0.0.1'].includes(req.socket.remoteAddress)) throw Error()
      const {provider, model} = await body(req,4096)
      selected = valid(provider) && valid(model) ? {provider,model} : null
      revision++
      res.writeHead(204).end()
    } catch { res.writeHead(403).end() }
  }}), 'paopao: selection receiver')

  const token = randomBytes(32)
  const key = execFileSync(join(process.env.SystemRoot,'System32/WindowsPowerShell/v1.0/powershell.exe'),
    ['-NoProfile','-NonInteractive','-Command',
     'Add-Type -AssemblyName System.Security; [Convert]::ToBase64String([Security.Cryptography.ProtectedData]::Protect([Convert]::FromBase64String([Console]::In.ReadToEnd()),$null,"CurrentUser"))'],
    {windowsHide:true,input:token.toString('base64'),timeout:10000}).toString().trim()
  const server = createServer(async (req,res) => {
    const send = data => res.writeHead(200,{'Content-Type':'application/json'}).end(JSON.stringify(data))
    if (req.headers.origin || req.headers.authorization !== 'Bearer '+createHmac('sha256',token).update('client').digest('hex') || req.method !== 'POST')
      return res.writeHead(403).end()
    try {
      const data = await body(req, 4*1024*1024)
      if (req.url === '/sync') {
        const previous = revision
        for (let i = 0; i < 32 && revision === previous; i++) await new Promise(resolve => setTimeout(resolve, 100))
        return send(selected && revision !== previous ? selected : {error:'请在 DSH NEXT 打开聊天并选择可用模型，稍后重新同步。'})
      }
      if (req.url === '/status') return send({ok:true, signature:createHmac('sha256',token).update('status:'+data.nonce).digest('hex')})
      if (req.url !== '/infer') return res.writeHead(404).end()
      const controller = new AbortController()
      res.once('close',()=>controller.abort())
      send(await infer(ctx.llm,data,AbortSignal.any([controller.signal,AbortSignal.timeout(180000)])))
    } catch (err) {
      send({error:/quota|credit|balance|429|402|limit.exceeded|额度|余额/i.test(String(err))
        ? 'DSH 渠道额度不足或限流，请检查额度后重试。'
        : 'DSH 渠道无法独立推理或模型不可用，请检查登录、网络和模型后重试。'})
    }
  })
  server.listen(0,'127.0.0.1',()=>{
    const dir=join(process.env.LOCALAPPDATA,'PaoPaoArchive')
    mkdirSync(dir,{recursive:true})
    const file=join(dir,'dsh-connector.json')
    const port=server.address().port
    writeFileSync(file+'.tmp',JSON.stringify({port,key,proof:createHmac('sha256',token).update(String(port)).digest('hex')}))
    renameSync(file+'.tmp',file)
  })
  ctx.effect(()=>()=>{server.close();server.closeAllConnections()},'paopao: loopback')
}
