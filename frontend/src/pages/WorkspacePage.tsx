import { useCallback, useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Clock3,
  Lock,
  Merge,
  Phone,
  Plus,
  RefreshCw,
  Scissors,
  Trash2,
} from 'lucide-react'
import { ToolChip, ToolChips, isSystemTool } from '../components/ToolIcon'
import { DayDonut, buildSlices, sliceKey, type DonutMode } from '../components/ledger/DayDonut'
import { DayRibbon } from '../components/ledger/DayRibbon'
import { CountUp } from '../components/motion/CountUp'
import { inkFor } from '../utils/ledgerColors'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassCard } from '../components/ui/GlassCard'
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
import {
  formatClockHM,
  formatHM,
  formatShortTimestamp,
  todayIso,
} from '../utils/formatTime'

/** "Miércoles 3 de diciembre" */
function longDay(day: string): string {
  const d = new Date(`${day}T12:00:00`)
  const s = d.toLocaleDateString('es-MX', { weekday: 'long', day: 'numeric', month: 'long' })
  return s.charAt(0).toUpperCase() + s.slice(1)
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

  const [selectedIds, setSelectedIds] = useState<number[]>([])
  const [expandedIds, setExpandedIds] = useState<number[]>([])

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

  const [chartMode, setChartMode] = useState<DonutMode>('client')
  const [chartFilter, setChartFilter] = useState<string | null>(null)
  const [cutOpen, setCutOpen] = useState(false)
  const [cutNotes, setCutNotes] = useState('')

  /** silent = actualización automática: sin pantalla de carga y sin perder la selección. */
  const loadAll = useCallback(async (silent = false) => {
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
  }, [selectedDay, token])

  useEffect(() => {
    if (initialized) {
      void loadAll()
    }
  }, [initialized, loadAll])

  useEffect(() => setChartFilter(null), [selectedDay])

  // Tiempo real: el día de hoy se refresca solo cada 10 s, salvo mientras se edita algo
  const editing =
    manualOpen || editBlock !== null || splitTarget !== null || idleTarget !== null || cutOpen || busy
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

  const runAction = async (fn: () => Promise<void>, successTitle?: string) => {
    setBusy(true)
    try {
      await fn()
      if (successTitle) {
        addToast({ kind: 'success', title: successTitle })
      }
      await loadAll()
    } catch {
      // toast ya emitido por apiRequest
    } finally {
      setBusy(false)
    }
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

  const openManualModal = () => {
    setManualClientId(activeClients[0] ? String(activeClients[0].id) : '')
    setManualProcess(processes[0] || 'Llamadas y Reuniones')
    setManualHours('0')
    setManualMinutes('30')
    setManualPhone(false)
    setManualNotes('')
    setManualDay(selectedDay)
    setManualOpen(true)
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
  const slices = buildSlices(blocks, chartMode)
  const shownBlocks = chartFilter ? blocks.filter((b) => sliceKey(b, chartMode) === chartFilter) : blocks

  return (
    <section className="page-stack">
      <header className="ledger-head">
        <div>
          <h1 className="ledger-title">Mi día</h1>
          <p className="ledger-date">
            {longDay(selectedDay)}
            {currentUser?.name ? ` · ${currentUser.name}` : ''}
          </p>
        </div>
        <div className="ledger-total">
          <small>Total del día</small>
          <strong>
            <CountUp format={formatClockHM} value={totals.tracked} />
          </strong>
        </div>
      </header>

      <div className="ledger-controls">

        <div className="day-controls">
          <input
            aria-label="Fecha de jornada"
            className="glass-input day-picker"
            onChange={(e) => setSelectedDay(e.target.value)}
            type="date"
            value={selectedDay}
          />
          <GlassButton
            disabled={busy || loading}
            icon={<RefreshCw aria-hidden="true" size={15} />}
            onClick={() => void loadAll()}
            size="sm"
          >
            Actualizar
          </GlassButton>
          {dayData?.auto_closed ? (
            <span className="status-pill status-pill--auto">
              <Lock aria-hidden="true" size={13} />
              Cerrado 23:59 · por completar
            </span>
          ) : dayData?.closed ? (
            <span className="status-pill status-pill--closed">
              <Lock aria-hidden="true" size={13} />
              Corte cerrado
            </span>
          ) : (
            <span className="status-pill status-pill--open">
              Jornada abierta
            </span>
          )}
        </div>
      </div>

      {pendingCuts.length > 0 && (
        <GlassCard className="alert-banner alert-banner--warn" padding="sm">
          <div className="alert-banner-row">
            <div className="alert-banner-copy">
              <AlertTriangle aria-hidden="true" size={18} />
              <span>
                {pendingCuts.length === 1 ? 'Un día anterior se cerró solo' : `${pendingCuts.length} días anteriores se cerraron solos`} a
                las 23:59. Llena tus tiempos muertos y completa el corte:
              </span>
            </div>
            <div className="alert-banner-chips">
              {pendingCuts.map((d) => (
                <GlassButton
                  key={d}
                  onClick={() => setSelectedDay(d)}
                  size="sm"
                  variant={d === selectedDay ? 'primary' : 'ghost'}
                >
                  {new Date(`${d}T12:00:00`).toLocaleDateString('es-MX', { day: 'numeric', month: 'short' })}
                </GlassButton>
              ))}
            </div>
          </div>
        </GlassCard>
      )}

      {dayData?.auto_closed && (
        <GlassCard className="alert-banner alert-banner--info" padding="sm">
          <div className="alert-banner-copy">
            <Lock aria-hidden="true" size={18} />
            <span>
              Este día no se cerró a tiempo y se cerró automáticamente a las <strong>23:59</strong>. Nada se ha
              confirmado todavía: revisa tus bloques, justifica los tiempos muertos y asigna cliente a lo pendiente; al
              pulsar <strong>Completar corte</strong> se valida todo.
            </span>
          </div>
        </GlassCard>
      )}

      {loading ? (
        <GlassCard padding="md">
          <SkeletonLoader lines={5} />
        </GlassCard>
      ) : !dayData ? (
        <GlassCard padding="lg">
          <EmptyState
            description="No se pudo leer tu día. Revisa la conexión e intenta de nuevo."
            icon={<Clock3 size={24} />}
            title="Sin datos disponibles"
          />
        </GlassCard>
      ) : (
        <>
          <DayRibbon
            blocks={blocks}
            day={selectedDay}
            deadTimes={deadTimes}
            isToday={selectedDay === todayIso()}
            timeline={dayData.timeline ?? []}
          />
          <dl className="ledger-sums">
            <div>
              <dt>Confirmado</dt>
              <dd>
                <CountUp format={formatClockHM} value={totals.confirmed} />
              </dd>
            </div>
            <div>
              <dt>Por revisar</dt>
              <dd>
                <CountUp format={formatClockHM} value={totals.pending} />
              </dd>
            </div>
            <div className={totals.unclassified > 0 ? 'ledger-sums--alert' : undefined}>
              <dt>Sin cliente</dt>
              <dd>
                <CountUp format={formatClockHM} value={totals.unclassified} />
              </dd>
            </div>
            {deadTimes.length > 0 && (
              <div className="ledger-sums--alert">
                <dt>Fuera de la computadora, sin explicar</dt>
                <dd>
                  <mark className="marker">
                    {formatClockHM(deadTimes.reduce((acc, d) => acc + d.seconds, 0))}
                  </mark>
                </dd>
              </div>
            )}
          </dl>

          {slices.length > 0 && (
            <DayDonut
              filter={chartFilter}
              mode={chartMode}
              onFilter={setChartFilter}
              onMode={setChartMode}
              slices={slices}
              total={totals.tracked}
            />
          )}

          {deadTimes.length > 0 && (
            <GlassCard className="dead-times-card" padding="md">
              <div className="section-heading">
                <div>
                  <h3>Tiempos muertos e inactividad ({deadTimes.length})</h3>
                  <p>Justifica o descarta cada lapso antes de cerrar el corte del día.</p>
                </div>
              </div>
              <div className="dead-times-list">
                {deadTimes.map((idle) => {
                  const mins = Math.max(1, Math.round(idle.seconds / 60))
                  return (
                    <div className="dead-time-row" key={idle.id}>
                      <div className="dead-time-info">
                        <span className="badge-pill">
                          {idle.source === 'gap' ? 'Hueco detectado' : 'Inactividad'}
                        </span>
                        <strong>{mins} min</strong>
                        <span className="muted-text">
                          {formatShortTimestamp(idle.start_ts)} – {formatShortTimestamp(idle.end_ts)}
                        </span>
                      </div>
                      <div className="dead-time-actions">
                        <GlassButton
                          disabled={!canEdit || busy}
                          onClick={() =>
                            void runAction(
                              () => resolveIdle(idle.id, { action: 'discard' }).then(() => undefined),
                              'Tiempo muerto descartado',
                            )
                          }
                          size="sm"
                        >
                          Descartar
                        </GlassButton>
                        <GlassButton
                          disabled={!canEdit || busy}
                          onClick={() =>
                            void runAction(
                              () => resolveIdle(idle.id, { action: 'keep' }).then(() => undefined),
                              'Tiempo mantenido en actividad previa',
                            )
                          }
                          size="sm"
                        >
                          Mantener previo
                        </GlassButton>
                        <GlassButton
                          disabled={!canEdit || busy}
                          icon={<Phone aria-hidden="true" size={14} />}
                          onClick={() => openIdleReassign(idle)}
                          size="sm"
                          variant="primary"
                        >
                          Reasignar
                        </GlassButton>
                      </div>
                    </div>
                  )
                })}
              </div>
            </GlassCard>
          )}

          <GlassCard padding="md">
            <div className="toolbar-row">
              <div className="toolbar-group">
                <GlassButton
                  disabled={!canEdit || busy}
                  icon={<Plus aria-hidden="true" size={15} />}
                  onClick={openManualModal}
                  size="sm"
                  variant="primary"
                >
                  Actividad manual
                </GlassButton>
                <GlassButton
                  disabled={!canEdit || busy || selectedIds.length < 2}
                  icon={<Merge aria-hidden="true" size={15} />}
                  onClick={() =>
                    void runAction(
                      () => mergeBlocks(selectedIds).then(() => undefined),
                      'Bloques fusionados',
                    )
                  }
                  size="sm"
                >
                  Fusionar ({selectedIds.length})
                </GlassButton>
                <GlassButton
                  disabled={!canEdit || busy || selectedIds.length === 0}
                  icon={<Check aria-hidden="true" size={15} />}
                  onClick={() =>
                    void runAction(
                      () => confirmBlocks(selectedIds).then(() => undefined),
                      'Bloques confirmados',
                    )
                  }
                  size="sm"
                >
                  Confirmar
                </GlassButton>
                <GlassButton
                  disabled={!canEdit || busy || selectedIds.length === 0}
                  icon={<Trash2 aria-hidden="true" size={15} />}
                  onClick={() =>
                    void runAction(
                      () => discardBlocks(selectedIds).then(() => undefined),
                      'Bloques descartados',
                    )
                  }
                  size="sm"
                  variant="danger"
                >
                  Descartar
                </GlassButton>
              </div>

              <div className="toolbar-group">
                <GlassButton
                  disabled={!canEdit || busy || blocks.every((b) => b.status !== 'pending')}
                  onClick={() =>
                    void runAction(
                      () => confirmDay(selectedDay).then(() => undefined),
                      'Bloques clasificados confirmados',
                    )
                  }
                  size="sm"
                >
                  Confirmar todo
                </GlassButton>
                {(!dayData.closed || dayData.auto_closed) && (
                  <GlassButton
                    disabled={!dayData.can_close || busy}
                    icon={<Lock aria-hidden="true" size={14} />}
                    onClick={() => setCutOpen(true)}
                    size="sm"
                    variant="primary"
                  >
                    {dayData.auto_closed ? 'Completar corte' : 'Cerrar corte de día'}
                  </GlassButton>
                )}
              </div>
            </div>

            {dayData.blocking_reasons.length > 0 && (!dayData.closed || dayData.auto_closed) && (
              <div className="blocking-reasons">
                {dayData.blocking_reasons.map((reason) => (
                  <span key={reason}>• {reason}</span>
                ))}
              </div>
            )}

            {blocks.length === 0 ? (
              <EmptyState
                description="Todavía no hay actividad en esta fecha. El agente la irá registrando; también puedes agregar tiempo manual."
                icon={<Clock3 size={24} />}
                title="Sin bloques en este día"
              />
            ) : (
              <div className="table-scroll">
                <table className="tt-table">
                  <thead>
                    <tr>
                      <th style={{ width: 32 }} />
                      <th style={{ width: 28 }} />
                      <th>Cliente</th>
                      <th>Proceso / Tarea</th>
                      <th>Trazabilidad</th>
                      <th>Tiempo</th>
                      <th>Origen / Estado</th>
                      <th style={{ width: 90 }}>Acciones</th>
                    </tr>
                  </thead>
                  <tbody>
                    {shownBlocks.map((b) => {
                      const isExpanded = expandedIds.includes(b.id)
                      const isEditable = canEdit && b.status === 'pending'
                      const isUnclassified = b.client_id === null && b.status !== 'discarded'
                      return (
                        <BlockRows
                          b={b}
                          busy={busy}
                          clientOptions={clientOptions}
                          isEditable={isEditable}
                          isExpanded={isExpanded}
                          isSelected={selectedIds.includes(b.id)}
                          isUnclassified={isUnclassified}
                          key={b.id}
                          onEditTime={() => openEditTimeModal(b)}
                          onReassign={(cid, proc) => void handleReassign(b, cid, proc)}
                          onSplit={() => openSplitModal(b)}
                          onToggleExpand={() => toggleExpand(b.id)}
                          onToggleSelect={() => toggleSelect(b.id)}
                          processOptions={processOptions}
                        />
                      )
                    })}
                  </tbody>
                  <tfoot>
                    <tr className="ledger-sum-row">
                      <td colSpan={5}>Suma del día</td>
                      <td>
                        <span className="ledger-double">{formatClockHM(totals.tracked)}</span>
                      </td>
                      <td colSpan={2} />
                    </tr>
                  </tfoot>
                </table>
              </div>
            )}
          </GlassCard>
        </>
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

interface BlockRowsProps {
  b: TimeBlock
  busy: boolean
  isSelected: boolean
  isExpanded: boolean
  isEditable: boolean
  isUnclassified: boolean
  clientOptions: { label: string; value: string }[]
  processOptions: { label: string; value: string }[]
  onToggleSelect: () => void
  onToggleExpand: () => void
  onReassign: (clientId: string, process: string) => void
  onEditTime: () => void
  onSplit: () => void
}

function BlockRows({
  b,
  busy,
  clientOptions,
  isEditable,
  isExpanded,
  isSelected,
  isUnclassified,
  onEditTime,
  onReassign,
  onSplit,
  onToggleExpand,
  onToggleSelect,
  processOptions,
}: BlockRowsProps) {
  return (
    <>
      <tr className={`tt-row tt-row--${b.status}`}>
        <td>
          <input
            aria-label={`Seleccionar bloque ${b.id}`}
            checked={isSelected}
            disabled={!isEditable}
            onChange={onToggleSelect}
            type="checkbox"
          />
        </td>
        <td>
          <button
            aria-label={isExpanded ? 'Ocultar detalle' : 'Mostrar detalle'}
            className="icon-button"
            onClick={onToggleExpand}
            type="button"
          >
            {isExpanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
          </button>
        </td>
        <td>
          <div className="ledger-client">
          <i aria-hidden="true" className="ledger-swatch" style={{ background: inkFor(b.client_id) }} />
          <select
            aria-label={`Cliente del bloque ${b.id}`}
            className={`glass-input tt-select${isUnclassified ? ' tt-select--warn' : ''}`}
            disabled={!isEditable || busy}
            onChange={(e) => onReassign(e.target.value, b.process)}
            value={b.client_id !== null ? String(b.client_id) : ''}
          >
            <option value="">Sin clasificar</option>
            {clientOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
          </div>
        </td>
        <td>
          <select
            aria-label={`Proceso del bloque ${b.id}`}
            className="glass-input tt-select"
            disabled={!isEditable || busy}
            onChange={(e) =>
              onReassign(b.client_id !== null ? String(b.client_id) : '', e.target.value)
            }
            value={b.process}
          >
            {processOptions.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {opt.label}
              </option>
            ))}
          </select>
        </td>
        <td>
          <ToolChips tools={b.tools} />
          {b.detection && <div className="detection-caption">{b.detection}</div>}
        </td>
        <td>
          <button
            className="time-edit-btn"
            disabled={!isEditable || busy}
            onClick={onEditTime}
            title={isEditable ? 'Clic para editar duración' : undefined}
            type="button"
          >
            <strong>{formatClockHM(b.total_seconds)}</strong>
            <small>{formatHM(b.total_seconds)}</small>
          </button>
        </td>
        <td>
          <div className="status-stack">
            <span className={`origin-badge origin-badge--${b.origin}`}>{b.origin_label}</span>
            {b.status === 'confirmed' && <span className="state-text state-text--ok">Confirmado</span>}
            {b.status === 'discarded' && <span className="state-text state-text--muted">Descartado</span>}
          </div>
        </td>
        <td>
          {isEditable && (
            <GlassButton
              disabled={busy || b.total_seconds <= 60}
              icon={<Scissors aria-hidden="true" size={14} />}
              onClick={onSplit}
              size="sm"
            >
              Dividir
            </GlassButton>
          )}
        </td>
      </tr>
      {isExpanded && (
        <tr className="tt-detail-row">
          <td colSpan={8}>
            <div className="tt-detail-box">
              <div className="tt-detail-meta">
                <span>Eventos: {b.event_count}</span>
                {b.first_start && (
                  <span>
                    Horario: {formatShortTimestamp(b.first_start)} –{' '}
                    {formatShortTimestamp(b.last_end)}
                  </span>
                )}
                {b.notes && <span>Notas: {b.notes}</span>}
              </div>
              {b.files.length > 0 && (
                <ul className="tt-files-list">
                  {b.files.filter((f) => !isSystemTool(f.tool)).map((f, idx) => (
                    <li key={`${f.tool}-${f.label}-${idx}`}>
                      <ToolChip tool={f.tool} />
                      <strong>{f.label}</strong>
                      <span className="muted-text">{formatHM(f.seconds)}</span>
                      {(f.path || f.url) && (
                        <code className="file-path-code">{f.path || f.url}</code>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </td>
        </tr>
      )}
    </>
  )
}
