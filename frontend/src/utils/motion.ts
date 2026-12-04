import { isLiteMode } from '../services/runtime'

/** ¿Se puede animar? No en escritorio remoto ni con "reducir movimiento" de Windows. */
export function canAnimate(): boolean {
  if (isLiteMode) return false
  if (typeof window === 'undefined' || !window.matchMedia) return true
  return !window.matchMedia('(prefers-reduced-motion: reduce)').matches
}
