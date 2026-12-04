import {
  BarChart3,
  Clock3,
  DollarSign,
  Download,
  Search,
  ShieldAlert,
  ShieldCheck,
  TrendingUp,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { EmptyState } from '../components/ui/EmptyState'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { fetchProfitability, fetchReportSummary } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import type { ProfitRow, ReportRow } from '../types/api'
import { fluentColorFor } from '../utils/fluentColors'
import { formatHM, monthStartIso, todayIso } from '../utils/formatTime'

type DatePreset = 'this_month' | 'last_month' | 'last_7' | 'custom'
type RightChartMode = 'process' | 'profit_bar'
type TableMode = 'summary' | 'profit'

const money = (n: number) =>
  `$${n.toLocaleString('es-MX', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

function toIso(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

function getPresetRange(preset: Exclude<DatePreset, 'custom'>): { from: string; to: string } {
  const now = new Date()
  if (preset === 'this_month') {
    return { from: monthStartIso(), to: todayIso() }
  }
  if (preset === 'last_month') {
    const start = new Date(now.getFullYear(), now.getMonth() - 1, 1)
    const end = new Date(now.getFullYear(), now.getMonth(), 0)
    return { from: toIso(start), to: toIso(end) }
  }
  const start = new Date(now)
  start.setDate(now.getDate() - 6)
  return { from: toIso(start), to: todayIso() }
}

export function ReportsPage() {
  const token = useSessionStore((s) => s.token)
  const currentUser = useSessionStore((s) => s.currentUser)
  const isAdmin = currentUser?.role === 'admin'

  const [preset, setPreset] = useState<DatePreset>('this_month')
  const [dateFrom, setDateFrom] = useState(monthStartIso())
  const [dateTo, setDateTo] = useState(todayIso())
  const [profit, setProfit] = useState<ProfitRow[]>([])
  const [rows, setRows] = useState<ReportRow[]>([])
  const [loading, setLoading] = useState(false)

  const [rightChart, setRightChart] = useState<RightChartMode>('process')
  const [tableMode, setTableMode] = useState<TableMode>('summary')
  const [tableSearch, setTableSearch] = useState('')

  const load = useCallback(async () => {
    if (!token || !isAdmin) return
    setLoading(true)
    try {
      const [p, r] = await Promise.all([
        fetchProfitability(dateFrom, dateTo),
        fetchReportSummary(dateFrom, dateTo),
      ])
      setProfit(p)
      setRows(r)
    } finally {
      setLoading(false)
    }
  }, [dateFrom, dateTo, isAdmin, token])

  useEffect(() => {
    void load()
  }, [load])

  const applyPreset = (next: Exclude<DatePreset, 'custom'>) => {
    const range = getPresetRange(next)
    setPreset(next)
    setDateFrom(range.from)
    setDateTo(range.to)
  }

  const totals = useMemo(() => {
    const seconds = profit.reduce((a, r) => a + r.seconds, 0)
    const revenue = profit.reduce((a, r) => a + r.revenue, 0)
    const cost = profit.reduce((a, r) => a + r.cost, 0)
    return {
      seconds,
      revenue,
      cost,
      margin: revenue - cost,
      pct: revenue > 0 ? ((revenue - cost) / revenue) * 100 : null,
    }
  }, [profit])

  const clientDonut = useMemo(() => {
    const map = new Map<string, number>()
    for (const r of rows) {
      const name = r.client || 'Sin clasificar'
      map.set(name, (map.get(name) || 0) + r.seconds)
    }
    const sorted = Array.from(map.entries())
      .map(([name, seconds]) => ({
        name,
        seconds,
        color: fluentColorFor(name),
      }))
      .sort((a, b) => b.seconds - a.seconds)

    const totalSec = sorted.reduce((a, x) => a + x.seconds, 0) || 1
    if (sorted.length <= 5) {
      return sorted.map((s) => ({ ...s, pct: ((s.seconds / totalSec) * 100).toFixed(1) }))
    }
    const top = sorted.slice(0, 5)
    const restSec = sorted.slice(5).reduce((a, x) => a + x.seconds, 0)
    return [
      ...top,
      { name: `Otros ${sorted.length - 5} clientes`, seconds: restSec, color: '#6B7280' },
    ].map((s) => ({ ...s, pct: ((s.seconds / totalSec) * 100).toFixed(1) }))
  }, [rows])

  const processBars = useMemo(() => {
    const map = new Map<string, number>()
    for (const r of rows) {
      map.set(r.process, (map.get(r.process) || 0) + r.seconds)
    }
    const sorted = Array.from(map.entries())
      .map(([process, seconds]) => ({ process, seconds }))
      .sort((a, b) => b.seconds - a.seconds)
    const maxSec = sorted[0]?.seconds || 1
    return sorted.map((item) => ({
      ...item,
      pctOfMax: Math.max(4, Math.round((item.seconds / maxSec) * 100)),
    }))
  }, [rows])

  const summaryTotalSec = useMemo(
    () => rows.reduce((a, r) => a + r.seconds, 0) || 1,
    [rows],
  )
  const summaryTotalCost = useMemo(
    () => rows.reduce((a, r) => a + r.cost, 0),
    [rows],
  )

  const filteredRows = useMemo(() => {
    const q = tableSearch.trim().toLowerCase()
    const base = [...rows].sort((a, b) => b.seconds - a.seconds)
    if (!q) return base
    return base.filter(
      (r) =>
        (r.client || 'Sin clasificar').toLowerCase().includes(q) ||
        r.process.toLowerCase().includes(q),
    )
  }, [rows, tableSearch])

  const filteredProfit = useMemo(() => {
    const q = tableSearch.trim().toLowerCase()
    if (!q) return profit
    return profit.filter((r) => r.client.toLowerCase().includes(q))
  }, [profit, tableSearch])

  const exportCsv = () => {
    const lines: string[] = []
    if (tableMode === 'summary') {
      lines.push('Cliente,Proceso,Horas,Costo MXN')
      for (const r of filteredRows) {
        const hrs = (r.seconds / 3600).toFixed(2)
        lines.push(`"${(r.client || 'Sin clasificar').replace(/"/g, '""')}","${r.process.replace(/"/g, '""')}",${hrs},${r.cost.toFixed(2)}`)
      }
    } else {
      lines.push('Cliente,Horas,Ingreso MXN,Costo MXN,Margen MXN,Margen %')
      for (const r of filteredProfit) {
        lines.push(`"${r.client.replace(/"/g, '""')}",${r.hours.toFixed(2)},${r.revenue.toFixed(2)},${r.cost.toFixed(2)},${r.margin.toFixed(2)},${r.margin_pct === null ? '' : r.margin_pct.toFixed(1)}`)
      }
    }
    const blob = new Blob([`\uFEFF${lines.join('\n')}`], { type: 'text/csv;charset=utf-8;' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `reporte-${dateFrom}_${dateTo}.csv`
    a.click()
    URL.revokeObjectURL(url)
  }

  if (!isAdmin) {
    return (
      <section className="fl-page">
        <div className="fl-card fl-card--pad">
          <EmptyState
            description="La rentabilidad por cliente (ingresos, costos y margen) solo la consulta el Administrador."
            icon={<ShieldAlert size={24} />}
            title="Solo administradores"
          />
        </div>
      </section>
    )
  }

  return (
    <section className="fl-page">
      {/* Sub-header */}
      <header className="fl-subhead">
        <div className="fl-subhead-title">
          <div className="fl-title-row">
            <h1>Reportes de Rentabilidad</h1>
            <span className="fl-badge">
              <ShieldCheck size={12} />
              Admin
            </span>
          </div>
          <p className="fl-subtitle">
            Solo incluye bloques confirmados en el rango seleccionado (Ingreso = horas × tarifa, Costo = horas × costo contador).
          </p>
        </div>

        <div className="fl-subhead-actions">
          <div className="fl-segmented">
            {(
              [
                ['this_month', 'Este mes'],
                ['last_month', 'Mes pasado'],
                ['last_7', 'Últimos 7 días'],
                ['custom', 'Personalizado'],
              ] as const
            ).map(([key, label]) => (
              <button
                className={`fl-seg-btn${preset === key ? ' fl-seg-btn--active' : ''}`}
                key={key}
                onClick={() => {
                  if (key === 'custom') setPreset('custom')
                  else applyPreset(key)
                }}
                type="button"
              >
                {label}
              </button>
            ))}
          </div>

          <div className="fl-date-nav">
            <input
              aria-label="Fecha inicial"
              onChange={(e) => {
                setPreset('custom')
                setDateFrom(e.target.value)
              }}
              type="date"
              value={dateFrom}
            />
            <span style={{ color: 'var(--fl-text-muted)', fontSize: 12 }}>–</span>
            <input
              aria-label="Fecha final"
              onChange={(e) => {
                setPreset('custom')
                setDateTo(e.target.value)
              }}
              type="date"
              value={dateTo}
            />
          </div>

          <button
            className="fl-btn"
            disabled={rows.length === 0 && profit.length === 0}
            onClick={exportCsv}
            type="button"
          >
            <Download size={14} />
            <span>Exportar CSV</span>
          </button>
        </div>
      </header>

      {/* Fila 1: 4 KPIs */}
      <div className="fl-kpi-grid fl-kpi-grid--4">
        <div className="fl-kpi-card">
          <span className="fl-kpi-icon">
            <Clock3 size={18} />
          </span>
          <div className="fl-kpi-copy">
            <span className="fl-kpi-label">Tiempo confirmado</span>
            <strong className="fl-kpi-value">{formatHM(totals.seconds)}</strong>
            <span className="fl-kpi-sub">{profit.length} clientes · {rows.length} conceptos</span>
          </div>
        </div>
        <div className="fl-kpi-card">
          <span className="fl-kpi-icon fl-kpi-icon--green">
            <DollarSign size={18} />
          </span>
          <div className="fl-kpi-copy">
            <span className="fl-kpi-label">Ingreso</span>
            <strong className="fl-kpi-value">{money(totals.revenue)}</strong>
            <span className="fl-kpi-sub">Horas × tarifa</span>
          </div>
        </div>
        <div className="fl-kpi-card">
          <span className="fl-kpi-icon fl-kpi-icon--amber">
            <BarChart3 size={18} />
          </span>
          <div className="fl-kpi-copy">
            <span className="fl-kpi-label">Costo operativo</span>
            <strong className="fl-kpi-value">{money(totals.cost)}</strong>
            <span className="fl-kpi-sub">Horas × costo del contador</span>
          </div>
        </div>
        <div className="fl-kpi-card">
          <span className="fl-kpi-icon fl-kpi-icon--violet">
            <TrendingUp size={18} />
          </span>
          <div className="fl-kpi-copy">
            <span className="fl-kpi-label">Margen</span>
            <strong className="fl-kpi-value">{money(totals.margin)}</strong>
            <span className="fl-kpi-sub">
              {totals.pct === null ? 'Sin tarifas capturadas' : `${totals.pct.toFixed(1)} % del ingreso`}
            </span>
          </div>
        </div>
      </div>

      {loading ? (
        <div className="fl-card fl-card--pad">
          <SkeletonLoader lines={5} />
        </div>
      ) : profit.length === 0 && rows.length === 0 ? (
        <div className="fl-card fl-card--pad">
          <EmptyState
            description="Aún no hay bloques confirmados en este rango de fechas."
            icon={<BarChart3 size={24} />}
            title="Sin tiempo confirmado"
          />
        </div>
      ) : (
        <>
          {/* Fila 2: 2 Gráficas lado a lado */}
          <div className="fl-charts-2col">
            <div className="fl-card">
              <div className="fl-card-head">
                <div>
                  <h3>Distribución por Cliente</h3>
                  <p>Horas confirmadas por cliente</p>
                </div>
              </div>
              <div className="fl-card--pad" style={{ display: 'flex', alignItems: 'center', gap: 18, flexWrap: 'wrap' }}>
                <div style={{ position: 'relative', width: 200, height: 200, flexShrink: 0, margin: '0 auto' }}>
                  <ResponsiveContainer>
                    <PieChart>
                      <Pie
                        cx="50%"
                        cy="50%"
                        data={clientDonut}
                        dataKey="seconds"
                        innerRadius={58}
                        nameKey="name"
                        outerRadius={86}
                        paddingAngle={2}
                        strokeWidth={0}
                      >
                        {clientDonut.map((s) => (
                          <Cell fill={s.color} key={s.name} />
                        ))}
                      </Pie>
                      <Tooltip formatter={(val) => formatHM(Number(val))} />
                    </PieChart>
                  </ResponsiveContainer>
                  <div className="fl-donut-center">
                    <strong style={{ fontSize: 17 }}>{formatHM(totals.seconds)}</strong>
                    <small>Tiempo confirmado</small>
                  </div>
                </div>

                <div style={{ flex: 1, minWidth: 210, display: 'flex', flexDirection: 'column', gap: 7 }}>
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 68px 54px', fontSize: 11, color: 'var(--fl-text-muted)', paddingBottom: 4, borderBottom: '1px solid var(--fl-divider)' }}>
                    <span>Cliente</span>
                    <span style={{ textAlign: 'right' }}>Horas</span>
                    <span style={{ textAlign: 'right' }}>%</span>
                  </div>
                  {clientDonut.map((s) => (
                    <div
                      key={s.name}
                      style={{ display: 'grid', gridTemplateColumns: '1fr 68px 54px', alignItems: 'center', gap: 6, fontSize: 12.5 }}
                    >
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 7, minWidth: 0 }}>
                        <span className="fl-dot" style={{ background: s.color }} />
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontWeight: 500 }}>
                          {s.name}
                        </span>
                      </span>
                      <span className="tnum" style={{ textAlign: 'right', fontWeight: 600 }}>
                        {formatHM(s.seconds)}
                      </span>
                      <span className="tnum" style={{ textAlign: 'right', color: 'var(--fl-text-muted)' }}>
                        {s.pct}%
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            </div>

            <div className="fl-card">
              <div className="fl-card-head">
                <div>
                  <h3>{rightChart === 'process' ? 'Horas por Proceso' : 'Ingreso contra costo'}</h3>
                  <p>
                    {rightChart === 'process'
                      ? 'Procesos ordenados por tiempo confirmado'
                      : 'Comparación de ingreso y costo por cliente (MXN)'}
                  </p>
                </div>
                <div className="fl-segmented">
                  <button
                    className={`fl-seg-btn${rightChart === 'process' ? ' fl-seg-btn--active' : ''}`}
                    onClick={() => setRightChart('process')}
                    type="button"
                  >
                    Por Proceso
                  </button>
                  <button
                    className={`fl-seg-btn${rightChart === 'profit_bar' ? ' fl-seg-btn--active' : ''}`}
                    onClick={() => setRightChart('profit_bar')}
                    type="button"
                  >
                    Ingreso vs Costo
                  </button>
                </div>
              </div>

              {rightChart === 'process' ? (
                <div className="fl-hbar-list">
                  {processBars.slice(0, 6).map((p) => (
                    <div className="fl-hbar-row" key={p.process}>
                      <span style={{ fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {p.process}
                      </span>
                      <div className="fl-hbar-track">
                        <div className="fl-hbar-fill" style={{ width: `${p.pctOfMax}%` }} />
                      </div>
                      <span className="tnum" style={{ textAlign: 'right', color: 'var(--fl-text-secondary)', fontWeight: 600 }}>
                        {formatHM(p.seconds)}
                      </span>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="fl-card--pad" style={{ height: 240 }}>
                  <ResponsiveContainer>
                    <BarChart barGap={4} data={profit}>
                      <CartesianGrid stroke="var(--chart-grid)" strokeDasharray="3 3" vertical={false} />
                      <XAxis dataKey="client" stroke="var(--fl-text-muted)" tick={{ fontSize: 11.5 }} tickLine={false} />
                      <YAxis
                        stroke="var(--fl-text-muted)"
                        tick={{ fontSize: 11.5 }}
                        tickFormatter={(v) => `$${Number(v).toLocaleString('es-MX')}`}
                        tickLine={false}
                        width={74}
                      />
                      <Tooltip
                        contentStyle={{
                          background: 'var(--fl-surface)',
                          border: '1px solid var(--fl-border)',
                          borderRadius: 8,
                          color: 'var(--fl-text)',
                        }}
                        formatter={(v) => money(Number(v))}
                      />
                      <Legend />
                      <Bar dataKey="revenue" fill="var(--fl-accent)" name="Ingreso" radius={[4, 4, 0, 0]} />
                      <Bar dataKey="cost" fill="var(--chart-2)" name="Costo" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}
            </div>
          </div>

          {/* Fila 3: DataGrid detallado */}
          <div className="fl-card">
            <div className="fl-card-head">
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <h3>
                  {tableMode === 'summary' ? 'Desglose por cliente y proceso' : 'Rentabilidad por cliente'}
                </h3>
                <span className="fl-badge tnum">
                  {tableMode === 'summary' ? `${filteredRows.length} conceptos` : `${filteredProfit.length} clientes`}
                </span>
              </div>

              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <div className="fl-segmented">
                  <button
                    className={`fl-seg-btn${tableMode === 'summary' ? ' fl-seg-btn--active' : ''}`}
                    onClick={() => setTableMode('summary')}
                    type="button"
                  >
                    Cliente y proceso
                  </button>
                  <button
                    className={`fl-seg-btn${tableMode === 'profit' ? ' fl-seg-btn--active' : ''}`}
                    onClick={() => setTableMode('profit')}
                    type="button"
                  >
                    Rentabilidad
                  </button>
                </div>

                <div className="fl-search-wrap" style={{ width: 210 }}>
                  <Search aria-hidden="true" className="fl-search-icon" size={14} />
                  <input
                    aria-label="Filtrar tabla"
                    className="fl-input fl-input--sm fl-search-input"
                    onChange={(e) => setTableSearch(e.target.value)}
                    placeholder="Filtrar tabla..."
                    type="search"
                    value={tableSearch}
                  />
                </div>
              </div>
            </div>

            <div className="fl-table-wrap">
              {tableMode === 'summary' ? (
                <table className="fl-table">
                  <thead>
                    <tr>
                      <th>Cliente</th>
                      <th>Proceso</th>
                      <th className="num">Tiempo confirmado</th>
                      <th style={{ width: 180 }}>% del total</th>
                      <th className="num">Costo MXN</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredRows.map((r, idx) => {
                      const label = r.client || 'Sin clasificar'
                      const pct = (r.seconds / summaryTotalSec) * 100
                      return (
                        <tr key={`${label}-${r.process}-${idx}`}>
                          <td>
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                              <span className="fl-dot" style={{ background: fluentColorFor(label) }} />
                              <strong>{label}</strong>
                            </span>
                          </td>
                          <td>{r.process}</td>
                          <td className="num">{formatHM(r.seconds)}</td>
                          <td>
                            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                              <div className="fl-progress-track" style={{ flex: 1 }}>
                                <div className="fl-progress-fill" style={{ width: `${Math.max(2, pct)}%` }} />
                              </div>
                              <span className="tnum" style={{ fontSize: 12, color: 'var(--fl-text-muted)', width: 42, textAlign: 'right' }}>
                                {pct.toFixed(1)}%
                              </span>
                            </div>
                          </td>
                          <td className="num" style={{ fontWeight: 600 }}>
                            {money(r.cost)} MXN
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td>Total general</td>
                      <td style={{ color: 'var(--fl-text-muted)', fontWeight: 500 }}>
                        {profit.length} clientes · {rows.length} conceptos
                      </td>
                      <td className="num">{formatHM(totals.seconds || summaryTotalSec)}</td>
                      <td className="tnum">100%</td>
                      <td className="num">{money(summaryTotalCost)} MXN</td>
                    </tr>
                  </tfoot>
                </table>
              ) : (
                <table className="fl-table">
                  <thead>
                    <tr>
                      <th>Cliente</th>
                      <th className="num">Horas</th>
                      <th className="num">Ingreso</th>
                      <th className="num">Costo</th>
                      <th className="num">Margen</th>
                      <th className="num">% Margen</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredProfit.map((r) => (
                      <tr key={r.client}>
                        <td>
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                            <span className="fl-dot" style={{ background: fluentColorFor(r.client) }} />
                            <strong>{r.client}</strong>
                          </span>
                        </td>
                        <td className="num">{formatHM(r.seconds)}</td>
                        <td className="num">{money(r.revenue)}</td>
                        <td className="num">{money(r.cost)}</td>
                        <td
                          className="num"
                          style={{ fontWeight: 600, color: r.margin < 0 ? 'var(--fl-red)' : 'var(--fl-green)' }}
                        >
                          {money(r.margin)}
                        </td>
                        <td className="num">
                          {r.margin_pct === null ? (
                            '—'
                          ) : (
                            <span className={`fl-badge${r.margin_pct < 30 ? ' fl-badge--amber' : ' fl-badge--green'}`}>
                              {r.margin_pct.toFixed(1)}%
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                  <tfoot>
                    <tr>
                      <td>Total general</td>
                      <td className="num">{formatHM(totals.seconds)}</td>
                      <td className="num">{money(totals.revenue)}</td>
                      <td className="num">{money(totals.cost)}</td>
                      <td className="num">{money(totals.margin)}</td>
                      <td className="num">{totals.pct === null ? '—' : `${totals.pct.toFixed(1)}%`}</td>
                    </tr>
                  </tfoot>
                </table>
              )}
            </div>
          </div>
        </>
      )}
    </section>
  )
}
