import { create } from 'zustand'

interface TourState {
  open: boolean
  start: () => void
  close: () => void
}

/** Recorrido de bienvenida: se abre solo la primera vez o desde Ajustes. */
export const useTourStore = create<TourState>()((set) => ({
  open: false,
  start: () => set({ open: true }),
  close: () => set({ open: false }),
}))
