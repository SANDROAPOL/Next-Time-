import { create } from 'zustand'

/** ¿La app puede hablar con la base de datos? (Supabase caído o sin internet) */
interface ConnectionState {
  offline: boolean
  setOffline: (offline: boolean) => void
}

export const useConnectionStore = create<ConnectionState>((set, get) => ({
  offline: false,
  setOffline: (offline) => {
    if (get().offline !== offline) set({ offline })
  },
}))
