import { AppWindow, Globe2, Layers, MonitorSmartphone } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { EmptyState } from '../components/ui/EmptyState'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { fetchSites } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import type { SiteRow } from '../types/api'
import { fluentColorFor } from '../utils/fluentColors'
import { formatHM, todayIso } from '../utils/formatTime'

export function SitesPage() {
  const currentUser = useSessionStore((s) => s.currentUser)
  const isManager = currentUser?.role === 'coordinador' || currentUser?.role === 'admin'
  const [dateFrom, setDateFrom] = useState(todayIso())
  const [dateTo, setDateTo] = useState(todayIso())
  const [everyone, setEveryone] = useState(false)
  const [rows, setRows] = useState<SiteRow[]>([])
  const [loading, setLoading] = useState(true)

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

  const groups = useMemo(() => {
    const map = new Map<string, SiteRow[]>()
    for (const r of rows) map.set(r.client, [...(map.get(r.client) || []), r])
    return Array.from(map.entries())
      .map(([client, items]) => ({ client, items, total: items.reduce((a, r) => a + r.seconds, 0) }))
      .sort((a, b) => (a.client === 'Sin cliente' ? 1 : b.client === 'Sin cliente' ? -1 : b.total - a.total))
  }, [rows])

  const total = rows.reduce((a, r) => a + r.seconds, 0)
  const web = rows.filter((r) => r.kind === 'web').reduce((a, r) => a + r.seconds, 0)
  const top = [...rows].sort((a, b) => b.seconds - a.seconds)[0]

  return (
    <section className="fl-page">
      <header className="fl-subhead">
        <div className="fl-subhead-title">
          <h1>Páginas y apps</h1>
          <p className="fl-subtitle">
            Minutos por página web y por aplicación, separados por cliente.{' '}
            {isManager && 'Los demás solo aparecen en días cerrados o pasados.'}
          </p>
        </div>

        <div className="fl-subhead-actions">
          <div className="fl-date-nav">
            <input aria-label="Desde" onChange={(e) => setDateFrom(e.target.value)} type="date" value={dateFrom} />
            <span style={{ color: 'var(--fl-text-muted)', fontSize: 12 }}>–</span>
            <input aria-label="Hasta" onChange={(e) => setDateTo(e.target.value)} type="date" value={dateTo} />
          </div>

          {isManager && (
            <label className="fl-badge" style={{ cursor: 'pointer', padding: '6px 10px' }}>
              <input checked={everyone} onChange={(e) => setEveryone(e.target.checked)} type="checkbox" />
              <span>Todo el equipo</span>
            </label>
          )}
        </div>
      </header>

      <div className="fl-kpi-grid fl-kpi-grid--3">
        <div className="fl-kpi-card">
          <span className="fl-kpi-icon">
            <Layers size={18} />
          </span>
          <div className="fl-kpi-copy">
            <span className="fl-kpi-label">Tiempo registrado</span>
            <strong className="fl-kpi-value">{formatHM(total)}</strong>
            <span className="fl-kpi-sub">{groups.length} cliente(s)</span>
          </div>
        </div>

        <div className="fl-kpi-card">
          <span className="fl-kpi-icon fl-kpi-icon--green">
            <Globe2 size={18} />
          </span>
          <div className="fl-kpi-copy">
            <span className="fl-kpi-label">En páginas web</span>
            <strong className="fl-kpi-value">{formatHM(web)}</strong>
            <span className="fl-kpi-sub">
              {total ? `${Math.round((web / total) * 100)} % del tiempo` : '—'}
            </span>
          </div>
        </div>

        <div className="fl-kpi-card">
          <span className="fl-kpi-icon fl-kpi-icon--violet">
            <MonitorSmartphone size={18} />
          </span>
          <div className="fl-kpi-copy">
            <span className="fl-kpi-label">Lo más usado</span>
            <strong className="fl-kpi-value" style={{ fontSize: 16 }}>
              {top?.label || '—'}
            </strong>
            <span className="fl-kpi-sub">{top ? formatHM(top.seconds) : '—'}</span>
          </div>
        </div>
      </div>

      {loading ? (
        <div className="fl-card fl-card--pad">
          <SkeletonLoader lines={5} />
        </div>
      ) : groups.length === 0 ? (
        <div className="fl-card fl-card--pad">
          <EmptyState
            description="Cuando el agente registre actividad, aquí verás cada página y aplicación con su tiempo."
            icon={<Globe2 size={24} />}
            title="Sin actividad en estas fechas"
          />
        </div>
      ) : (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(340px, 1fr))', gap: 14 }}>
          {groups.map((g) => (
            <article className="fl-card" key={g.client}>
              <header className="fl-card-head">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span className="fl-dot" style={{ background: fluentColorFor(g.client) }} />
                  <h3>{g.client}</h3>
                </div>
                <span className="fl-badge tnum">{formatHM(g.total)}</span>
              </header>

              <div className="fl-list">
                {g.items.map((r) => {
                  const pct = Math.max(3, (r.seconds / (g.total || 1)) * 100)
                  return (
                    <div className="fl-list-row" key={`${r.kind}-${r.label}`} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 6 }}>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                          <span style={{ color: 'var(--fl-accent)', display: 'inline-flex' }}>
                            {r.kind === 'web' ? <Globe2 size={14} /> : <AppWindow size={14} />}
                          </span>
                          <strong style={{ fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {r.label}
                          </strong>
                        </span>
                        <span className="tnum" style={{ fontSize: 12.5, fontWeight: 600 }}>
                          {formatHM(r.seconds)}
                        </span>
                      </div>

                      <div className="fl-progress-track">
                        <div className="fl-progress-fill" style={{ width: `${pct}%` }} />
                      </div>

                      {r.top.length > 0 && (
                        <p
                          style={{ margin: 0, fontSize: 11.5, color: 'var(--fl-text-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
                          title={r.top.map((t) => t.title).join('\n')}
                        >
                          {r.top.map((t) => t.title).join(' · ')}
                        </p>
                      )}
                    </div>
                  )
                })}
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  )
}
