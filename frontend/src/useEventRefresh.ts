import { useEffect, useRef, useState } from 'react'
import { API } from './api'

type Connection = 'connecting' | 'live' | 'reconnecting'

export function useEventRefresh(path: string | null, after: number, refresh: (signal: AbortSignal) => void) {
  const [connection, setConnection] = useState<Connection>('connecting')
  const latest = useRef({ after, refresh })
  latest.current = { after, refresh }

  useEffect(() => {
    if (!path) return
    setConnection('connecting')
    const source = new EventSource(`${API}${path}?after=${latest.current.after}`)
    const controller = new AbortController()
    let timer: number | undefined
    const schedule = () => {
      window.clearTimeout(timer)
      timer = window.setTimeout(() => latest.current.refresh(controller.signal), 80)
    }
    source.onopen = () => setConnection('live')
    source.onmessage = (event) => {
      if (Number(event.lastEventId) > latest.current.after) schedule()
    }
    source.onerror = () => {
      setConnection('reconnecting')
      schedule()
    }
    return () => {
      source.close()
      controller.abort()
      window.clearTimeout(timer)
    }
  }, [path])

  return connection
}
