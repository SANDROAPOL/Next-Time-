import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertTriangle,
  Calendar,
  Check,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  Clock3,
  Edit3,
  Lock,
  Merge,
  Phone,
  Plus,
  RefreshCw,
  Scissors,
  Trash2,
  X,
} from 'lucide-react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { DayRibbon } from '../components/ledger/DayRibbon'
import { ToolChip } from '../components/ToolIcon'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassInput } from '../components/ui/GlassInput'
import { GlassModal } from '../components/ui/GlassModal'
import { GlassSelect } from '../components/ui/GlassSelect'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import {
  addManualBlock,
  closeDayCut,
  confirmBlocks,
  confirmDay,
  discardBlocks,
  fetchClients,
  fetchDay,
  fetchPendingCuts,
  fetchProcesses,
  mergeBlocks,
  patchBlock,
  resolveIdle,
  splitBlock,
} from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import type { Client, DaySummaryResponse, IdlePeriod, TimeBlock } from '../types/api'
import { fluentColorFor, shiftIsoDay } from '../utils/fluentColors'
import {
  formatClockHM,
  formatHM,
  formatShortTimestamp,
  todayIso,
} from '../utils/formatTime'

function longDay(day: string): string {
  const d = new Date(`${day}T12:00:00`)
  const s = d.toLocaleDateString('es-MX', { weekday: 'long', day: 'numeric', month: 'long' })
  return s.charAt(0).toUpperCase() + s.slice(1)
}

type ChartGroupMode = 'client' | 'process'

interface DonutSlice {
  name: string
  seconds: number
  color: string
  pct: number
}

