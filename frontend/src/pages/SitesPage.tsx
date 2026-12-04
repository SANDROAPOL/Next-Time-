import { AppWindow, Globe2 } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { isSystemTool, toolIconFor } from '../components/ToolIcon'
import { CountUp } from '../components/motion/CountUp'
import { EmptyState } from '../components/ui/EmptyState'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { fetchSites } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import type { SiteRow } from '../types/api'
import { formatClockHM, formatHM, todayIso } from '../utils/formatTime'

const VISIBLE_ROWS = 6

export function SitesPage() {
  const currentUser = useSessionStore((s) => s.currentUser)
  const isManager = currentUser?.role === 'coordinador' || currentUser?.role === 'admin'
  const [dateFrom, setDateFrom] = useState(todayIso())
  const [dateTo, setDateTo] = useState(todayIso())
  const [everyone, setEveryone] = useState(false)
  const [rows, setRows] = useState<SiteRow[]>([])
  const [loading, setLoading] = useState(true)
  const [expanded, setExpanded] = useState<string[]>([])

  const load = useCallback(async () => {
    setLoading(true)
    try {
      setRows(await fetchSites(dateFrom, dateTo, everyone))
    } catch {
      setRows([])
    } finally {
      setLoading(false)
    }
  }, [dateFrom, dateTo, everyone])

  useEffect(() => {
    void load()
  }, [load])

  // fuera lo de menos de un minuto y los procesos de Windows / del propio Next Time
  const clean = useMemo(() => rows.filter((r) => r.seconds >= 60 && !isSystemTool(r.label)), [rows])

  const groups = useMemo(() => {
    const map = new Map<string, SiteRow[]>()
    for (const r of clean) map.set(r.client, [...(map.get(r.client) || []), r])
    return Array.from(map.entries())
      .map(([client, items]) => ({
        client,
        items: [...items].sort((a, b) => b.seconds - a.seconds),
        total: items.reduce((a, r) => a + r.seconds, 0),
      }))
      .sort((a, b) => (a.client === 'Sin cliente' ? 1 : b.client === 'Sin cliente' ? -1 : b.total - a.total))
  }, [clean])

  const total = clean.reduce((a, r) => a + r.seconds, 0)
  const web = clean.filter((r) => r.kind === 'web').reduce((a, r) => a + r.seconds, 0)
  const top = [...clean].sort((a, b) => b.seconds - a.seconds)[0]

  return (
    <section className="page-stack">
      <header className="ledger-head">
        <div>
          <h1 className="ledger-title">Páginas y apps</h1>
          <p className="ledger-date">
            ¿Dónde se fue el tiempo? Cada página web y aplicación, separada por cliente.
            {isManager && ' Las demás personas aparecen en días cerrados o pasados.'}
          </p>
        </div>
        <div className="ledger-total">
          <small>Tiempo registrado</small>
          <strong>
            <CountUp format={formatClockHM} value={total} />
          </strong>
        </div>
      </header>

      <div className="ledger-controls">
        <div className="day-controls">
          <input
            aria-label="Desde"
            className="glass-input day-picker"
            onChange={(e) => setDateFrom(e.target.value)}
            type="date"
            value={dateFrom}
          />
          <span className="range-sep">a</span>
          <input
            aria-label="Hasta"
            className="glass-input day-picker"
            onChange={(e) => setDateTo(e.target.value)}
            type="date"
            value={dateTo}
          />
          {isManager && (
            <label className={`switch-chip${everyone ? ' is-on' : ''}`}>
              <input checked={everyone} onChange={(e) => setEveryone(e.target.checked)} type="checkbox" />
              <span aria-hidden="true" className="switch-dot" />
              Todo el equipo
            </label>
          )}
        </div>
      </div>

      <dl className="ledger-sums">
        <div>
          <dt>En páginas web</dt>
          <dd>
            <CountUp format={formatClockHM} value={web} />
            <small>{total ? `${Math.round((web / total) * 100)} %` : ''}</small>
          </dd>
        </div>
        <div>
          <dt>En aplicaciones</dt>
          <dd>
            <CountUp format={formatClockHM} value={total - web} />
            <small>{total ? `${Math.round(((total - web) / total) * 100)} %` : ''}</small>
          </dd>
        </div>
        <div>
          <dt>Lo más usado</dt>
          <dd>
            {top?.label || '—'}
            {top && <small>{formatHM(top.seconds)}</small>}
          </dd>
        </div>
        <div>
          <dt>Clientes</dt>
          <dd>{groups.filter((g) => g.client !== 'Sin cliente').length}</dd>
        </div>
      </dl>

      {loading ? (
        <SkeletonLoader lines={5} />
      ) : groups.length === 0 ? (
        <EmptyState
          description="Cuando el agente registre actividad, aquí verás cada página y aplicación con su tiempo."
          icon={<Globe2 size={24} />}
          title="Sin actividad en estas fechas"
        />
      ) : (
        <div className="sites-board">
          {groups.map((g, gi) => {
            const open = expanded.includes(g.client)
            const shown = open ? g.items : g.items.slice(0, VISIBLE_ROWS)
            const hidden = g.items.length - shown.length
            return (
              <article className="site-sheet" key={g.client} style={{ ['--i' as string]: gi }}>
                <header className="site-sheet-head">
                  <h3>{g.client}</h3>
                  <span className="ledger-double">{formatClockHM(g.total)}</span>
                </header>
                <ul className="site-rows">
                  {shown.map((r) => (
                    <li className="site-line" key={`${r.kind}-${r.label}`}>
                      <span
                        className={`site-icon site-icon--${r.kind}`}
                        title={r.kind === 'web' ? 'Página web' : 'Aplicación'}
                      >
                        {(() => {
                          const Icon = toolIconFor(r.label) ?? (r.kind === 'web' ? Globe2 : AppWindow)
                          return <Icon size={15} />
                        })()}
                      </span>
                      <span className="site-line-text">
                        <strong>{r.label}</strong>
                        {r.top.length > 0 && (
                          <small title={r.top.map((t) => t.title).join('\n')}>{r.top[0].title}</small>
                        )}
                      </span>
                      <span className="site-line-time">
                        <b>{formatClockHM(r.seconds)}</b>
                        <small>{Math.round((r.seconds / g.total) * 100)} %</small>
                      </span>
                    </li>
                  ))}
                </ul>
                {g.items.length > VISIBLE_ROWS && (
                  <button
                    className="site-more"
                    onClick={() =>
                      setExpanded((cur) => (open ? cur.filter((c) => c !== g.client) : [...cur, g.client]))
                    }
                    type="button"
                  >
                    {open ? 'Ver menos' : `Ver ${hidden} más`}
                  </button>
                )}
              </article>
            )
          })}
        </div>
      )}
    </section>
  )
}
