import { WifiOff } from 'lucide-react'
import { useEffect } from 'react'
import { apiRequest } from '../services/http'
import { isDesktop } from '../services/runtime'
import { useConnectionStore } from '../store/connectionStore'

/** Aviso fijo cuando no hay conexión con la base: el registro no se detiene. */
export function OfflineBanner() {
  const offline = useConnectionStore((s) => s.offline)

  useEffect(() => {
    if (!offline) return
    // se reintenta solo cada 5 s
    const t = window.setInterval(() => {
      void apiRequest('/me', { suppressToast: true }).catch(() => undefined)
    }, 5000)
    return () => window.clearInterval(t)
  }, [offline])

  if (!offline) return null
  return (
    <div className="offline-banner" role="status">
      <WifiOff aria-hidden="true" size={17} />
      <span>
        <strong>Sin conexión con la base de datos.</strong>{' '}
        {isDesktop
          ? 'Tu tiempo se sigue registrando en este equipo (cifrado) y se subirá solo al volver la conexión.'
          : 'Reintentando…'}
      </span>
    </div>
  )
}
