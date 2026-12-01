import { createContext, useContext } from 'react'
import type { Session } from '../api/generated'

/** Who and what the dashboard covers; loaded once by App, again after a settings change. */
export const SessionContext = createContext<Session | null>(null)

export function useSession(): Session | null {
  return useContext(SessionContext)
}
