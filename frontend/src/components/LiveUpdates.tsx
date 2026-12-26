import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { api } from '../api/client'

type LiveState = { connected: boolean; lastEventAt?: Date }
const LiveContext = createContext<LiveState>({ connected: false })

export function LiveUpdatesProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient()
  const [state, setState] = useState<LiveState>({ connected: false })

  useEffect(() => {
    const source = new EventSource(`${api.baseUrl}/events`)
    let fallbackTimer: number | undefined
    const stopPolling = () => {
      if (fallbackTimer !== undefined) window.clearInterval(fallbackTimer)
      fallbackTimer = undefined
    }
    const startPolling = () => {
      if (fallbackTimer !== undefined) return
      fallbackTimer = window.setInterval(() => void queryClient.invalidateQueries(), 5_000)
    }
    source.onopen = () => {
      stopPolling()
      setState((current) => ({ ...current, connected: true }))
    }
    const handleUpdate = () => {
      setState({ connected: true, lastEventAt: new Date() })
      void queryClient.invalidateQueries()
    }
    source.addEventListener('update', handleUpdate)
    source.onerror = () => {
      startPolling()
      setState((current) => ({ ...current, connected: false }))
    }
    return () => {
      stopPolling()
      source.removeEventListener('update', handleUpdate)
      source.close()
    }
  }, [queryClient])

  const value = useMemo(() => state, [state])
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>
}

export const useLiveUpdates = () => useContext(LiveContext)
