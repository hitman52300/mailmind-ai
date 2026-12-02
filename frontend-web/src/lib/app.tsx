import { createContext, useContext } from 'react'
import type { Status } from '../api/types'
import { serverDay } from './format'

export interface AppState {
  status: Status | undefined
  refreshStatus: () => void
  signOut: () => void
}

export const AppCtx = createContext<AppState>({ status: undefined, refreshStatus: () => {}, signOut: () => {} })

export function useApp() {
  const ctx = useContext(AppCtx)
  return { ...ctx, tz: ctx.status?.timezone, today: serverDay(ctx.status?.now) }
}
