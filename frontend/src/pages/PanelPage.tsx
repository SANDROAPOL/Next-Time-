import { AlertTriangle, ExternalLink, Pause, Play } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { BrandMark } from '../components/brand/BrandMark'
import { MeetingButton } from '../components/MeetingButton'
import { fetchDay } from '../services/timetrackerApi'
import { desktop, onDesktopEvent } from '../services/runtime'
import { useSessionStore } from '../store/sessionStore'
import type { DaySummaryResponse } from '../types/api'
import { formatHM, todayIso } from '../utils/formatTime'

interface AgentStatus {
  tracking: boolean
  paused: boolean
  idle: boolean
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
  const top = (day?.blocks ?? [])
    .filter((b) => b.status !== 'discarded')
    .sort((a, b) => b.total_seconds - a.total_seconds)
    .slice(0, 4)
  const max = Math.max(1, ...top.map((b) => b.total_seconds))

  const state = !status ? null : status.paused ? 'Pausado' : status.idle ? 'Fuera de la computadora' : status.tracking ? 'Registrando' : 'Esperando actividad'

  return (
    <div className="panel-shell">
      <header className="panel-head">
        <BrandMark size={30} />
        <div className="panel-who">
          <strong>{user?.name}</strong>
          {state && (
            <small className={`panel-state panel-state--${status?.paused ? 'paused' : status?.idle ? 'idle' : 'live'}`}>
              <span aria-hidden="true" /> {state}
            </small>
          )}
        </div>
        <button className="icon-button" onClick={() => void desktop('open_main')} title="Abrir Next Time completo" type="button">
          <ExternalLink size={17} />
        </button>
      </header>

      {status?.app && !status.paused && (
        <div className="panel-now" title={status.title || ''}>
          <span>{status.app}</span>
          <small>{status.title}</small>
        </div>
      )}

      <div className="panel-total">
        <span>Hoy</span>
        <strong>{formatHM(totals?.tracked ?? 0)}</strong>
        <small>
          {formatHM(totals?.confirmed ?? 0)} confirmadas · {formatHM(totals?.unclassified ?? 0)} sin cliente
        </small>
      </div>

      {top.length > 0 && (
        <ul className="panel-clients">
          {top.map((b) => (
            <li key={b.id}>
              <div>
                <span>{b.client_name || 'Sin cliente'}</span>
                <small>{formatHM(b.total_seconds)}</small>
              </div>
              <div className="site-bar">
                <span style={{ width: `${(b.total_seconds / max) * 100}%` }} />
              </div>
            </li>
          ))}
        </ul>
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
          onClick={async () => {
            await desktop('agent_pause', { paused: !status?.paused })
            void refresh()
          }}
          type="button"
        >
          {status?.paused ? <Play size={15} /> : <Pause size={15} />}
          <span>{status?.paused ? 'Reanudar' : 'Pausar'}</span>
        </button>
      </footer>
    </div>
  )
}
