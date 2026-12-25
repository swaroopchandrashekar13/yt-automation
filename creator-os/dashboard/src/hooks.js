import { useCallback, useEffect, useState } from 'react'
import { api } from './api'

// Fetch a resource, optionally re-polling every `ms` milliseconds. Polling rests while the
// tab is hidden and catches up as soon as it is shown again.
export function useApi(path, ms = 0) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const load = useCallback(() => {
    if (!path) return
    api.get(path).then((d) => { setData(d); setError(null) }).catch(setError)
  }, [path])
  useEffect(() => {
    load()
    if (!ms) return
    const tick = () => { if (!document.hidden) load() }
    const id = setInterval(tick, ms)
    document.addEventListener('visibilitychange', tick)
    return () => { clearInterval(id); document.removeEventListener('visibilitychange', tick) }
  }, [load, ms])
  return { data, error, reload: load }
}
