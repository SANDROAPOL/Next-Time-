import {
  Calendar,
  ChevronLeft,
  ChevronRight,
  Edit3,
  Lock,
  Search,
  ShieldAlert,
  ShieldCheck,
  Users,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassInput } from '../components/ui/GlassInput'
import { GlassModal } from '../components/ui/GlassModal'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import {
  fetchClients,
  fetchProcesses,
  fetchTeamDay,
  fetchTeamUserDay,
  patchBlock,
} from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import type { Client, DaySummaryResponse, TeamDayMember, TimeBlock } from '../types/api'
import { fluentColorFor, initialsFor, shiftIsoDay } from '../utils/fluentColors'
import { formatHM, formatShortTimestamp, todayIso, yesterdayIso } from '../utils/formatTime'

type AuditFilter = 'all' | 'open' | 'closed' | 'pending'

const ROLE_LABELS: Record<string, string> = {
  contador: 'Contador',
  coordinador: 'Coordinador',
  admin: 'Administrador',
}

export function TeamAuditPage() {
  const token = useSessionStore((s) => s.token)
  const initialized = useSessionStore((s) => s.initialized)
  const currentUser = useSessionStore((s) => s.currentUser)
  const addToast = useToastStore((s) => s.addToast)

  const role = currentUser?.role || 'contador'
  const canAccessAudit = role === 'coordinador' || role === 'admin'

  const [selectedDay, setSelectedDay] = useState<string>(yesterdayIso())
  const [members, setMembers] = useState<TeamDayMember[]>([])
  const [selectedMemberId, setSelectedMemberId] = useState<number | null>(null)
  const [selectedDetail, setSelectedDetail] = useState<DaySummaryResponse | null>(null)
  const [clients, setClients] = useState<Client[]>([])
  const [processes, setProcesses] = useState<string[]>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)

  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState<AuditFilter>('all')

  const [editBlock, setEditBlock] = useState<TimeBlock | null>(null)
  const [editHours, setEditHours] = useState('0')
  const [editMinutes, setEditMinutes] = useState('0')
  const [editNotes, setEditNotes] = useState('')

  const inspectUser = useCallback(
    async (targetUserId: number) => {
      setSelectedMemberId(targetUserId)
      setBusy(true)
      try {
        const detail = await fetchTeamUserDay(targetUserId, selectedDay)
        setSelectedDetail(detail)
      } finally {
        setBusy(false)
      }
    },
    [selectedDay],
  )

  const loadTeam = useCallback(async () => {
    if (!token || !canAccessAudit) return
    setLoading(true)
    try {
      const [teamRes, clientsRes, procsRes] = await Promise.all([
        fetchTeamDay(selectedDay),
        fetchClients(),
        fetchProcesses(),
      ])
      setMembers(teamRes)
      setClients(clientsRes)
      setProcesses(procsRes)
      const firstInspectable = teamRes.find((m) => m.can_inspect)
      if (firstInspectable) {
        setSelectedMemberId(firstInspectable.user_id)
        const detail = await fetchTeamUserDay(firstInspectable.user_id, selectedDay)
        setSelectedDetail(detail)
      } else {
        setSelectedMemberId(teamRes[0]?.user_id ?? null)
        setSelectedDetail(null)
      }
    } finally {
      setLoading(false)
    }
  }, [canAccessAudit, selectedDay, token])

  useEffect(() => {
    if (initialized) void loadTeam()
  }, [initialized, loadTeam])

  const refreshDetail = async () => {
    if (!selectedDetail) return
    await inspectUser(selectedDetail.user_id)
    setMembers(await fetchTeamDay(selectedDay))
  }

  const handleAdminReassign = async (block: TimeBlock, clientId: string, process: string) => {
    setBusy(true)
    try {
      await patchBlock(block.id, {
        client_id: clientId ? Number(clientId) : null,
        process,
        reassign: true,
      })
      addToast({ kind: 'success', title: 'Bloque actualizado por administrador' })
      await refreshDetail()
    } finally {
      setBusy(false)
    }
  }

  const openAdminTime = (b: TimeBlock) => {
    const mins = Math.max(0, Math.round(b.total_seconds / 60))
    setEditBlock(b)
    setEditHours(String(Math.floor(mins / 60)))
    setEditMinutes(String(mins % 60))
    setEditNotes('')
  }

  const submitAdminTime = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editBlock) return
    const totalSec = Math.max(
      0,
      (Number(editHours || 0) * 60 + Number(editMinutes || 0)) * 60,
    )
    setBusy(true)
    try {
      await patchBlock(editBlock.id, {
        total_seconds: totalSec,
        notes: editNotes.trim() || undefined,
      })
      setEditBlock(null)
      addToast({ kind: 'success', title: 'Duración ajustada' })
      await refreshDetail()
    } finally {
      setBusy(false)
    }
  }

  const filteredMembers = useMemo(() => {
    const q = search.trim().toLowerCase()
    return members.filter((m) => {
      if (filter === 'open' && m.closed) return false
      if (filter === 'closed' && !m.closed) return false
      if (filter === 'pending') {
        const hasPending =
          (m.total_seconds ?? 0) > (m.confirmed_seconds ?? 0) || !m.closed
        if (!hasPending) return false
      }
      if (!q) return true
      return (
        m.name.toLowerCase().includes(q) ||
        m.username.toLowerCase().includes(q) ||
        (ROLE_LABELS[m.role] || m.role).toLowerCase().includes(q)
      )
    })
  }, [filter, members, search])

  const miniDonut = useMemo(() => {
    const blocks = selectedDetail?.blocks || []
    const map = new Map<string, number>()
    for (const b of blocks) {
      if (b.status === 'discarded' || b.total_seconds <= 0) continue
      const key = b.client_name || 'Sin asignar'
      map.set(key, (map.get(key) || 0) + b.total_seconds)
    }
    return Array.from(map.entries())
      .map(([name, seconds]) => ({
        name,
        seconds,
        color: fluentColorFor(name),
      }))
      .sort((a, b) => b.seconds - a.seconds)
  }, [selectedDetail])

  if (!canAccessAudit) {
    return (
      <section className="fl-page">
        <div className="fl-card fl-card--pad">
          <EmptyState
            description="Solo los roles Coordinador (solo lectura) y Administrador (edición) pueden auditar las jornadas del equipo tras el cierre del día."
            icon={<ShieldAlert size={24} />}
            title="Acceso restringido"
          />
        </div>
      </section>
    )
  }

  const selectedMember = members.find((m) => m.user_id === selectedMemberId) ?? null
  const canEditDetail = Boolean(selectedDetail?.can_edit && role === 'admin')
  const openCount = members.filter((m) => !m.closed).length
  const closedCount = members.length - openCount
  const detailBlocks = selectedDetail?.blocks || []
  const confirmedCount = detailBlocks.filter((b) => b.status === 'confirmed').length
  const pendingCount = detailBlocks.filter((b) => b.status !== 'confirmed' && b.status !== 'discarded').length

  return (
    <section className="fl-page">
      <header className="fl-subhead">
        <div className="fl-subhead-title">
          <h1>Auditoría de Equipo</h1>
          <p className="fl-subtitle">
            Revisión de jornadas, estado de cortes y ajustes por administrador (nunca en tiempo real).
          </p>
        </div>

        <div className="fl-subhead-actions">
          <div className="fl-date-nav">
            <button
              aria-label="Día anterior"
              className="fl-icon-btn"
              onClick={() => setSelectedDay((d) => shiftIsoDay(d, -1))}
              type="button"
            >
              <ChevronLeft size={15} />
            </button>
            <Calendar aria-hidden="true" size={14} style={{ color: 'var(--fl-text-muted)', marginLeft: 4 }} />
            <input
              aria-label="Fecha a auditar"
              onChange={(e) => e.target.value && setSelectedDay(e.target.value)}
              type="date"
              value={selectedDay}
            />
            <button
              aria-label="Día siguiente"
              className="fl-icon-btn"
              onClick={() => setSelectedDay((d) => shiftIsoDay(d, 1))}
              type="button"
            >
              <ChevronRight size={15} />
            </button>
          </div>
          <span className="fl-badge">
            <ShieldCheck size={13} />
            {role === 'admin' ? 'Vista Admin' : 'Solo lectura'}
          </span>
        </div>
      </header>

      {loading ? (
        <div className="fl-card fl-card--pad">
          <SkeletonLoader lines={5} />
        </div>
      ) : members.length === 0 ? (
        <div className="fl-card fl-card--pad">
          <EmptyState
            description="No se encontraron colaboradores activos."
            icon={<Users size={24} />}
            title="Sin equipo"
          />
        </div>
      ) : (
        <div className="fl-master-detail">
          {/* COLUMNA IZQUIERDA: Lista de miembros */}
          <div className="fl-card">
            <div style={{ padding: '12px 14px', borderBottom: '1px solid var(--fl-divider)', display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="fl-search-wrap">
                <Search aria-hidden="true" className="fl-search-icon" size={15} />
                <input
                  aria-label="Buscar miembro"
                  className="fl-input fl-search-input"
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Buscar contador o miembro..."
                  type="search"
                  value={search}
                />
              </div>

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, flexWrap: 'wrap' }}>
                <div className="fl-segmented">
                  {(
                    [
                      ['all', 'Todos'],
                      ['open', 'Abierto'],
                      ['closed', 'Cerrado'],
                      ['pending', 'Pendientes'],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      className={`fl-seg-btn${filter === key ? ' fl-seg-btn--active' : ''}`}
                      key={key}
                      onClick={() => setFilter(key)}
                      type="button"
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <span className="tnum" style={{ fontSize: 12, color: 'var(--fl-text-muted)' }}>
                  {filteredMembers.length} miembros
                </span>
              </div>
            </div>

            <div className="fl-list" style={{ maxHeight: 650, overflowY: 'auto' }}>
              {filteredMembers.map((m) => {
                const isSelected = m.user_id === selectedMemberId
                const color = fluentColorFor(m.name)
                const totalSec = m.total_seconds ?? 0
                const confSec = m.confirmed_seconds ?? 0
                const pct = totalSec > 0 ? Math.min(100, Math.round((confSec / totalSec) * 100)) : 0

                return (
                  <button
                    className={`fl-list-row fl-list-row--clickable${isSelected ? ' fl-list-row--selected' : ''}`}
                    disabled={!m.can_inspect || busy}
                    key={m.user_id}
                    onClick={() => void inspectUser(m.user_id)}
                    style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8, opacity: m.can_inspect ? 1 : 0.72 }}
                    type="button"
                  >
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                        <span className="fl-monogram" style={{ background: `${color}1A`, color }}>
                          {initialsFor(m.name)}
                        </span>
                        <div style={{ minWidth: 0 }}>
                          <div style={{ fontWeight: 600, fontSize: 13.5, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {m.name}
                          </div>
                          <div style={{ fontSize: 12, color: 'var(--fl-text-muted)' }}>
                            {ROLE_LABELS[m.role] || m.role}
                          </div>
                        </div>
                      </div>

                      {m.auto_closed ? (
                        <span className="fl-badge fl-badge--amber">
                          <Lock size={11} />
                          Cerrado 23:59
                        </span>
                      ) : m.closed ? (
                        <span className="fl-badge fl-badge--green">Corte cerrado</span>
                      ) : (
                        <span className="fl-badge fl-badge--amber">
                          {selectedDay < todayIso() ? 'Corte abierto' : 'En curso'}
                        </span>
                      )}
                    </div>

                    {m.can_inspect && m.total_seconds !== null ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11.5, color: 'var(--fl-text-muted)' }}>
                          <span>Progreso confirmado</span>
                          <span className="tnum">
                            {formatHM(confSec)} / {formatHM(totalSec)}
                          </span>
                        </div>
                        <div className="fl-progress-track">
                          <div className="fl-progress-fill" style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    ) : (
                      <div style={{ fontSize: 12, color: 'var(--fl-text-muted)' }}>
                        Oculto hasta cierre de jornada
                      </div>
                    )}
                  </button>
                )
              })}
            </div>

            <div className="fl-card-foot">
              <span>{openCount} abiertos · {closedCount} cerrados</span>
            </div>
          </div>

          {/* COLUMNA DERECHA: Inspector del día */}
          <div className="fl-col-stack">
            {!selectedDetail ? (
              <div className="fl-card fl-card--pad">
                <EmptyState
                  description={
                    selectedMember && !selectedMember.can_inspect
                      ? 'Este colaborador aún tiene su jornada en curso. Podrás revisarla cuando cierre su corte.'
                      : 'Selecciona un miembro del equipo para inspeccionar sus bloques.'
                  }
                  icon={<Lock size={24} />}
                  title={selectedMember && !selectedMember.can_inspect ? 'Jornada protegida hasta el cierre' : 'Selecciona un colaborador'}
                />
              </div>
            ) : (
              <>
                {/* Summary Card con KPIs + Mini Donut */}
                <div
                  className="fl-card fl-card--pad"
                  style={{ display: 'grid', gridTemplateColumns: 'minmax(240px, 1.2fr) minmax(240px, 1fr)', gap: 16, alignItems: 'center' }}
                >
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                      <span
                        className="fl-monogram"
                        style={{
                          width: 42,
                          height: 42,
                          fontSize: 14,
                          background: `${fluentColorFor(selectedDetail.user?.name)}1A`,
                          color: fluentColorFor(selectedDetail.user?.name),
                        }}
                      >
                        {initialsFor(selectedDetail.user?.name)}
                      </span>
                      <div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <h2 style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>
                            {selectedDetail.user?.name || `Usuario #${selectedDetail.user_id}`}
                          </h2>
                          <span className={`fl-badge${selectedDetail.closed ? ' fl-badge--green' : ' fl-badge--amber'}`}>
                            {selectedDetail.closed ? 'Corte cerrado' : 'Corte abierto'}
                          </span>
                        </div>
                        <small style={{ color: 'var(--fl-text-muted)', fontSize: 12.5 }}>
                          {ROLE_LABELS[selectedDetail.user?.role || ''] || 'Colaborador'} · {selectedDetail.day}
                        </small>
                      </div>
                    </div>

                    <div className="fl-kpi-grid fl-kpi-grid--3">
                      <div style={{ padding: '10px 12px', borderRadius: 6, background: 'var(--fl-surface-alt)', border: '1px solid var(--fl-border)' }}>
                        <span style={{ display: 'block', fontSize: 11.5, color: 'var(--fl-text-muted)' }}>Total</span>
                        <strong className="tnum" style={{ fontSize: 16 }}>{formatHM(selectedDetail.totals.tracked)}</strong>
                      </div>
                      <div style={{ padding: '10px 12px', borderRadius: 6, background: 'var(--fl-accent-soft)', border: '1px solid var(--fl-accent-border)' }}>
                        <span style={{ display: 'block', fontSize: 11.5, color: 'var(--fl-accent)' }}>Confirmado</span>
                        <strong className="tnum" style={{ fontSize: 16, color: 'var(--fl-accent)' }}>
                          {formatHM(selectedDetail.totals.confirmed)}
                        </strong>
                      </div>
                      <div style={{ padding: '10px 12px', borderRadius: 6, background: 'var(--fl-amber-bg)', border: '1px solid var(--fl-amber-border)' }}>
                        <span style={{ display: 'block', fontSize: 11.5, color: 'var(--fl-amber)' }}>Pendiente</span>
                        <strong className="tnum" style={{ fontSize: 16, color: 'var(--fl-amber)' }}>
                          {formatHM(selectedDetail.totals.pending + selectedDetail.totals.unclassified)}
                        </strong>
                      </div>
                    </div>
                  </div>

                  {/* Mini Donut */}
                  <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
                    <div style={{ position: 'relative', width: 120, height: 120, flexShrink: 0 }}>
                      <ResponsiveContainer>
                        <PieChart>
                          <Pie
                            cx="50%"
                            cy="50%"
                            data={miniDonut.length ? miniDonut : [{ name: 'Vacío', seconds: 1, color: '#E5E5E5' }]}
                            dataKey="seconds"
                            innerRadius={38}
                            outerRadius={54}
                            paddingAngle={2}
                            strokeWidth={0}
                          >
                            {(miniDonut.length ? miniDonut : [{ name: 'Vacío', seconds: 1, color: '#E5E5E5' }]).map((s) => (
                              <Cell fill={s.color} key={s.name} />
                            ))}
                          </Pie>
                          <Tooltip formatter={(val) => formatHM(Number(val))} />
                        </PieChart>
                      </ResponsiveContainer>
                      <div className="fl-donut-center">
                        <strong style={{ fontSize: 13 }}>{formatHM(selectedDetail.totals.tracked)}</strong>
                      </div>
                    </div>
                    <div style={{ flex: 1, minWidth: 140, display: 'flex', flexDirection: 'column', gap: 5 }}>
                      <strong style={{ fontSize: 12.5 }}>Distribución por cliente</strong>
                      {miniDonut.slice(0, 4).map((s) => (
                        <div key={s.name} style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, fontSize: 12 }}>
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                            <span className="fl-dot" style={{ background: s.color }} />
                            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{s.name}</span>
                          </span>
                          <span className="tnum" style={{ color: 'var(--fl-text-muted)', flexShrink: 0 }}>
                            {formatHM(s.seconds)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>

                {/* Tabla / Lista de bloques del miembro */}
                <div className="fl-card">
                  <div className="fl-card-head">
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <h3>Bloques registrados del día</h3>
                        <span className="fl-badge tnum">{detailBlocks.length} bloques</span>
                      </div>
                      <p>
                        {canEditDetail
                          ? 'Controles de reasignación activos para Admin'
                          : 'Vista de solo lectura (Coordinador)'}
                      </p>
                    </div>
                  </div>

                  {detailBlocks.length === 0 ? (
                    <div className="fl-card--pad">
                      <EmptyState
                        description="Este colaborador no registró bloques en la fecha seleccionada."
                        icon={<Users size={22} />}
                        title="Sin bloques"
                      />
                    </div>
                  ) : (
                    <div className="fl-table-wrap">
                      <table className="fl-table">
                        <thead>
                          <tr>
                            <th>Horario</th>
                            <th>Duración</th>
                            <th>Estado</th>
                            <th>Cliente</th>
                            <th>Proceso</th>
                            {canEditDetail && <th style={{ width: 92 }}>Acción</th>}
                          </tr>
                        </thead>
                        <tbody>
                          {detailBlocks.map((b) => {
                            const isPending = b.status !== 'confirmed' && b.status !== 'discarded'
                            return (
                              <tr
                                key={b.id}
                                style={{
                                  background: isPending ? 'var(--fl-amber-bg)' : undefined,
                                }}
                              >
                                <td className="tnum" style={{ whiteSpace: 'nowrap', color: 'var(--fl-text-secondary)' }}>
                                  {b.first_start
                                    ? `${formatShortTimestamp(b.first_start)} – ${formatShortTimestamp(b.last_end)}`
                                    : 'Manual'}
                                </td>
                                <td className="tnum" style={{ fontWeight: 600 }}>
                                  {formatHM(b.total_seconds)}
                                </td>
                                <td>
                                  {b.status === 'confirmed' ? (
                                    <span className="fl-badge fl-badge--green">● Confirmado</span>
                                  ) : b.status === 'discarded' ? (
                                    <span className="fl-badge">Descartado</span>
                                  ) : (
                                    <span className="fl-badge fl-badge--amber">● Pendiente</span>
                                  )}
                                </td>
                                <td>
                                  {canEditDetail ? (
                                    <select
                                      aria-label={`Cliente del bloque ${b.id}`}
                                      className="fl-select fl-select--sm"
                                      disabled={busy}
                                      onChange={(e) => void handleAdminReassign(b, e.target.value, b.process)}
                                      value={b.client_id !== null ? String(b.client_id) : ''}
                                    >
                                      <option value="">Sin asignar</option>
                                      {clients
                                        .filter((c) => Boolean(c.active))
                                        .map((c) => (
                                          <option key={c.id} value={String(c.id)}>
                                            {c.name}
                                          </option>
                                        ))}
                                    </select>
                                  ) : (
                                    <span>{b.client_name || 'Sin asignar'}</span>
                                  )}
                                </td>
                                <td>
                                  {canEditDetail ? (
                                    <select
                                      aria-label={`Proceso del bloque ${b.id}`}
                                      className="fl-select fl-select--sm"
                                      disabled={busy}
                                      onChange={(e) =>
                                        void handleAdminReassign(
                                          b,
                                          b.client_id !== null ? String(b.client_id) : '',
                                          e.target.value,
                                        )
                                      }
                                      value={b.process}
                                    >
                                      {processes.map((p) => (
                                        <option key={p} value={p}>
                                          {p}
                                        </option>
                                      ))}
                                    </select>
                                  ) : (
                                    <span>{b.process}</span>
                                  )}
                                </td>
                                {canEditDetail && (
                                  <td>
                                    <button
                                      className="fl-btn fl-btn--sm"
                                      disabled={busy}
                                      onClick={() => openAdminTime(b)}
                                      type="button"
                                    >
                                      <Edit3 size={13} />
                                      <span>Editar</span>
                                    </button>
                                  </td>
                                )}
                              </tr>
                            )
                          })}
                        </tbody>
                      </table>
                    </div>
                  )}

                  <div className="fl-card-foot">
                    <span>
                      {confirmedCount} confirmados · {pendingCount} pendientes
                    </span>
                    <strong className="tnum" style={{ color: 'var(--fl-text)' }}>
                      {formatHM(selectedDetail.totals.tracked)} registradas
                    </strong>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* Modal edición Admin */}
      <GlassModal
        onClose={() => setEditBlock(null)}
        open={Boolean(editBlock)}
        title="Ajustar duración (Administrador)"
      >
        <form className="modal-form" onSubmit={(e) => void submitAdminTime(e)}>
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
          <GlassInput
            label="Motivo del ajuste"
            onChange={(e) => setEditNotes(e.target.value)}
            placeholder="Ej. Corrección validada con coordinador"
            value={editNotes}
          />
          <div className="modal-actions">
            <GlassButton onClick={() => setEditBlock(null)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Guardar ajuste
            </GlassButton>
          </div>
        </form>
      </GlassModal>
    </section>
  )
}
