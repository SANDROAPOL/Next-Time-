import { create } from 'zustand'
import { apiRequest } from '../services/http'
import type { DemoUser } from '../types/api'

const STORAGE_KEY = 'tempo-user-token'

function readStoredToken(): string {
  try {
    return localStorage.getItem(STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function writeStoredToken(token: string): void {
  try {
    if (token) localStorage.setItem(STORAGE_KEY, token)
    else localStorage.removeItem(STORAGE_KEY)
  } catch {
    // ignore storage failures in restricted webviews
  }
}

interface SessionState {
  users: DemoUser[]
  token: string
  currentUser: DemoUser | null
  initialized: boolean
  loading: boolean
  bootstrap: () => Promise<void>
  setToken: (token: string) => void
}

export const useSessionStore = create<SessionState>((set, get) => ({
  users: [],
  token: readStoredToken(),
  currentUser: null,
  initialized: false,
  loading: false,

  bootstrap: async () => {
    if (get().loading) return
    set({ loading: true })
    try {
      const users = await apiRequest<DemoUser[]>('/demo/users', { suppressToast: true })
      const stored = get().token
      const matched =
        users.find((u) => u.token === stored) ||
        users.find((u) => u.role === 'contador') ||
        users[0] ||
        null
      const nextToken = matched?.token || ''
      writeStoredToken(nextToken)
      set({
        users,
        token: nextToken,
        currentUser: matched,
        initialized: true,
        loading: false,
      })
    } catch {
      set({ initialized: true, loading: false })
    }
  },

  setToken: (token: string) => {
    const matched = get().users.find((u) => u.token === token) || null
    writeStoredToken(token)
    set({ token, currentUser: matched })
  },
}))