export function WorkspacePage() {
  const token = useSessionStore((s) => s.token)
  const initialized = useSessionStore((s) => s.initialized)
  const currentUser = useSessionStore((s) => s.currentUser)
  const addToast = useToastStore((s) => s.addToast)

  const [selectedDay, setSelectedDay] = useState<string>(todayIso())
  const [dayData, setDayData] = useState<DaySummaryResponse | null>(null)
  const [pendingCuts, setPendingCuts] = useState<string[]>([])
  const [clients, setClients] = useState<Client[]>([])
  const [processes, setProcesses] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)

  const [chartMode, setChartMode] = useState<ChartGroupMode>('client')
  const [chartFilter, setChartFilter] = useState<string | null>(null)
  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [expandedIds, setExpandedIds] = useState<number[]>([])
  const rightColumnRef = useRef<HTMLDivElement>(null)

  // Modales
  const [manualOpen, setManualOpen] = useState(false)
  const [manualClientId, setManualClientId] = useState('')
  const [manualProcess, setManualProcess] = useState('')
  const [manualHours, setManualHours] = useState('0')
  const [manualMinutes, setManualMinutes] = useState('30')
  const [manualPhone, setManualPhone] = useState(false)
  const [manualNotes, setManualNotes] = useState('')
  const [manualDay, setManualDay] = useState(todayIso())

  const [editBlock, setEditBlock] = useState<TimeBlock | null>(null)
  const [editHours, setEditHours] = useState('0')
  const [editMinutes, setEditMinutes] = useState('0')
  const [editPhone, setEditPhone] = useState(false)
  const [editNotes, setEditNotes] = useState('')

  const [splitTarget, setSplitTarget] = useState<TimeBlock | null>(null)
  const [splitMinutes, setSplitMinutes] = useState('15')
  const [splitClientId, setSplitClientId] = useState('')
  const [splitProcess, setSplitProcess] = useState('')
  const [splitNotes, setSplitNotes] = useState('')

  const [idleTarget, setIdleTarget] = useState<IdlePeriod | null>(null)
  const [idleClientId, setIdleClientId] = useState('')
  const [idleProcess, setIdleProcess] = useState('Llamadas y Reuniones')
  const [idleNotes, setIdleNotes] = useState('')

  const [cutOpen, setCutOpen] = useState(false)
  const [cutNotes, setCutNotes] = useState('')

  const loadAll = useCallback(
    async (silent = false) => {
      if (!token) {
        setLoading(false)
        return
      }
      if (!silent) setLoading(true)
      try {
        const [dayRes, cutsRes, clientsRes, procsRes] = await Promise.all([
          fetchDay(selectedDay),
          fetchPendingCuts(),
          fetchClients(),
          fetchProcesses(),
        ])
        setDayData(dayRes)
        setPendingCuts(cutsRes.days)
        setClients(clientsRes)
        setProcesses(procsRes)
        if (!silent) setSelectedIds([])
      } catch {
        if (!silent) setDayData(null)
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [selectedDay, token],
  )

  useEffect(() => {
    setChartFilter(null)
    if (initialized) {
      void loadAll()
    }
  }, [initialized, loadAll])

  // Tiempo real cada 10s en hoy mientras no se edite
  const editing =
    manualOpen ||
    editBlock !== null ||
    splitTarget !== null ||
    idleTarget !== null ||
    cutOpen ||
    busy
  useEffect(() => {
    if (!initialized || selectedDay !== todayIso() || editing) return
    const tick = () => {
      if (!document.hidden) void loadAll(true)
    }
    const t = window.setInterval(tick, 10_000)
    document.addEventListener('visibilitychange', tick)
    return () => {
      window.clearInterval(t)
      document.removeEventListener('visibilitychange', tick)
    }
  }, [initialized, selectedDay, editing, loadAll])

  // Sincroniza resumen del día con CommandHeader y QuickActionRail
  useEffect(() => {
    if (!dayData || selectedDay !== todayIso()) return
    const pendingAlerts =
      (dayData.dead_times?.length || 0) +
      (dayData.blocks?.filter((b) => b.client_id === null && b.status !== 'discarded').length || 0)
    window.dispatchEvent(
      new CustomEvent('nt-day-summary', {
        detail: {
          tracked: dayData.totals?.tracked || 0,
          pendingAlerts,
        },
      }),
    )
  }, [dayData, selectedDay])

  const activeClients = useMemo(
    () => clients.filter((c) => Boolean(c.active)),
    [clients],
  )
  const clientOptions = useMemo(
    () => activeClients.map((c) => ({ label: c.name, value: String(c.id) })),
    [activeClients],
  )
  const processOptions = useMemo(
    () => processes.map((p) => ({ label: p, value: p })),
    [processes],
  )

  const canEdit = Boolean(dayData?.can_edit ?? !dayData?.closed)

  const openManualModal = useCallback(() => {
    setManualClientId(activeClients[0] ? String(activeClients[0].id) : '')
    setManualProcess(processes[0] || 'Llamadas y Reuniones')
    setManualHours('0')
    setManualMinutes('30')
    setManualPhone(false)
    setManualNotes('')
    setManualDay(selectedDay)
    setManualOpen(true)
  }, [activeClients, processes, selectedDay])

  // Eventos globales disparados desde CommandHeader / QuickActionRail / MeetingButton
  useEffect(() => {
    const onRefresh = () => void loadAll()
    const onOpenManual = () => openManualModal()
    const onOpenCut = () => {
      if (dayData && (!dayData.closed || dayData.auto_closed)) {
        setCutOpen(true)
      }
    }
    const onFocusPending = () => {
      rightColumnRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }
    window.addEventListener('nt-day-changed', onRefresh)
    window.addEventListener('nt-open-manual', onOpenManual)
    window.addEventListener('nt-open-cut', onOpenCut)
    window.addEventListener('nt-focus-pending', onFocusPending)
    return () => {
      window.removeEventListener('nt-day-changed', onRefresh)
      window.removeEventListener('nt-open-manual', onOpenManual)
      window.removeEventListener('nt-open-cut', onOpenCut)
      window.removeEventListener('nt-focus-pending', onFocusPending)
    }
  }, [dayData, loadAll, openManualModal])

  const runAction = async (fn: () => Promise<void>, successTitle?: string) => {
    setBusy(true)
    try {
      await fn()
      if (successTitle) {
        addToast({ kind: 'success', title: successTitle })
      }
      await loadAll()
    } catch {
      // toast emitido por apiRequest
    } finally {
      setBusy(false)
    }
  }

  const toggleSelect = (id: number) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    )
  }

  const toggleExpand = (id: number) => {
    setExpandedIds((prev) =>
      prev.includes(id) ? prev.filter((item) => item !== id) : [...prev, id],
    )
  }

  const handleReassign = async (
    block: TimeBlock,
    newClientId: string,
    newProcess: string,
  ) => {
    const cid = newClientId ? Number(newClientId) : null
    await runAction(async () => {
      await patchBlock(block.id, {
        client_id: cid,
        process: newProcess,
        reassign: true,
      })
    }, 'Bloque actualizado')
  }

  const openEditTimeModal = (b: TimeBlock) => {
    const mins = Math.max(0, Math.round(b.total_seconds / 60))
    setEditBlock(b)
    setEditHours(String(Math.floor(mins / 60)))
    setEditMinutes(String(mins % 60))
    setEditPhone(b.tools.includes('Teléfono'))
    setEditNotes('')
  }

  const submitEditTime = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editBlock) return
    const totalSec = Math.max(
      0,
      (Number(editHours || 0) * 60 + Number(editMinutes || 0)) * 60,
    )
    await runAction(async () => {
      await patchBlock(editBlock.id, {
        total_seconds: totalSec,
        phone: editPhone,
        notes: editNotes.trim() || undefined,
      })
      setEditBlock(null)
    }, 'Tiempo ajustado')
  }

  const openSplitModal = (b: TimeBlock) => {
    setSplitTarget(b)
    setSplitMinutes(String(Math.max(1, Math.min(15, Math.floor(b.total_seconds / 120)))))
    setSplitClientId(b.client_id ? String(b.client_id) : '')
    setSplitProcess(b.process || processes[0] || 'Nóminas y Seguridad Social')
    setSplitNotes('')
  }

  const submitSplit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!splitTarget) return
    const secs = Number(splitMinutes || 0) * 60
    await runAction(async () => {
      await splitBlock(splitTarget.id, {
        seconds: secs,
        client_id: splitClientId ? Number(splitClientId) : null,
        process: splitProcess,
        notes: splitNotes.trim() || undefined,
      })
      setSplitTarget(null)
    }, 'Bloque dividido')
  }

  const submitManual = async (e: React.FormEvent) => {
    e.preventDefault()
    const secs = (Number(manualHours || 0) * 60 + Number(manualMinutes || 0)) * 60
    await runAction(async () => {
      await addManualBlock({
        day: manualDay,
        client_id: manualClientId ? Number(manualClientId) : null,
        process: manualProcess,
        seconds: secs,
        notes: manualNotes.trim(),
        phone: manualPhone,
      })
      setManualOpen(false)
      if (manualDay !== selectedDay) setSelectedDay(manualDay)
    }, 'Actividad manual agregada')
  }

  const openIdleReassign = (idle: IdlePeriod) => {
    setIdleTarget(idle)
    setIdleClientId(activeClients[0] ? String(activeClients[0].id) : '')
    setIdleProcess('Llamadas y Reuniones')
    setIdleNotes('')
  }

  const submitIdleReassign = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!idleTarget) return
    await runAction(async () => {
      await resolveIdle(idleTarget.id, {
        action: 'reassign',
        client_id: idleClientId ? Number(idleClientId) : null,
        process: idleProcess,
        notes: idleNotes.trim() || undefined,
      })
      setIdleTarget(null)
    }, 'Tiempo muerto reasignado')
  }

  const submitCloseCut = async (e: React.FormEvent) => {
    e.preventDefault()
    await runAction(async () => {
      await closeDayCut(selectedDay, cutNotes.trim())
      setCutOpen(false)
      setCutNotes('')
    }, 'Corte de día cerrado')
  }

  const deadTimes = dayData?.dead_times || []
  const blocks = dayData?.blocks || []
  const totals = dayData?.totals || { tracked: 0, confirmed: 0, pending: 0, unclassified: 0 }

  // Agrupación para la gráfica Donut principal
  const donutSlices: DonutSlice[] = useMemo(() => {
    const active = blocks.filter((b) => b.status !== 'discarded' && b.total_seconds > 0)
    const map = new Map<string, number>()
    for (const b of active) {
      const key =
        chartMode === 'client'
          ? b.client_name || 'Sin asignar'
          : b.process || 'Sin proceso'
      map.set(key, (map.get(key) || 0) + b.total_seconds)
    }
    const sum = Array.from(map.values()).reduce((a, v) => a + v, 0) || 1
    return Array.from(map.entries())
      .map(([name, seconds]) => ({
        name,
        seconds,
        color: fluentColorFor(name),
        pct: Math.round((seconds / sum) * 100),
      }))
      .sort((a, b) => b.seconds - a.seconds)
  }, [blocks, chartMode])

  const filteredBlocks = useMemo(() => {
    if (!chartFilter) return blocks
    return blocks.filter((b) => {
      const key =
        chartMode === 'client'
          ? b.client_name || 'Sin asignar'
          : b.process || 'Sin proceso'
      return key === chartFilter
    })
  }, [blocks, chartFilter, chartMode])

  const reviewSeconds = totals.pending + totals.unclassified
  const hasPendingBlocks = blocks.some((b) => b.status === 'pending')

  return (
    <section className="fl-page">
      {/* Sub-header */}
      <header className="fl-subhead">
        <div className="fl-subhead-title">
          <div className="fl-title-row">
            <h1>Mi Día</h1>
            {dayData?.auto_closed ? (
              <span className="fl-badge fl-badge--amber">
                <Lock aria-hidden="true" size={12} />
                Cerrado 23:59 · por completar
              </span>
            ) : dayData?.closed ? (
              <span className="fl-badge">
                <Lock aria-hidden="true" size={12} />
                Corte cerrado
              </span>
            ) : (
              <span className="fl-badge fl-badge--green">Corte abierto</span>
            )}
          </div>
          <p className="fl-subtitle">
            {longDay(selectedDay)}
            {currentUser?.name ? ` · ${currentUser.name}` : ''}
          </p>
        </div>

        <div className="fl-subhead-actions">
          <div className="fl-date-nav">
            <button
              aria-label="Día anterior"
              className="fl-icon-btn"
              onClick={() => setSelectedDay((d) => shiftIsoDay(d, -1))}
              title="Día anterior"
              type="button"
            >
              <ChevronLeft size={15} />
            </button>
            <Calendar aria-hidden="true" size={14} style={{ color: 'var(--fl-text-muted)', marginLeft: 4 }} />
            <input
              aria-label="Fecha de jornada"
              onChange={(e) => e.target.value && setSelectedDay(e.target.value)}
              type="date"
              value={selectedDay}
            />
            <button
              aria-label="Día siguiente"
              className="fl-icon-btn"
              onClick={() => setSelectedDay((d) => shiftIsoDay(d, 1))}
              title="Día siguiente"
              type="button"
            >
              <ChevronRight size={15} />
            </button>
          </div>

          {selectedDay !== todayIso() && (
            <button
              className="fl-btn fl-btn--sm"
              onClick={() => setSelectedDay(todayIso())}
              type="button"
            >
              Hoy
            </button>
          )}

          <button
            className="fl-btn"
            disabled={busy || loading}
            onClick={() => void loadAll()}
            type="button"
          >
            <RefreshCw aria-hidden="true" size={14} />
            <span>Actualizar</span>
          </button>

          {dayData && (!dayData.closed || dayData.auto_closed) && (
            <button
              className="fl-btn"
              disabled={!dayData.can_close || busy}
              onClick={() => setCutOpen(true)}
              type="button"
            >
              <Lock aria-hidden="true" size={14} />
              <span>{dayData.auto_closed ? 'Completar corte' : 'Cerrar corte del día'}</span>
            </button>
          )}

          <button
            className="fl-btn fl-btn--primary"
            disabled={!canEdit || busy}
            onClick={openManualModal}
            type="button"
          >
            <Plus aria-hidden="true" size={15} />
            <span>Bloque manual</span>
          </button>
        </div>
      </header>

      {/* Banners de cortes pendientes / auto-cierre */}
      {pendingCuts.length > 0 && (
        <div className="fl-infobar fl-infobar--amber">
          <div className="fl-infobar-lead">
            <AlertTriangle aria-hidden="true" size={17} />
            <span>
              {pendingCuts.length === 1
                ? 'Un día anterior se cerró solo a las 23:59.'
                : `${pendingCuts.length} días anteriores se cerraron solos a las 23:59.`}{' '}
              Completa tus tiempos muertos y cierra el corte:
            </span>
          </div>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {pendingCuts.map((d) => (
              <button
                className={`fl-btn fl-btn--sm${d === selectedDay ? ' fl-btn--primary' : ''}`}
                key={d}
                onClick={() => setSelectedDay(d)}
                type="button"
              >
                {d}
              </button>
            ))}
          </div>
        </div>
      )}

      {dayData?.auto_closed && (
        <div className="fl-infobar fl-infobar--blue">
          <div className="fl-infobar-lead">
            <Lock aria-hidden="true" size={17} />
            <span>
              Este día se cerró automáticamente a las <strong>23:59</strong>. Revisa tus bloques,
              justifica los tiempos muertos y pulsa <strong>Completar corte</strong>.
            </span>
          </div>
        </div>
      )}

      {loading ? (
        <div className="fl-card fl-card--pad">
          <SkeletonLoader lines={6} />
        </div>
      ) : !dayData ? (
        <div className="fl-card fl-card--pad">
          <EmptyState
            description="No se pudo leer tu día. Revisa la conexión e intenta de nuevo."
            icon={<Clock3 size={24} />}
            title="Sin datos disponibles"
          />
        </div>
      ) : (
        <div className="fl-split-workspace">
          {/* COLUMNA IZQUIERDA (HERO ANALYTICS) */}
          <div className="fl-col-stack">
            <div className="fl-kpi-grid fl-kpi-grid--3">
              <div className="fl-kpi-card">
                <span className="fl-kpi-icon">
                  <Clock3 size={18} />
                </span>
                <div className="fl-kpi-copy">
                  <span className="fl-kpi-label">Total registrado</span>
                  <strong className="fl-kpi-value">{formatHM(totals.tracked)}</strong>
                </div>
              </div>
              <div className="fl-kpi-card">
                <span className="fl-kpi-icon fl-kpi-icon--green">
                  <Check size={18} />
                </span>
                <div className="fl-kpi-copy">
                  <span className="fl-kpi-label">Confirmado</span>
                  <strong className="fl-kpi-value" style={{ color: 'var(--fl-green)' }}>
                    {formatHM(totals.confirmed)}
                  </strong>
                </div>
              </div>
              <div className="fl-kpi-card">
                <span className="fl-kpi-icon fl-kpi-icon--amber">
                  <AlertTriangle size={18} />
                </span>
                <div className="fl-kpi-copy">
                  <span className="fl-kpi-label">Por revisar</span>
                  <strong className="fl-kpi-value" style={{ color: 'var(--fl-amber)' }}>
                    {formatHM(reviewSeconds)}
                  </strong>
                </div>
              </div>
            </div>

            {/* Hero Donut Card */}
            <div className="fl-card">
              <div className="fl-card-head">
                <div>
                  <h3>Distribución del tiempo</h3>
                  <p>Haz clic en un segmento para filtrar la lista</p>
                </div>
                <div className="fl-segmented" role="tablist">
                  <button
                    className={`fl-seg-btn${chartMode === 'client' ? ' fl-seg-btn--active' : ''}`}
                    onClick={() => {
                      setChartMode('client')
                      setChartFilter(null)
                    }}
                    type="button"
                  >
                    Por Cliente
                  </button>
                  <button
                    className={`fl-seg-btn${chartMode === 'process' ? ' fl-seg-btn--active' : ''}`}
                    onClick={() => {
                      setChartMode('process')
                      setChartFilter(null)
                    }}
                    type="button"
                  >
                    Por Proceso
                  </button>
                </div>
              </div>

              <div className="fl-card--pad">
                {donutSlices.length === 0 ? (
                  <EmptyState
                    description="Cuando existan bloques activos en esta fecha verás la distribución aquí."
                    icon={<Clock3 size={22} />}
                    title="Sin actividad para graficar"
                  />
                ) : (
                  <>
                    <div className="fl-donut-wrap">
                      <ResponsiveContainer>
                        <PieChart>
                          <Pie
                            cx="50%"
                            cy="50%"
                            data={donutSlices}
                            dataKey="seconds"
                            innerRadius={66}
                            nameKey="name"
                            onClick={(_data, index) => {
                              const slice = donutSlices[index]
                              if (slice) {
                                setChartFilter((prev) =>
                                  prev === slice.name ? null : slice.name,
                                )
                              }
                            }}
                            outerRadius={94}
                            paddingAngle={2}
                            strokeWidth={0}
                          >
                            {donutSlices.map((s) => (
                              <Cell
                                fill={s.color}
                                key={s.name}
                                opacity={chartFilter && chartFilter !== s.name ? 0.32 : 1}
                                style={{ cursor: 'pointer' }}
                              />
                            ))}
                          </Pie>
                          <Tooltip
                            contentStyle={{
                              background: 'var(--fl-surface)',
                              border: '1px solid var(--fl-border)',
                              borderRadius: 8,
                              color: 'var(--fl-text)',
                              fontSize: 12.5,
                            }}
                            formatter={(val) => formatHM(Number(val))}
                          />
                        </PieChart>
                      </ResponsiveContainer>
                      <div className="fl-donut-center">
                        <strong>{formatHM(totals.tracked)}</strong>
                        <small>Total del día</small>
                      </div>
                    </div>

                    {chartFilter && (
                      <div style={{ display: 'flex', justifyContent: 'center', marginBottom: 8 }}>
                        <button
                          className="fl-badge fl-badge--blue"
                          onClick={() => setChartFilter(null)}
                          style={{ cursor: 'pointer' }}
                          type="button"
                        >
                          <span>Filtrando: {chartFilter}</span>
                          <X size={12} />
                        </button>
                      </div>
                    )}

                    <div className="fl-legend-list">
                      {donutSlices.map((s) => {
                        const active = chartFilter === s.name
                        return (
                          <button
                            className={`fl-legend-row${active ? ' fl-legend-row--active' : ''}`}
                            key={s.name}
                            onClick={() =>
                              setChartFilter((prev) => (prev === s.name ? null : s.name))
                            }
                            type="button"
                          >
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                              <span className="fl-dot" style={{ background: s.color }} />
                              <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', fontWeight: 500 }}>
                                {s.name}
                              </span>
                            </span>
                            <span className="tnum" style={{ display: 'inline-flex', gap: 12, flexShrink: 0, color: 'var(--fl-text-secondary)' }}>
                              <strong style={{ color: 'var(--fl-text)' }}>{formatHM(s.seconds)}</strong>
                              <span style={{ width: 34, textAlign: 'right', color: 'var(--fl-text-muted)' }}>
                                {s.pct}%
                              </span>
                            </span>
                          </button>
                        )
                      })}
                    </div>
                  </>
                )}
              </div>
            </div>

            {/* Cinta horaria del día */}
            <div className="fl-card fl-card--pad">
              <DayRibbon
                blocks={blocks}
                day={selectedDay}
                deadTimes={deadTimes}
                isToday={selectedDay === todayIso()}
                timeline={dayData.timeline ?? []}
              />
            </div>
          </div>

          {/* COLUMNA DERECHA (INACTIVOS + LISTA CRONOLÓGICA) */}
          <div className="fl-col-stack" ref={rightColumnRef}>
            {deadTimes.length > 0 && (
              <div className="fl-card" style={{ borderColor: 'var(--fl-amber-border)' }}>
                <div
                  className="fl-card-head"
                  style={{ background: 'var(--fl-amber-bg)', borderBottomColor: 'var(--fl-amber-border)' }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <AlertTriangle size={16} style={{ color: 'var(--fl-amber)' }} />
                    <div>
                      <h3 style={{ color: 'var(--fl-amber)' }}>
                        Tiempos inactivos por resolver ({deadTimes.length})
                      </h3>
                      <p>Justifica o descarta cada lapso antes de cerrar tu corte.</p>
                    </div>
                  </div>
                </div>
                <div className="fl-list">
                  {deadTimes.map((idle) => {
                    const mins = Math.max(1, Math.round(idle.seconds / 60))
                    return (
                      <div className="fl-list-row" key={idle.id} style={{ flexWrap: 'wrap' }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <span className="fl-badge fl-badge--amber">
                            {idle.source === 'gap' ? 'Hueco detectado' : 'Inactividad'}
                          </span>
                          <strong className="tnum">{mins} min</strong>
                          <span className="tnum" style={{ fontSize: 12.5, color: 'var(--fl-text-muted)' }}>
                            {formatShortTimestamp(idle.start_ts)} – {formatShortTimestamp(idle.end_ts)}
                          </span>
                        </div>
                        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                          <button
                            className="fl-btn fl-btn--sm"
                            disabled={!canEdit || busy}
                            onClick={() =>
                              void runAction(
                                () => resolveIdle(idle.id, { action: 'discard' }).then(() => undefined),
                                'Tiempo muerto descartado',
                              )
                            }
                            type="button"
                          >
                            Descartar
                          </button>
                          <button
                            className="fl-btn fl-btn--sm"
                            disabled={!canEdit || busy}
                            onClick={() =>
                              void runAction(
                                () => resolveIdle(idle.id, { action: 'keep' }).then(() => undefined),
                                'Tiempo mantenido en actividad previa',
                              )
                            }
                            type="button"
                          >
                            Mantener previo
                          </button>
                          <button
                            className="fl-btn fl-btn--sm fl-btn--primary"
                            disabled={!canEdit || busy}
                            onClick={() => openIdleReassign(idle)}
                            type="button"
                          >
                            <Phone aria-hidden="true" size={13} />
                            <span>Asignar</span>
                          </button>
                        </div>
                      </div>
                    )
                  })}
                </div>
              </div>
            )}

            {dayData.blocking_reasons.length > 0 && (!dayData.closed || dayData.auto_closed) && (
              <div className="fl-infobar fl-infobar--blue">
                <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
                  <strong>Pendiente para poder cerrar el corte:</strong>
                  <span style={{ fontSize: 12.5 }}>
                    {dayData.blocking_reasons.join(' · ')}
                  </span>
                </div>
              </div>
            )}

            {/* Barra contextual de acciones masivas */}
            {selectedIds.length > 0 && (
              <div className="fl-bulkbar">
                <strong className="tnum" style={{ color: 'var(--fl-accent)', fontSize: 13 }}>
                  {selectedIds.length} bloque{selectedIds.length === 1 ? '' : 's'} seleccionado{selectedIds.length === 1 ? '' : 's'}
                </strong>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <button
                    className="fl-btn fl-btn--sm fl-btn--primary"
                    disabled={!canEdit || busy}
                    onClick={() =>
                      void runAction(
                        () => confirmBlocks(selectedIds).then(() => undefined),
                        'Bloques confirmados',
                      )
                    }
                    type="button"
                  >
                    <Check size={14} />
                    <span>Confirmar</span>
                  </button>
                  <button
                    className="fl-btn fl-btn--sm"
                    disabled={!canEdit || busy || selectedIds.length < 2}
                    onClick={() =>
                      void runAction(
                        () => mergeBlocks(selectedIds).then(() => undefined),
                        'Bloques fusionados',
                      )
                    }
                    type="button"
                  >
                    <Merge size={14} />
                    <span>Fusionar</span>
                  </button>
                  <button
                    className="fl-btn fl-btn--sm fl-btn--danger"
                    disabled={!canEdit || busy}
                    onClick={() =>
                      void runAction(
                        () => discardBlocks(selectedIds).then(() => undefined),
                        'Bloques descartados',
                      )
                    }
                    type="button"
                  >
                    <Trash2 size={14} />
                    <span>Descartar</span>
                  </button>
                  <button
                    className="fl-btn fl-btn--sm fl-btn--subtle"
                    onClick={() => setSelectedIds([])}
                    type="button"
                  >
                    Limpiar
                  </button>
                </div>
              </div>
            )}

            {/* Lista WinUI Expander / ListView de bloques */}
            <div className="fl-card">
              <div className="fl-card-head">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                  <h3>Actividad del día</h3>
                  <span className="fl-badge tnum">{filteredBlocks.length} bloques</span>
                  {chartFilter && (
                    <button
                      className="fl-badge fl-badge--blue"
                      onClick={() => setChartFilter(null)}
                      style={{ cursor: 'pointer' }}
                      type="button"
                    >
                      <span>{chartFilter}</span>
                      <X size={11} />
                    </button>
                  )}
                </div>

                {canEdit && hasPendingBlocks && (
                  <button
                    className="fl-btn fl-btn--sm"
                    disabled={busy}
                    onClick={() =>
                      void runAction(
                        () => confirmDay(selectedDay).then(() => undefined),
                        'Bloques clasificados confirmados',
                      )
                    }
                    type="button"
                  >
                    <Check size={14} />
                    <span>Confirmar clasificados</span>
                  </button>
                )}
              </div>

              {filteredBlocks.length === 0 ? (
                <div className="fl-card--pad">
                  <EmptyState
                    description={
                      chartFilter
                        ? 'No hay bloques para este filtro.'
                        : 'Todavía no hay actividad en esta fecha. El agente la irá registrando; también puedes agregar tiempo manual.'
                    }
                    icon={<Clock3 size={24} />}
                    title={chartFilter ? 'Sin coincidencias' : 'Sin bloques en este día'}
                  />
                </div>
              ) : (
                <div className="fl-list">
                  {filteredBlocks.map((b) => {
                    const isExpanded = expandedIds.includes(b.id)
                    const isEditable = canEdit && b.status === 'pending'
                    const isUnclassified = b.client_id === null && b.status !== 'discarded'
                    const dotColor = fluentColorFor(b.client_name || 'Sin asignar')

                    return (
                      <div
                        className={isUnclassified ? 'fl-list-row--warn' : undefined}
                        key={b.id}
                        style={{
                          position: 'relative',
                          borderBottom: '1px solid var(--fl-divider)',
                          opacity: b.status === 'discarded' ? 0.56 : 1,
                        }}
                      >
                        <div className="fl-list-row" style={{ borderBottom: 0 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0, flex: 1 }}>
                            <input
                              aria-label={`Seleccionar bloque ${b.id}`}
                              checked={selectedIds.includes(b.id)}
                              disabled={!isEditable}
                              onChange={() => toggleSelect(b.id)}
                              type="checkbox"
                            />
                            <button
                              aria-label={isExpanded ? 'Ocultar detalle' : 'Mostrar detalle'}
                              className="fl-icon-btn"
                              onClick={() => toggleExpand(b.id)}
                              type="button"
                            >
                              {isExpanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                            </button>
                            <span className="fl-dot" style={{ background: dotColor }} />
                            <div style={{ minWidth: 0 }}>
                              <div style={{ fontWeight: 600, fontSize: 13.5, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                                <span>{b.client_name || 'Sin clasificar'}</span>
                                <span style={{ fontWeight: 400, fontSize: 12, color: 'var(--fl-text-muted)' }}>
                                  · {b.process}
                                </span>
                              </div>
                              <div style={{ fontSize: 12, color: 'var(--fl-text-muted)', display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginTop: 2 }}>
                                {b.first_start && (
                                  <span className="tnum">
                                    {formatShortTimestamp(b.first_start)} – {formatShortTimestamp(b.last_end)}
                                  </span>
                                )}
                                {b.detection && <span>· {b.detection}</span>}
                              </div>
                            </div>
                          </div>

                          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexShrink: 0 }}>
                            <button
                              className="fl-btn fl-btn--subtle fl-btn--sm tnum"
                              disabled={!isEditable || busy}
                              onClick={() => openEditTimeModal(b)}
                              style={{ fontWeight: 700, fontSize: 13.5 }}
                              title={isEditable ? 'Editar duración' : undefined}
                              type="button"
                            >
                              {formatHM(b.total_seconds)}
                            </button>

                            {b.status === 'confirmed' ? (
                              <span className="fl-badge fl-badge--green">Confirmado</span>
                            ) : b.status === 'discarded' ? (
                              <span className="fl-badge">Descartado</span>
                            ) : isUnclassified ? (
                              <span className="fl-badge fl-badge--amber">Sin asignar</span>
                            ) : (
                              <span className="fl-badge fl-badge--amber">Pendiente</span>
                            )}

                            {isEditable && (
                              <button
                                aria-label="Editar duración"
                                className="fl-icon-btn"
                                disabled={busy}
                                onClick={() => openEditTimeModal(b)}
                                title="Editar tiempo"
                                type="button"
                              >
                                <Edit3 size={14} />
                              </button>
                            )}
                          </div>
                        </div>

                        {isExpanded && (
                          <div
                            style={{
                              padding: '0 16px 14px 48px',
                              display: 'flex',
                              flexDirection: 'column',
                              gap: 10,
                            }}
                          >
                            {isEditable && (
                              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(190px, 1fr))', gap: 8 }}>
                                <select
                                  aria-label={`Cliente del bloque ${b.id}`}
                                  className="fl-select fl-select--sm"
                                  disabled={busy}
                                  onChange={(e) => void handleReassign(b, e.target.value, b.process)}
                                  value={b.client_id !== null ? String(b.client_id) : ''}
                                >
                                  <option value="">Sin clasificar</option>
                                  {clientOptions.map((opt) => (
                                    <option key={opt.value} value={opt.value}>
                                      {opt.label}
                                    </option>
                                  ))}
                                </select>
                                <select
                                  aria-label={`Proceso del bloque ${b.id}`}
                                  className="fl-select fl-select--sm"
                                  disabled={busy}
                                  onChange={(e) =>
                                    void handleReassign(
                                      b,
                                      b.client_id !== null ? String(b.client_id) : '',
                                      e.target.value,
                                    )
                                  }
                                  value={b.process}
                                >
                                  {processOptions.map((opt) => (
                                    <option key={opt.value} value={opt.value}>
                                      {opt.label}
                                    </option>
                                  ))}
                                </select>
                              </div>
                            )}

                            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12, color: 'var(--fl-text-muted)' }}>
                              <span className="fl-badge">{b.origin_label}</span>
                              <span>Eventos: {b.event_count}</span>
                              {b.tools.map((t) => (
                                <ToolChip key={t} tool={t} />
                              ))}
                              {b.notes && <span>· Nota: {b.notes}</span>}
                            </div>

                            {b.files.length > 0 && (
                              <ul style={{ margin: 0, padding: 0, listStyle: 'none', display: 'flex', flexDirection: 'column', gap: 5 }}>
                                {b.files.map((f, idx) => (
                                  <li
                                    key={`${f.tool}-${f.label}-${idx}`}
                                    style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12, flexWrap: 'wrap' }}
                                  >
                                    <ToolChip tool={f.tool} />
                                    <strong>{f.label}</strong>
                                    <span className="tnum" style={{ color: 'var(--fl-text-muted)' }}>
                                      {formatHM(f.seconds)}
                                    </span>
                                    {(f.path || f.url) && (
                                      <code className="mono" style={{ fontSize: 11, color: 'var(--fl-text-secondary)' }}>
                                        {f.path || f.url}
                                      </code>
                                    )}
                                  </li>
                                ))}
                              </ul>
                            )}

                            {isEditable && (
                              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                                <button
                                  className="fl-btn fl-btn--sm fl-btn--primary"
                                  disabled={busy}
                                  onClick={() =>
                                    void runAction(
                                      () => confirmBlocks([b.id]).then(() => undefined),
                                      'Bloque confirmado',
                                    )
                                  }
                                  type="button"
                                >
                                  <Check size={13} />
                                  <span>Confirmar</span>
                                </button>
                                <button
                                  className="fl-btn fl-btn--sm"
                                  disabled={busy}
                                  onClick={() => openEditTimeModal(b)}
                                  type="button"
                                >
                                  <Edit3 size={13} />
                                  <span>Editar tiempo</span>
                                </button>
                                <button
                                  className="fl-btn fl-btn--sm"
                                  disabled={busy || b.total_seconds <= 60}
                                  onClick={() => openSplitModal(b)}
                                  type="button"
                                >
                                  <Scissors size={13} />
                                  <span>Dividir</span>
                                </button>
                                <button
                                  className="fl-btn fl-btn--sm fl-btn--danger"
                                  disabled={busy}
                                  onClick={() =>
                                    void runAction(
                                      () => discardBlocks([b.id]).then(() => undefined),
                                      'Bloque descartado',
                                    )
                                  }
                                  type="button"
                                >
                                  <Trash2 size={13} />
                                  <span>Descartar</span>
                                </button>
                              </div>
                            )}
                          </div>
                        )}
                      </div>
                    )
                  })}
                </div>
              )}

              <div className="fl-card-foot">
                <span>
                  {blocks.filter((b) => b.status === 'confirmed').length} confirmados ·{' '}
                  {blocks.filter((b) => b.status === 'pending').length} pendientes
                </span>
                <strong className="tnum" style={{ color: 'var(--fl-text)' }}>
                  Total: {formatClockHM(totals.tracked)} ({formatHM(totals.tracked)})
                </strong>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Modal: Actividad Manual */}
      <GlassModal onClose={() => setManualOpen(false)} open={manualOpen} title="Agregar actividad manual">
        <form className="modal-form" onSubmit={(e) => void submitManual(e)}>
          <GlassSelect
            label="Cliente"
            onChange={(e) => setManualClientId(e.target.value)}
            options={clientOptions}
            placeholder="Sin clasificar"
            value={manualClientId}
          />
          <GlassSelect
            label="Proceso"
            onChange={(e) => setManualProcess(e.target.value)}
            options={processOptions}
            value={manualProcess}
          />
          <GlassInput
            label="Fecha"
            max={todayIso()}
            onChange={(e) => setManualDay(e.target.value)}
            required
            type="date"
            value={manualDay}
          />
          <div className="hm-grid">
            <GlassInput
              label="Horas"
              min={0}
              onChange={(e) => setManualHours(e.target.value)}
              type="number"
              value={manualHours}
            />
            <GlassInput
              label="Minutos"
              max={59}
              min={0}
              onChange={(e) => setManualMinutes(e.target.value)}
              type="number"
              value={manualMinutes}
            />
          </div>
          <label className="checkbox-row">
            <input
              checked={manualPhone}
              onChange={(e) => setManualPhone(e.target.checked)}
              type="checkbox"
            />
            <span>Fue llamada telefónica / atención presencial</span>
          </label>
          <GlassInput
            label="Notas / Comentario"
            onChange={(e) => setManualNotes(e.target.value)}
            placeholder="Ej. Llamada con cliente para validar incidencias"
            value={manualNotes}
          />
          <div className="modal-actions">
            <GlassButton onClick={() => setManualOpen(false)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Guardar actividad
            </GlassButton>
          </div>
        </form>
      </GlassModal>

      {/* Modal: Editar Tiempo */}
      <GlassModal
        onClose={() => setEditBlock(null)}
        open={Boolean(editBlock)}
        title="Ajustar duración del bloque"
      >
        <form className="modal-form" onSubmit={(e) => void submitEditTime(e)}>
          <div className="hm-grid">
            <GlassInput
              label="Horas"
              min={0}
              onChange={(e) => setEditHours(e.target.value)}
              type="number"
              value={editHours}
            />
            <GlassInput
              label="Minutos"
              max={59}
              min={0}
              onChange={(e) => setEditMinutes(e.target.value)}
              type="number"
              value={editMinutes}
            />
          </div>
          <label className="checkbox-row">
            <input
              checked={editPhone}
              onChange={(e) => setEditPhone(e.target.checked)}
              type="checkbox"
            />
            <span>Incluir ícono de Teléfono</span>
          </label>
          <GlassInput
            label="Motivo del ajuste"
            onChange={(e) => setEditNotes(e.target.value)}
            placeholder="Ej. +20 min de llamada telefónica"
            value={editNotes}
          />
          <div className="modal-actions">
            <GlassButton onClick={() => setEditBlock(null)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Aplicar ajuste
            </GlassButton>
          </div>
        </form>
      </GlassModal>

      {/* Modal: Dividir Bloque */}
      <GlassModal
        onClose={() => setSplitTarget(null)}
        open={Boolean(splitTarget)}
        title="Dividir bloque"
      >
        <form className="modal-form" onSubmit={(e) => void submitSplit(e)}>
          <GlassInput
            label="Minutos a separar"
            min={1}
            onChange={(e) => setSplitMinutes(e.target.value)}
            type="number"
            value={splitMinutes}
          />
          <GlassSelect
            label="Cliente destino"
            onChange={(e) => setSplitClientId(e.target.value)}
            options={clientOptions}
            placeholder="Sin clasificar"
            value={splitClientId}
          />
          <GlassSelect
            label="Proceso destino"
            onChange={(e) => setSplitProcess(e.target.value)}
            options={processOptions}
            value={splitProcess}
          />
          <GlassInput
            label="Notas"
            onChange={(e) => setSplitNotes(e.target.value)}
            value={splitNotes}
          />
          <div className="modal-actions">
            <GlassButton onClick={() => setSplitTarget(null)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Dividir
            </GlassButton>
          </div>
        </form>
      </GlassModal>

      {/* Modal: Reasignar Tiempo Muerto */}
      <GlassModal
        onClose={() => setIdleTarget(null)}
        open={Boolean(idleTarget)}
        title="Reasignar tiempo muerto"
      >
        <form className="modal-form" onSubmit={(e) => void submitIdleReassign(e)}>
          <GlassSelect
            label="Cliente"
            onChange={(e) => setIdleClientId(e.target.value)}
            options={clientOptions}
            placeholder="Sin clasificar"
            value={idleClientId}
          />
          <GlassSelect
            label="Proceso"
            onChange={(e) => setIdleProcess(e.target.value)}
            options={processOptions}
            value={idleProcess}
          />
          <GlassInput
            label="Motivo / Descripción"
            onChange={(e) => setIdleNotes(e.target.value)}
            placeholder="Ej. Llamada o junta presencial"
            value={idleNotes}
          />
          <div className="modal-actions">
            <GlassButton onClick={() => setIdleTarget(null)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Registrar tiempo
            </GlassButton>
          </div>
        </form>
      </GlassModal>

      {/* Modal: Cerrar Corte de Día */}
      <GlassModal
        onClose={() => setCutOpen(false)}
        open={cutOpen}
        title={`Cerrar corte del ${selectedDay}`}
      >
        <form className="modal-form" onSubmit={(e) => void submitCloseCut(e)}>
          <p className="muted-text">
            Al cerrar el corte se confirmarán todos los bloques pendientes del día y quedará
            habilitado para auditoría de coordinador/administrador.
          </p>
          <GlassInput
            label="Observaciones de cierre (opcional)"
            onChange={(e) => setCutNotes(e.target.value)}
            placeholder="Ej. Jornada conciliada sin pendientes"
            value={cutNotes}
          />
          <div className="modal-actions">
            <GlassButton onClick={() => setCutOpen(false)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Confirmar y cerrar día
            </GlassButton>
          </div>
        </form>
      </GlassModal>
    </section>
  )
}
