import { useCallback, useEffect, useMemo, useState } from 'react'
import { BarChart3, Clock3, DollarSign, ShieldAlert } from 'lucide-react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { ChartCard } from '../components/ui/ChartCard'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassCard } from '../components/ui/GlassCard'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { StatCard } from '../components/ui/StatCard'
import { fetchReportSummary } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import type { ReportRow } from '../types/api'
import { formatHM, monthStartIso, todayIso } from '../utils/formatTime'

export function ReportsPage() {
  const token = useSessionStore((s) => s.token)
  const initialized = useSessionStore((s) => s.initialized)
  const currentUser = useSessionStore((s) => s.currentUser)
  const isAdmin = currentUser?.role === 'admin'

  const [dateFrom, setDateFrom] = useState(monthStartIso())
  const [dateTo, setDateTo] = useState(todayIso())
  const [rows, setRows] = useState<ReportRow[]>([])
  const [loading, setLoading] = useState(false)

  const load = useCallback(async () => {
    if (!token || !isAdmin) return
    setLoading(true)
    try {
      setRows(await fetchReportSummary(dateFrom, dateTo))
    } finally {
      setLoading(false)
    }
  }, [dateFrom, dateTo, isAdmin, token])

  useEffect(() => {
    if (initialized) void load()
  }, [initialized, load])

  const totals = useMemo(() => {
    const totalSec = rows.reduce((acc, r) => acc + r.seconds, 0)
    const totalCost = rows.reduce((acc, r) => acc + r.cost, 0)
    return { totalSec, totalCost }
  }, [rows])

  const chartData = useMemo(() => {
    const byClient = new Map<string, number>()
    for (const r of rows) {
      const name = r.client || 'Sin cliente'
      byClient.set(name, (byClient.get(name) || 0) + r.seconds / 3600)
    }
    return Array.from(byClient.entries()).map(([client, hours]) => ({
      client,
      hours: Number(hours.toFixed(2)),
    }))
  }, [rows])

  if (!isAdmin) {
    return (
      <section className="page-stack">
        <GlassCard padding="lg">
          <EmptyState
            description="El reporte financiero de rentabilidad y costos por cliente está disponible únicamente para el rol Administrador."
            icon={<ShieldAlert size={24} />}
            title="Solo administradores"
          />
        </GlassCard>
      </section>
    )
  }

  return (
    <section className="page-stack">
      <header className="page-intro">
        <div>
          <p className="eyebrow">RENTABILIDAD CONFIRMADA</p>
          <h2>Reportes por cliente y proceso</h2>
          <p className="page-description">
            Solo incluye bloques confirmados en el rango de fechas seleccionado.
          </p>
        </div>
        <div className="day-controls">
          <input
            aria-label="Fecha inicial"
            className="glass-input day-picker"
            onChange={(e) => setDateFrom(e.target.value)}
            type="date"
            value={dateFrom}
          />
          <input
            aria-label="Fecha final"
            className="glass-input day-picker"
            onChange={(e) => setDateTo(e.target.value)}
            type="date"
            value={dateTo}
          />
        </div>
      </header>

      <div className="stats-grid stats-grid--2">
        <StatCard
          detail={`${rows.length} conceptos`}
          icon={<Clock3 size={18} />}
          label="Tiempo confirmado"
          tone="violet"
          value={formatHM(totals.totalSec)}
        />
        <StatCard
          detail="Costo operativo calculado"
          icon={<DollarSign size={18} />}
          label="Costo total MXN"
          tone="cyan"
          value={`$${totals.totalCost.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`}
        />
      </div>

      {loading ? (
        <GlassCard padding="md">
          <SkeletonLoader lines={4} />
        </GlassCard>
      ) : rows.length === 0 ? (
        <GlassCard padding="lg">
          <EmptyState
            description="No hay bloques confirmados en este rango de fechas."
            icon={<BarChart3 size={24} />}
            title="Sin datos confirmados"
          />
        </GlassCard>
      ) : (
        <>
          <ChartCard description="Horas confirmadas acumuladas" title="Distribución por cliente">
            <div style={{ width: '100%', height: 240 }}>
              <ResponsiveContainer>
                <BarChart data={chartData}>
                  <CartesianGrid stroke="rgba(160,165,180,0.16)" strokeDasharray="3 3" />
                  <XAxis dataKey="client" stroke="currentColor" tick={{ fontSize: 12 }} />
                  <YAxis stroke="currentColor" tick={{ fontSize: 12 }} unit=" h" />
                  <Tooltip />
                  <Bar dataKey="hours" fill="#8b7be0" name="Horas" radius={[6, 6, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </ChartCard>

          <GlassCard padding="md">
            <div className="table-scroll">
              <table className="tt-table">
                <thead>
                  <tr>
                    <th>Cliente</th>
                    <th>Proceso</th>
                    <th>Tiempo</th>
                    <th>Costo estimado</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, idx) => (
                    <tr className="tt-row" key={`${r.client}-${r.process}-${idx}`}>
                      <td>
                        <strong>{r.client || 'Sin clasificar'}</strong>
                      </td>
                      <td>{r.process}</td>
                      <td>{formatHM(r.seconds)}</td>
                      <td>${r.cost.toFixed(2)} MXN</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </GlassCard>
        </>
      )}
    </section>
  )
}
