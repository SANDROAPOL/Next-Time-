import { Cell, Pie, PieChart, ResponsiveContainer } from 'recharts'
import { buildSlices } from '../components/ledger/DayDonut'
import { canAnimate } from '../utils/motion'
import { AlertTriangle, ExternalLink, Plus } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { CountUp } from '../components/motion/CountUp'
import { BrandMark } from '../components/brand/BrandMark'
import { MeetingButton } from '../components/MeetingButton'
import { fetchDay } from '../services/timetrackerApi'
import { desktop, onDesktopEvent } from '../services/runtime'
import { useSessionStore } from '../store/sessionStore'
import type { DaySummaryResponse } from '../types/api'
import { formatClockHM, formatHM, todayIso } from '../utils/formatTime'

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
  // reparto de hoy por cliente para la gráfica de pastel (máximo 5 y "Otros")
  const all = buildSlices(day?.blocks ?? [], 'client')
  const slices =
    all.length > 5
      ? [
          ...all.slice(0, 4),
          {
            key: 'otros',
            name: 'Otros',
            seconds: all.slice(4).reduce((a, x) => a + x.seconds, 0),
            color: '#B6C5B4',
            pct: all.slice(4).reduce((a, x) => a + x.pct, 0),
          },
        ]
      : all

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

      <section className="panel-pie" aria-label="Tu día por cliente">
        <div className="panel-pie-chart">
          {slices.length > 0 ? (
            <ResponsiveContainer>
              <PieChart>
                <Pie
                  animationDuration={800}
                  data={slices}
                  dataKey="seconds"
                  endAngle={-270}
                  innerRadius="66%"
                  isAnimationActive={canAnimate()}
                  nameKey="name"
                  outerRadius="100%"
                  paddingAngle={slices.length > 1 ? 2 : 0}
                  startAngle={90}
                  stroke="var(--sheet)"
                  strokeWidth={2}
                >
                  {slices.map((x) => (
                    <Cell fill={x.color} key={x.key} />
                  ))}
                </Pie>
              </PieChart>
            </ResponsiveContainer>
          ) : (
            <span className="panel-pie-empty" />
          )}
          <div className="panel-pie-center">
            <small>Hoy</small>
            <strong>
              <CountUp format={formatClockHM} value={totals?.tracked ?? 0} />
            </strong>
          </div>
        </div>

        {slices.length > 0 ? (
          <ul className="panel-pie-legend">
            {slices.map((x) => (
              <li key={x.key}>
                <i className="ledger-swatch" style={{ background: x.color }} />
                <span>{x.name}</span>
                <b>{formatClockHM(x.seconds)}</b>
                <em>{x.pct}%</em>
              </li>
            ))}
          </ul>
        ) : (
          <p className="panel-pie-note">Aún no hay actividad hoy. En cuanto trabajes, aquí verás tu día por cliente.</p>
        )}

        <p className="panel-pie-foot">
          {formatHM(totals?.confirmed ?? 0)} confirmadas · {formatHM(totals?.unclassified ?? 0)} sin cliente
        </p>
      </section>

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
