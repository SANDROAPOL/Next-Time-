import { AnimatePresence, motion } from 'framer-motion'
import { AlertCircle, CheckCircle2, Info, X } from 'lucide-react'
import { useEffect } from 'react'
import { useToastStore, type ToastKind } from '../../store/toastStore'

const toastIcons: Record<ToastKind, typeof Info> = {
  error: AlertCircle,
  info: Info,
  success: CheckCircle2,
}

export function ToastViewport() {
  const toasts = useToastStore((state) => state.toasts)
  const removeToast = useToastStore((state) => state.removeToast)

  useEffect(() => {
    const timers = toasts.map((toast) =>
      window.setTimeout(() => removeToast(toast.id), 5000),
    )
    return () => timers.forEach(window.clearTimeout)
  }, [removeToast, toasts])

  return (
    <div aria-live="polite" className="toast-viewport" role="status">
      <AnimatePresence initial={false}>
        {toasts.map((toast) => {
          const Icon = toastIcons[toast.kind]
          return (
            <motion.div
              animate={{ opacity: 1, x: 0 }}
              className={`glass toast toast--${toast.kind}`}
              exit={{ opacity: 0, x: 24 }}
              initial={{ opacity: 0, x: 24 }}
              key={toast.id}
              layout
            >
              <Icon aria-hidden="true" size={18} />
              <div>
                <strong>{toast.title}</strong>
                {toast.message && <p>{toast.message}</p>}
              </div>
              <button
                aria-label="Descartar notificación"
                className="icon-button toast-close"
                onClick={() => removeToast(toast.id)}
                type="button"
              >
                <X aria-hidden="true" size={16} />
              </button>
            </motion.div>
          )
        })}
      </AnimatePresence>
    </div>
  )
}
