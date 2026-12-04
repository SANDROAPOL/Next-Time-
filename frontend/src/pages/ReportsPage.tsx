import { useCallback, useEffect, useMemo, useState } from 'react'
import { BarChart3, Percent, ShieldAlert } from 'lucide-react'
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { ChartCard } from '../components/ui/ChartCard'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassCard } from '../components/ui/GlassCard'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { CountUp } from '../components/motion/CountUp'
import { fetchProfitability, fetchReportSummary } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import type { ProfitRow, ReportRow } from '../types/api'
import { formatClockHM, formatHM, monthStartIso, todayIso } from '../utils/formatTime'

const money = (n: number) => `$${n.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

export function ReportsPage() {
  const token = useSessionStore((s) => s.token)
  const currentUser = useSessionStore((s) => s.currentUser)
  const isAdmin = currentUser?.role === 'admin'

  const [dateFrom, setDateFrom] = useState(monthStartIso())
  const [dateTo, setDateTo] = useState(todayIso())
  const [profit, setProfit] = useState<ProfitRow[]>([])
  const [rows, setRows] = useState<ReportRow[]>([])
  const [loading, setLoading] = useState(false)

  const load = useCallback(async () => {
    if (!token || !isAdmin) return
    setLoading(true)
    try {
      const [p, r] = await Promise.all([fetchProfitability(dateFrom, dateTo), fetchReportSummary(dateFrom, dateTo)])
      setProfit(p)
      setRows(r)
    } finally {
      setLoading(false)
    }
  }, [dateFrom, dateTo, isAdmin, token])

  useEffect(() => {
    void load()
  }, [load])

  const totals = useMemo(() => {
    const seconds = profit.reduce((a, r) => a + r.seconds, 0)
    const revenue = profit.reduce((a, r) => a + r.revenue, 0)
    const cost = profit.reduce((a, r) => a + r.cost, 0)
    return { seconds, revenue, cost, margin: revenue - cost, pct: revenue > 0 ? ((revenue - cost) / revenue) * 100 : null }
  }, [profit])

  if (!isAdmin) {
    return (
      <section className="page-stack">
        <GlassCard padding="lg">
          <EmptyState
            description="La rentabilidad por cliente (ingresos, costos y margen) solo la consulta el Administrador."
            icon={<ShieldAlert size={24} />}
            title="Solo administradores"
          />
        </GlassCard>
      </section>
    )
  }

  return (
    <section className="page-stack">
      <header className="ledger-head">
        <div>
          <h1 className="ledger-title">Rentabilidad</h1>
          <p className="ledger-date">
            Ingreso = horas × tarifa del cliente. Costo = horas × costo por hora de cada persona. Solo cuenta lo confirmado.
          </p>
        </div>
        <div className="ledger-total">
          <small>Margen del periodo</small>
          <strong className={totals.margin < 0 ? 'is-negative' : undefined}>
            <CountUp format={money} value={totals.margin} />
          </strong>
        </div>
      </header>

      <div className="ledger-controls">
        <div className="day-controls">
          <input aria-label="Fecha inicial" className="glass-input day-picker" onChange={(e) => setDateFrom(e.target.value)} type="date" value={dateFrom} />
          <span className="range-sep">a</span>
          <input aria-label="Fecha final" className="glass-input day-picker" onChange={(e) => setDateTo(e.target.value)} type="date" value={dateTo} />
        </div>
      </div>

      <dl className="ledger-sums">
        <div>
          <dt>Horas confirmadas</dt>
          <dd>
            <CountUp format={formatClockHM} value={totals.seconds} />
            <small>{profit.length} cliente(s)</small>
          </dd>
        </div>
        <div>
          <dt>Ingreso (horas × tarifa)</dt>
          <dd>
            <CountUp format={money} value={totals.revenue} />
          </dd>
        </div>
        <div>
          <dt>Costo (horas × costo por hora)</dt>
          <dd>
            <CountUp format={money} value={totals.cost} />
          </dd>
        </div>
        <div className={totals.pct !== null && totals.pct < 0 ? 'ledger-sums--alert' : undefined}>
          <dt>Margen sobre el ingreso</dt>
          <dd>{totals.pct === null ? 'Sin tarifas' : `${totals.pct.toFixed(1)} %`}</dd>
        </div>
      </dl>

      {loading ? (
        <GlassCard padding="md">
          <SkeletonLoader lines={4} />
        </GlassCard>
      ) : profit.length === 0 ? (
        <GlassCard padding="lg">
          <EmptyState description="Aún no hay bloques confirmados en este rango de fechas." icon={<BarChart3 size={24} />} title="Sin tiempo confirmado" />
        </GlassCard>
      ) : (
        <>
          <ChartCard description="Comparación de ingreso y costo por cliente (MXN)" title="Ingreso contra costo">
            <div style={{ width: '100%', height: 260 }}>
              <ResponsiveContainer>
                <BarChart data={profit} barGap={4}>
                  <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="client" stroke="var(--text-muted)" tick={{ fontSize: 12 }} tickLine={false} />
                  <YAxis stroke="var(--text-muted)" tick={{ fontSize: 12 }} tickFormatter={(v) => `$${Number(v).toLocaleString('es-MX')}`} tickLine={false} width={80} />
                  <Tooltip
                    contentStyle={{ background: 'var(--surface-strong)', border: '1px solid var(--border)', borderRadius: 12, color: 'var(--text)' }}
                    formatter={(v) => money(Number(v))}
                  />
                  <Legend />
                  <Bar dataKey="revenue" fill="var(--brand)" name="Ingreso" radius={[6, 6, 0, 0]} />
                  <Bar dataKey="cost" fill="var(--chart-2)" name="Costo" radius={[6, 6, 0, 0]} />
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
                    <th className="num">Horas</th>
                    <th className="num">Ingreso</th>
                    <th className="num">Costo</th>
                    <th className="num">Margen</th>
                    <th className="num">
                      <Percent aria-label="Margen porcentual" size={14} />
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {profit.map((r) => (
                    <tr className="tt-row" key={r.client}>
                      <td>
                        <strong>{r.client}</strong>
                      </td>
                      <td className="num">{formatHM(r.seconds)}</td>
                      <td className="num">{money(r.revenue)}</td>
                      <td className="num">{money(r.cost)}</td>
                      <td className={`num ${r.margin < 0 ? 'neg' : 'pos'}`}>{money(r.margin)}</td>
                      <td className="num">
                        {r.margin_pct === null ? '—' : <span className={`pct-chip ${r.margin_pct < 30 ? 'pct-chip--low' : ''}`}>{r.margin_pct.toFixed(1)} %</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </GlassCard>

          <ChartCard description="Detalle de horas y costo por cliente y proceso" title="Por proceso">
            <div className="table-scroll">
              <table className="tt-table">
                <thead>
                  <tr>
                    <th>Cliente</th>
                    <th>Proceso</th>
                    <th className="num">Tiempo</th>
                    <th className="num">Costo</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r, idx) => (
                    <tr className="tt-row" key={`${r.client}-${r.process}-${idx}`}>
                      <td>{r.client || 'Sin clasificar'}</td>
                      <td>{r.process}</td>
                      <td className="num">{formatHM(r.seconds)}</td>
                      <td className="num">{money(r.cost)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </ChartCard>
        </>
      )}
    </section>
  )
}
