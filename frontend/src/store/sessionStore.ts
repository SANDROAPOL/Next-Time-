import { create } from 'zustand'
import { apiRequest, setUnauthorizedHandler, TOKEN_STORAGE_KEY } from '../services/http'
import { desktop } from '../services/runtime'
import type { SessionUser } from '../types/api'

function readStoredToken(): string {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function writeStoredToken(token: string): void {
  try {
    if (token) localStorage.setItem(TOKEN_STORAGE_KEY, token)
    else localStorage.removeItem(TOKEN_STORAGE_KEY)
  } catch {
    // webviews con almacenamiento restringido
  }
}

interface SessionState {
  token: string
  currentUser: SessionUser | null
  initialized: boolean
  loading: boolean
  bootstrap: () => Promise<void>
  login: (email: string, password: string) => Promise<void>
  logout: () => Promise<void>
  clear: () => void
}

export const useSessionStore = create<SessionState>((set, get) => ({
  token: readStoredToken(),
  currentUser: null,
  initialized: false,
  loading: false,

  /** Recupera la sesión guardada (si sigue vigente). */
  bootstrap: async () => {
    if (get().loading) return
    if (!get().token) {
      set({ initialized: true })
      return
    }
    set({ loading: true })
    try {
      const me = await apiRequest<SessionUser>('/me', { suppressToast: true })
      set({ currentUser: me, initialized: true, loading: false })
      void desktop('agent_login', { token: get().token })
    } catch {
      writeStoredToken('')
      set({ token: '', currentUser: null, initialized: true, loading: false })
    }
  },

  login: async (email, password) => {
    const res = await apiRequest<{ token: string; user: SessionUser }>('/login', {
      method: 'POST',
      body: JSON.stringify({ email, password }),
      suppressToast: true,
    })
    writeStoredToken(res.token)
    set({ token: res.token, currentUser: null })
    const me = await apiRequest<SessionUser>('/me', { suppressToast: true })
    set({ currentUser: me, initialized: true })
    // la app de escritorio empieza a registrar la actividad de este usuario
    void desktop('agent_login', { token: res.token })
  },

  logout: async () => {
    try {
      await apiRequest('/logout', { method: 'POST', suppressToast: true })
    } catch {
      // aunque falle la red, se cierra localmente
    }
    // cerrar sesión solo cierra la ventana de consulta: el agente sigue registrando
    get().clear()
  },

  clear: () => {
    writeStoredToken('')
    set({ token: '', currentUser: null, initialized: true })
  },
}))

setUnauthorizedHandler(() => useSessionStore.getState().clear())
