import { AppWindow, Globe2, Layers, MonitorSmartphone } from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassCard } from '../components/ui/GlassCard'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { StatCard } from '../components/ui/StatCard'
import { fetchSites } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import type { SiteRow } from '../types/api'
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
    <section className="page-stack">
      <header className="page-intro">
        <div>
          <p className="eyebrow">TRAZABILIDAD</p>
          <h2>¿Dónde se fue el tiempo?</h2>
          <p className="page-description">
            Minutos por página web y por aplicación, separados por cliente. {isManager && 'Los demás solo aparecen en días cerrados o pasados.'}
          </p>
        </div>
        <div className="day-controls">
          <input aria-label="Desde" className="glass-input day-picker" onChange={(e) => setDateFrom(e.target.value)} type="date" value={dateFrom} />
          <input aria-label="Hasta" className="glass-input day-picker" onChange={(e) => setDateTo(e.target.value)} type="date" value={dateTo} />
          {isManager && (
            <label className="toggle-chip">
              <input checked={everyone} onChange={(e) => setEveryone(e.target.checked)} type="checkbox" />
              <span>Todo el equipo</span>
            </label>
          )}
        </div>
      </header>

      <div className="stats-grid stats-grid--3">
        <StatCard detail={`${groups.length} cliente(s)`} icon={<Layers size={18} />} label="Tiempo registrado" tone="violet" value={formatHM(total)} />
        <StatCard
          detail={total ? `${Math.round((web / total) * 100)} % del tiempo` : '—'}
          icon={<Globe2 size={18} />}
          label="En páginas web"
          tone="cyan"
          value={formatHM(web)}
        />
        <StatCard detail={top ? formatHM(top.seconds) : '—'} icon={<MonitorSmartphone size={18} />} label="Lo más usado" tone="pink" value={top?.label || '—'} />
      </div>

      {loading ? (
        <GlassCard padding="md">
          <SkeletonLoader lines={5} />
        </GlassCard>
      ) : groups.length === 0 ? (
        <GlassCard padding="lg">
          <EmptyState description="Cuando el agente registre actividad, aquí verás cada página y aplicación con su tiempo." icon={<Globe2 size={24} />} title="Sin actividad en estas fechas" />
        </GlassCard>
      ) : (
        <div className="sites-grid">
          {groups.map((g) => (
            <GlassCard as="article" className="site-card" key={g.client} padding="md">
              <header className="site-card-head">
                <h3>{g.client}</h3>
                <span className="site-total">{formatHM(g.total)}</span>
              </header>
              <ul className="site-list">
                {g.items.map((r) => (
                  <li key={`${r.kind}-${r.label}`}>
                    <div className="site-row">
                      <span className={`site-kind site-kind--${r.kind}`} title={r.kind === 'web' ? 'Página web' : 'Aplicación'}>
                        {r.kind === 'web' ? <Globe2 size={14} /> : <AppWindow size={14} />}
                      </span>
                      <span className="site-label">{r.label}</span>
                      <span className="site-time">{formatHM(r.seconds)}</span>
                    </div>
                    <div className="site-bar">
                      <span style={{ width: `${Math.max(3, (r.seconds / g.total) * 100)}%` }} />
                    </div>
                    {r.top.length > 0 && (
                      <p className="site-titles" title={r.top.map((t) => t.title).join('\n')}>
                        {r.top.map((t) => t.title).join(' · ')}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            </GlassCard>
          ))}
        </div>
      )}
    </section>
  )
}
