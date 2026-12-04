import { AnimatePresence, motion } from 'framer-motion'
import { X } from 'lucide-react'
import { useEffect, useRef, type ReactNode } from 'react'

interface GlassModalProps {
  open: boolean
  title: string
  children: ReactNode
  onClose: () => void
  size?: 'sm' | 'md' | 'lg'
}

export function GlassModal({
  children,
  onClose,
  open,
  size = 'md',
  title,
}: GlassModalProps) {
  const panelRef = useRef<HTMLDivElement>(null)
  // onClose suele llegar como función nueva en cada render: se guarda aparte para que el
  // efecto de abajo NO se repita al escribir (antes robaba el foco en cada tecla)
  const onCloseRef = useRef(onClose)
  onCloseRef.current = onClose

  useEffect(() => {
    if (!open) return
    const previousFocus = document.activeElement
    // foco al primer campo, una sola vez al abrir
    const first = panelRef.current?.querySelector<HTMLElement>(
      '.modal-content input:not([disabled]), .modal-content textarea:not([disabled]), .modal-content select:not([disabled])',
    )
    ;(first ?? panelRef.current)?.focus()
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onCloseRef.current()
    }
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      if (previousFocus instanceof HTMLElement) previousFocus.focus()
    }
  }, [open])

  return (
    <AnimatePresence>
      {open && (
        <motion.div
          animate={{ opacity: 1 }}
          className="modal-backdrop"
          exit={{ opacity: 0 }}
          initial={{ opacity: 0 }}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) onCloseRef.current()
          }}
        >
          <motion.section
            animate={{ opacity: 1, y: 0, scale: 1 }}
            aria-labelledby="glass-modal-title"
            aria-modal="true"
            className={`glass glass-modal glass-modal--${size}`}
            exit={{ opacity: 0, y: 12, scale: 0.98 }}
            initial={{ opacity: 0, y: 12, scale: 0.98 }}
            ref={panelRef}
            role="dialog"
            tabIndex={-1}
            transition={{ duration: 0.2 }}
          >
            <header className="modal-header">
              <h2 id="glass-modal-title">{title}</h2>
              <button
                aria-label="Cerrar diálogo"
                className="icon-button"
                onClick={onClose}
                type="button"
              >
                <X aria-hidden="true" size={18} />
              </button>
            </header>
            <div className="modal-content">{children}</div>
          </motion.section>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
