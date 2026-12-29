window.__ModuleLoader__.load({
  id: 'dsh-paopao-connector',
  factory: () => ({
    name: 'paopao-connector',
    inject: ['sessions', 'modelDirectories'],
    apply(ctx) {
      let busy = false
      async function publish() {
        if (busy) return
        busy = true
        try {
          const active = () => Object.values(ctx.sessions.list.getSnapshot().byId)
            .find(row => row.retainedBy.mainView > 0)?.id
          const id = active()
          const state = id && ctx.modelDirectories.directoryFor(id).store.getSnapshot()
          const current = state && !state.pending && state.routable !== false && state.current
          await fetch('/api/paopao-selection', {
            method: 'POST', headers: {'Content-Type':'application/json','X-PaoPao':'selection'},
            body: JSON.stringify(current ? {provider:current.provider, model:current.model} : {})
          })
        } catch { /* A session can disappear during navigation. */ }
        finally { busy = false }
      }
      ctx.effect(() => {
        const timer = setInterval(publish, 750)
        publish()
        return () => clearInterval(timer)
      }, 'paopao: selection')
    }
  })
})
