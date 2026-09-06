import { useRef, useEffect, useCallback } from 'react'
import api from '../services/api'

export default function usePolling({
  endpoint,
  method = 'GET',
  interval = 5000,
  enabled = true,
  onUpdate,
  onComplete,
  onError,
  stopCondition,
}) {
  const timerRef = useRef(null)
  const sessionRef = useRef(0)
  const stoppedRef = useRef(false)

  const stop = useCallback(() => {
    stoppedRef.current = true
    if (timerRef.current) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }, [])

  useEffect(() => {
    if (!enabled || !endpoint) {
      stop()
      return
    }

    stoppedRef.current = false
    sessionRef.current += 1
    const sessionId = sessionRef.current

    const poll = async () => {
      if (stoppedRef.current || sessionId !== sessionRef.current) return

      try {
        const response = await api({ method, url: endpoint })
        if (stoppedRef.current || sessionId !== sessionRef.current) return

        onUpdate?.(response.data)

        const shouldStop = stopCondition?.(response.data)
        if (shouldStop) {
          onComplete?.(response.data)
          return
        }
      } catch (error) {
        if (stoppedRef.current || sessionId !== sessionRef.current) return
        if (error.response?.status === 404) {
          onComplete?.(null)
          return
        }
        onError?.(error)
      }

      if (!stoppedRef.current && sessionId === sessionRef.current) {
        timerRef.current = setTimeout(poll, interval)
      }
    }

    poll()

    return () => {
      stoppedRef.current = true
      if (timerRef.current) {
        clearTimeout(timerRef.current)
      }
    }
  }, [endpoint, method, interval, enabled])

  useEffect(() => {
    return () => {
      if (timerRef.current) {
        clearTimeout(timerRef.current)
      }
    }
  }, [])

  return { stop }
}
