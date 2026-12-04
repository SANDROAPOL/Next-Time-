import { useEffect, useRef, useState } from 'react'
import { canAnimate } from '../../utils/motion'

interface Props {
  /** Valor final (segundos, conteo, etc.). */
  value: number
  /** Cómo se escribe el número: p. ej. formatClockHM. */
  format?: (n: number) => string
  /** Duración en ms. */
  duration?: number
}

const easeOut = (t: number) => 1 - Math.pow(1 - t, 3)

/**
 * Cifra que "corre" hasta su valor, como una sumadora. Cuando el valor cambia (tiempo real),
 * avanza desde el anterior. Sin animación en RDP o con movimiento reducido.
 */
export function CountUp({ value, format = (n) => String(Math.round(n)), duration = 900 }: Props) {
  const [shown, setShown] = useState(() => (canAnimate() ? 0 : value))
  const from = useRef(shown)

  useEffect(() => {
    if (!canAnimate()) {
      setShown(value)
      return
    }
    const start = performance.now()
    const a = from.current
    let raf = 0
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / duration)
      const v = a + (value - a) * easeOut(t)
      setShown(v)
      if (t < 1) raf = requestAnimationFrame(tick)
      else from.current = value
    }
    raf = requestAnimationFrame(tick)
    return () => {
      cancelAnimationFrame(raf)
      from.current = value
    }
  }, [value, duration])

  return <>{format(shown)}</>
}
