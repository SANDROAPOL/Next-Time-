import { CheckCircle2, Clock3, Plus, RefreshCw } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { fetchDay } from '../../services/timetrackerApi'
import { todayIso } from '../../utils/formatTime'

export function QuickActionRail() {
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const [pendingAlerts, setPendingAlerts] = useState(0)

  useEffect(() => {
    let active = true
    fetchDay(todayIso())
      .then((res) => {
        if (active) {
          setPendingAlerts((res.dead_times?.length || 0) + (res.totals?.unclassified || 0))
        }
      })
      .catch(() => {
        // sin conexión o sesión
      })

    const onSummary = (ev: Event) => {
      const detail = (ev as CustomEvent<{ pendingAlerts?: number }>).detail
      if (detail && typeof detail.pendingAlerts === 'number') {
        setPendingAlerts(detail.pendingAlerts)
      }
    }
    window.addEventListener('nt-day-summary', onSummary)
    return () => {
      active = false
      window.removeEventListener('nt-day-summary', onSummary)
    }
  }, [])

  const dispatchOnWorkspace = (eventName: string) => {
    if (pathname !== '/') {
      navigate('/')
      window.setTimeout(() => window.dispatchEvent(new Event(eventName)), 80)
    } else {
      window.dispatchEvent(new Event(eventName))
    }
  }

  return (
    <aside aria-label="Acciones rápidas" className="fl-rail">
      <button
        aria-label="Nuevo bloque manual"
        className="fl-rail-btn fl-rail-btn--primary"
        onClick={() => dispatchOnWorkspace('nt-open-manual')}
        title="Nuevo bloque manual"
        type="button"
      >
        <Plus aria-hidden="true" size={18} />
      </button>

      <button
        aria-label="Tiempos pendientes por revisar"
        className="fl-rail-btn"
        onClick={() => dispatchOnWorkspace('nt-focus-pending')}
        title={
          pendingAlerts > 0
            ? `${pendingAlerts} tiempos pendientes o inactivos`
            : 'Revisar tiempos del día'
        }
        type="button"
      >
        <Clock3 aria-hidden="true" size={18} />
        {pendingAlerts > 0 && (
          <span className="fl-rail-badge tnum">{pendingAlerts > 9 ? '9+' : pendingAlerts}</span>
        )}
      </button>

      <button
        aria-label="Cerrar corte del día"
        className="fl-rail-btn"
        onClick={() => dispatchOnWorkspace('nt-open-cut')}
        title="Cerrar corte del día"
        type="button"
      >
        <CheckCircle2 aria-hidden="true" size={18} />
      </button>

      <button
        aria-label="Actualizar datos"
        className="fl-rail-btn"
        onClick={() => window.dispatchEvent(new Event('nt-day-changed'))}
        title="Actualizar"
        type="button"
      >
        <RefreshCw aria-hidden="true" size={17} />
      </button>
    </aside>
  )
}
