import { useCallback, useEffect, useRef, useState } from 'react'

export interface Resource<T> {
  data: T | undefined
  error: Error | undefined
  loading: boolean
  reload: () => void
  setData: (fn: (prev: T | undefined) => T | undefined) => void
}

/** Fetch data on mount and whenever `key` changes. Keeps old data visible while reloading. */
export function useResource<T>(fetcher: (signal: AbortSignal) => Promise<T>, key: string): Resource<T> {
  const [data, setDataState] = useState<T>()
  const [error, setError] = useState<Error>()
  const [loading, setLoading] = useState(true)
  const [tick, setTick] = useState(0)
  const fetcherRef = useRef(fetcher)
  fetcherRef.current = fetcher

  useEffect(() => {
    const ctrl = new AbortController()
    setLoading(true)
    setError(undefined)
    fetcherRef
      .current(ctrl.signal)
      .then((d) => {
        if (!ctrl.signal.aborted) setDataState(d)
      })
      .catch((e: Error) => {
        if (!ctrl.signal.aborted && e.name !== 'AbortError') setError(e)
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false)
      })
    return () => ctrl.abort()
  }, [key, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  const setData = useCallback((fn: (prev: T | undefined) => T | undefined) => setDataState((p) => fn(p)), [])
  return { data, error, loading, reload, setData }
}
