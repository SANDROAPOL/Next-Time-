import { AlertTriangle, ExternalLink, Plus } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { inkFor } from '../utils/ledgerColors'
import { CountUp } from '../components/motion/CountUp'
import { BrandMark } from '../components/brand/BrandMark'
import { MeetingButton } from '../components/MeetingButton'
import { fetchDay } from '../services/timetrackerApi'
import { desktop, onDesktopEvent } from '../services/runtime'
import { useSessionStore } from '../store/sessionStore'
import type { DaySummaryResponse } from '../types/api'
import { formatHM, todayIso } from '../utils/formatTime'

interface AgentStatus {
  tracking: boolean
  idle: boolean
  online: boolean
  queued: number
  app: string | null
  title: string | null
}

/** Ventana compacta junto al reloj: qué se está registrando y cómo va el día. */
export function PanelPage() {
  const user = useSessionStore((s) => s.currentUser)
  const [day, setDay] = useState<DaySummaryResponse | null>(null)
  const [status, setStatus] = useState<AgentStatus | null>(null)

  const refresh = useCallback(async () => {
    try {
      setDay(await fetchDay(todayIso()))
    } catch {
      setDay(null)
    }
    setStatus((await desktop<AgentStatus>('agent_status')) ?? null)
  }, [])

  useEffect(() => {
    void refresh()
    const t = window.setInterval(refresh, 10_000)
    let stop: (() => void) | undefined
    void onDesktopEvent('agent-status', (s: AgentStatus) => setStatus(s)).then((u) => (stop = u))
    return () => {
      window.clearInterval(t)
      stop?.()
    }
  }, [refresh])

  const totals = day?.totals
  const pendingDead = day?.dead_times.length ?? 0
  // tiempo de hoy por cliente (sumando todos sus procesos)
  const byClient = new Map<string, { seconds: number; id: number | null }>()
  for (const b of day?.blocks ?? []) {
    if (b.status === 'discarded') continue
    const k = b.client_name || 'Sin cliente'
    const cur = byClient.get(k)
    byClient.set(k, { seconds: (cur?.seconds || 0) + b.total_seconds, id: b.client_id })
  }
  const top = Array.from(byClient.entries())
    .map(([name, v]) => ({ name, seconds: v.seconds, id: v.id }))
    .sort((a, b) => b.seconds - a.seconds)
    .slice(0, 4)
  const max = Math.max(1, ...top.map((b) => b.seconds))

  const state = !status ? null : status.idle ? 'Fuera de la computadora' : status.tracking ? 'Registrando' : 'Esperando actividad'

  return (
    <div className="panel-shell">
      <header className="panel-head">
        <BrandMark size={30} />
        <div className="panel-who">
          <strong>{user?.name}</strong>
          {state && (
            <small className={`panel-state panel-state--${status?.idle ? 'idle' : 'live'}`}>
              <span aria-hidden="true" /> {state}
            </small>
          )}
        </div>
        <button className="icon-button" onClick={() => void desktop('open_main')} title="Abrir Next Time completo" type="button">
          <ExternalLink size={17} />
        </button>
      </header>

      {status?.app && (
        <div className="panel-now" title={status.title || ''}>
          <span>{status.app}</span>
          <small>{status.title}</small>
        </div>
      )}

      <div className="panel-total">
        <span>Hoy</span>
        <strong>
          <CountUp format={formatHM} value={totals?.tracked ?? 0} />
        </strong>
        <small>
          {formatHM(totals?.confirmed ?? 0)} confirmadas · {formatHM(totals?.unclassified ?? 0)} sin cliente
        </small>
      </div>

      {top.length > 0 && (
        <ul className="panel-clients">
          {top.map((b) => (
            <li key={b.name}>
              <div>
                <span>{b.name}</span>
                <small>{formatHM(b.seconds)}</small>
              </div>
              <div className="site-bar">
                <span style={{ width: `${(b.seconds / max) * 100}%`, background: inkFor(b.id) }} />
              </div>
            </li>
          ))}
        </ul>
      )}

      {status && !status.online && (
        <div className="panel-offline">
          Sin conexión: {status.queued} registro(s) guardados en este equipo; se subirán solos.
        </div>
      )}

      {pendingDead > 0 && (
        <button className="panel-alert" onClick={() => void desktop('open_main')} type="button">
          <AlertTriangle size={15} /> {pendingDead} tiempo(s) sin justificar en tu día
        </button>
      )}

      <footer className="panel-actions">
        <MeetingButton compact onSaved={refresh} />
        <button
          className="glass-button glass-button--ghost glass-button--sm"
          onClick={() => void desktop('open_main')}
          title="Agregar una actividad manual en tu día"
          type="button"
        >
          <Plus size={15} />
          <span>Actividad manual</span>
        </button>
      </footer>
    </div>
  )
}
