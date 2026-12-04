import { AnimatePresence, motion } from 'framer-motion'
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { markTourDone } from '../../services/timetrackerApi'
import { useSessionStore } from '../../store/sessionStore'
import { useTourStore } from '../../store/tourStore'
import { canAnimate } from '../../utils/motion'
import { stepsFor, tourKey } from './tourSteps'

const CARD_W = 344
const GAP = 14
const PAD = 8

interface Box {
  top: number
  left: number
  width: number
  height: number
}

/** Espera a que el elemento exista (la pantalla puede estar cargando); máximo ~1.5 s. */
function useTarget(selector: string | undefined, stepIndex: number): Box | null {
  const [box, setBox] = useState<Box | null>(null)

  useLayoutEffect(() => {
    setBox(null)
    if (!selector) return
    let cancelled = false
    let tries = 0
    let el: Element | null = null

    const measure = () => {
      if (!el || cancelled) return
      const r = el.getBoundingClientRect()
      setBox({ top: r.top - PAD, left: r.left - PAD, width: r.width + PAD * 2, height: r.height + PAD * 2 })
    }
    const find = () => {
      if (cancelled) return
      el = document.querySelector(selector)
      if (el) {
        el.scrollIntoView({ block: 'center', behavior: canAnimate() ? 'smooth' : 'auto' })
        window.setTimeout(measure, canAnimate() ? 380 : 0)
        return
      }
      if (++tries < 15) window.setTimeout(find, 100)
    }
    find()
    window.addEventListener('resize', measure)
    window.addEventListener('scroll', measure, true)
    return () => {
      cancelled = true
      window.removeEventListener('resize', measure)
      window.removeEventListener('scroll', measure, true)
    }
  }, [selector, stepIndex])

  return box
}

/** Tarjeta junto al elemento: debajo si cabe, si no arriba, si no a un lado; siempre dentro de la ventana. */
function placeCard(box: Box | null, cardH: number): { top: number; left: number } {
  const vw = window.innerWidth
  const vh = window.innerHeight
  const w = Math.min(CARD_W, vw - 24)
  if (!box) return { top: Math.max(24, (vh - cardH) / 2), left: (vw - w) / 2 }
  const clampX = (x: number) => Math.min(Math.max(12, x), vw - w - 12)
  const clampY = (y: number) => Math.min(Math.max(12, y), vh - cardH - 12)
  if (box.top + box.height + GAP + cardH < vh) return { top: box.top + box.height + GAP, left: clampX(box.left) }
  if (box.top - GAP - cardH > 0) return { top: box.top - GAP - cardH, left: clampX(box.left) }
  if (box.left + box.width + GAP + w < vw) return { top: clampY(box.top), left: box.left + box.width + GAP }
  return { top: clampY(box.top), left: clampX(box.left - GAP - w) }
}

export function OnboardingTour() {
  const user = useSessionStore((s) => s.currentUser)
  const open = useTourStore((s) => s.open)
  const close = useTourStore((s) => s.close)
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const [index, setIndex] = useState(0)
  const [cardH, setCardH] = useState(220)
  const cardRef = useRef<HTMLDivElement>(null)
  const primaryRef = useRef<HTMLButtonElement>(null)
  const animate = canAnimate()

  const steps = useMemo(() => (user ? stepsFor(user) : []), [user])
  const step = steps[index]
  const box = useTarget(open ? step?.target : undefined, index)

  // cada vez que se abre empieza desde el primer paso
  useEffect(() => {
    if (open) setIndex(0)
  }, [open])

  // lleva a la pantalla de cada paso
  useEffect(() => {
    if (open && step?.route && step.route !== pathname) navigate(step.route)
  }, [open, step, pathname, navigate])

  useLayoutEffect(() => {
    if (cardRef.current) setCardH(cardRef.current.offsetHeight)
  }, [index, open, box])

  useEffect(() => {
    if (open) primaryRef.current?.focus()
  }, [open, index])

  const finish = useCallback(() => {
    close()
    if (!user) return
    const done = tourKey(user.role)
    useSessionStore.setState((s) => (s.currentUser ? { currentUser: { ...s.currentUser, tour_done: done } } : {}))
    void markTourDone(done).catch(() => undefined) // sin conexión: se vuelve a mostrar la próxima vez
    navigate('/')
  }, [close, navigate, user])

  const next = useCallback(() => {
    if (index >= steps.length - 1) finish()
    else setIndex((i) => i + 1)
  }, [finish, index, steps.length])
  const back = useCallback(() => setIndex((i) => Math.max(0, i - 1)), [])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') finish()
      else if (e.key === 'ArrowRight') next()
      else if (e.key === 'ArrowLeft') back()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, finish, next, back])

  if (!open || !step) return null
  const pos = placeCard(box, cardH)
  const last = index === steps.length - 1
  const spring = animate ? { type: 'spring' as const, stiffness: 380, damping: 34 } : { duration: 0 }

  return (
    <div className="tour-layer">
      {box ? (
        <motion.div
          aria-hidden="true"
          animate={{ top: box.top, left: box.left, width: box.width, height: box.height }}
          className="tour-spotlight"
          initial={false}
          transition={spring}
        />
      ) : (
        <div aria-hidden="true" className="tour-dim" />
      )}

      <AnimatePresence mode="wait">
        <motion.div
          animate={{ opacity: 1, y: 0, top: pos.top, left: pos.left }}
          aria-describedby="tour-body"
          aria-labelledby="tour-title"
          aria-modal="true"
          className="tour-card"
          exit={animate ? { opacity: 0, y: 6 } : undefined}
          initial={animate ? { opacity: 0, y: 8, top: pos.top, left: pos.left } : false}
          key={index}
          ref={cardRef}
          role="dialog"
          transition={spring}
        >
          <p className="tour-count">
            Paso {index + 1} de {steps.length}
          </p>
          <h3 id="tour-title">{step.title}</h3>
          <p id="tour-body">{step.body}</p>
          <div aria-hidden="true" className="tour-progress">
            <span style={{ width: `${((index + 1) / steps.length) * 100}%` }} />
          </div>
          <div className="tour-actions">
            {!last && (
              <button className="tour-skip" onClick={finish} type="button">
                Saltar recorrido
              </button>
            )}
            <span className="tour-spacer" />
            {index > 0 && (
              <button className="glass-button glass-button--sm" onClick={back} type="button">
                Atrás
              </button>
            )}
            <button className="glass-button glass-button--sm glass-button--primary" onClick={next} ref={primaryRef} type="button">
              {last ? 'Empezar a trabajar' : 'Siguiente'}
            </button>
          </div>
        </motion.div>
      </AnimatePresence>
    </div>
  )
}
