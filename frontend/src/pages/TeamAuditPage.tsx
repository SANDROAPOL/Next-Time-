import { useCallback, useEffect, useState } from 'react'
import { Eye, Lock, ShieldAlert, Users } from 'lucide-react'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassCard } from '../components/ui/GlassCard'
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
import { todayIso, formatClockHM, formatHM, yesterdayIso } from '../utils/formatTime'

export function TeamAuditPage() {
  const token = useSessionStore((s) => s.token)
  const initialized = useSessionStore((s) => s.initialized)
  const currentUser = useSessionStore((s) => s.currentUser)
  const addToast = useToastStore((s) => s.addToast)

  const role = currentUser?.role || 'contador'
  const canAccessAudit = role === 'coordinador' || role === 'admin'

  const [selectedDay, setSelectedDay] = useState<string>(yesterdayIso())
  const [members, setMembers] = useState<TeamDayMember[]>([])
  const [selectedDetail, setSelectedDetail] = useState<DaySummaryResponse | null>(null)
  const [clients, setClients] = useState<Client[]>([])
  const [processes, setProcesses] = useState<string[]>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)

  const [editBlock, setEditBlock] = useState<TimeBlock | null>(null)
  const [editHours, setEditHours] = useState('0')
  const [editMinutes, setEditMinutes] = useState('0')
  const [editNotes, setEditNotes] = useState('')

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
      setSelectedDetail(null)
    } finally {
      setLoading(false)
    }
  }, [canAccessAudit, selectedDay, token])

  useEffect(() => {
    if (initialized) void loadTeam()
  }, [initialized, loadTeam])

  const inspectUser = async (targetUserId: number) => {
    setBusy(true)
    try {
      const detail = await fetchTeamUserDay(targetUserId, selectedDay)
      setSelectedDetail(detail)
    } finally {
      setBusy(false)
    }
  }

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

  if (!canAccessAudit) {
    return (
      <section className="page-stack">
        <GlassCard padding="lg">
          <EmptyState
            description="Solo los roles Coordinador (solo lectura) y Administrador (edición) pueden auditar las jornadas del equipo tras el cierre del día."
            icon={<ShieldAlert size={24} />}
            title="Acceso restringido"
          />
        </GlassCard>
      </section>
    )
  }

  const canEditDetail = Boolean(selectedDetail?.can_edit && role === 'admin')

  return (
    <section className="page-stack">
      <header className="page-intro">
        <div>
          <p className="eyebrow">SUPERVISIÓN POST-CIERRE</p>
          <h2>Auditoría del equipo</h2>
          <p className="page-description">
            El rastreo de otros usuarios se habilita únicamente al cerrar su corte o en días anteriores (nunca en tiempo real).
          </p>
        </div>
        <div className="day-controls">
          <input
            aria-label="Fecha a auditar"
            className="glass-input day-picker"
            onChange={(e) => setSelectedDay(e.target.value)}
            type="date"
            value={selectedDay}
          />
          <span className="badge-pill">
            {role === 'admin' ? 'Administrador (Edición)' : 'Coordinador (Solo lectura)'}
          </span>
        </div>
      </header>

      {loading ? (
        <GlassCard padding="md">
          <SkeletonLoader lines={4} />
        </GlassCard>
      ) : members.length === 0 ? (
        <GlassCard padding="lg">
          <EmptyState
            description="No se encontraron colaboradores activos."
            icon={<Users size={24} />}
            title="Sin equipo"
          />
        </GlassCard>
      ) : (
        <GlassCard padding="md">
          <div className="table-scroll">
            <table className="tt-table">
              <thead>
                <tr>
                  <th>Usuario</th>
                  <th>Rol</th>
                  <th>Estado del corte</th>
                  <th>Total registrado</th>
                  <th>Confirmado</th>
                  <th style={{ width: 130 }}>Auditoría</th>
                </tr>
              </thead>
              <tbody>
                {members.map((m) => (
                  <tr className="tt-row" key={m.user_id}>
                    <td>
                      <strong>{m.name}</strong>
                    </td>
                    <td>
                      <span className="badge-pill">{m.role}</span>
                    </td>
                    <td>
                      {m.auto_closed ? (
                        <span className="status-pill status-pill--auto">
                          <Lock aria-hidden="true" size={12} />
                          Cerrado 23:59
                        </span>
                      ) : m.closed ? (
                        <span className="status-pill status-pill--closed">
                          <Lock aria-hidden="true" size={12} />
                          Cerrado
                        </span>
                      ) : (
                        <span className="status-pill status-pill--open">{selectedDay < todayIso() ? 'Sin cerrar' : 'En curso'}</span>
                      )}
                    </td>
                    <td>
                      {m.can_inspect && m.total_seconds !== null
                        ? formatHM(m.total_seconds)
                        : 'Oculto hasta cierre'}
                    </td>
                    <td>
                      {m.can_inspect && m.confirmed_seconds !== null
                        ? formatHM(m.confirmed_seconds)
                        : '—'}
                    </td>
                    <td>
                      <GlassButton
                        disabled={!m.can_inspect || busy}
                        icon={<Eye aria-hidden="true" size={14} />}
                        onClick={() => void inspectUser(m.user_id)}
                        size="sm"
                        variant={selectedDetail?.user_id === m.user_id ? 'primary' : 'ghost'}
                      >
                        {m.can_inspect ? 'Revisar' : 'Bloqueado'}
                      </GlassButton>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </GlassCard>
      )}

      {selectedDetail && (
        <GlassCard padding="md">
          <div className="section-heading">
            <div>
              <h3>
                Detalle de {selectedDetail.user?.name || `Usuario #${selectedDetail.user_id}`} ·{' '}
                {selectedDetail.day}
              </h3>
              <p>
                {canEditDetail
                  ? 'Modo Administrador: puedes corregir cliente, proceso o duración.'
                  : 'Modo solo lectura (Coordinador).'}
              </p>
            </div>
            <span className="badge-pill">
              Total: {formatHM(selectedDetail.totals.tracked)}
            </span>
          </div>

          {selectedDetail.blocks.length === 0 ? (
            <EmptyState
              description="Este usuario no registró bloques en la fecha seleccionada."
              icon={<Users size={22} />}
              title="Sin bloques"
            />
          ) : (
            <div className="table-scroll">
              <table className="tt-table">
                <thead>
                  <tr>
                    <th>Cliente</th>
                    <th>Proceso</th>
                    <th>Herramientas</th>
                    <th>Tiempo</th>
                    <th>Estado</th>
                  </tr>
                </thead>
                <tbody>
                  {selectedDetail.blocks.map((b) => (
                    <tr className="tt-row" key={b.id}>
                      <td>
                        {canEditDetail ? (
                          <select
                            className="glass-input tt-select"
                            disabled={busy}
                            onChange={(e) =>
                              void handleAdminReassign(b, e.target.value, b.process)
                            }
                            value={b.client_id !== null ? String(b.client_id) : ''}
                          >
                            <option value="">Sin clasificar</option>
                            {clients.map((c) => (
                              <option key={c.id} value={String(c.id)}>
                                {c.name}
                              </option>
                            ))}
                          </select>
                        ) : (
                          b.client_name || 'Sin clasificar'
                        )}
                      </td>
                      <td>
                        {canEditDetail ? (
                          <select
                            className="glass-input tt-select"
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
                          b.process
                        )}
                      </td>
                      <td>
                        <div className="tool-chips">
                          {b.tools.map((t) => (
                            <span className="tool-chip" key={t}>
                              {t}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td>
                        {canEditDetail ? (
                          <button
                            className="time-edit-btn"
                            onClick={() => {
                              const mins = Math.max(0, Math.round(b.total_seconds / 60))
                              setEditBlock(b)
                              setEditHours(String(Math.floor(mins / 60)))
                              setEditMinutes(String(mins % 60))
                              setEditNotes('')
                            }}
                            type="button"
                          >
                            <strong>{formatClockHM(b.total_seconds)}</strong>
                            <small>{formatHM(b.total_seconds)}</small>
                          </button>
                        ) : (
                          <span>
                            {formatClockHM(b.total_seconds)} ({formatHM(b.total_seconds)})
                          </span>
                        )}
                      </td>
                      <td>
                        <span className="badge-pill">{b.status}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </GlassCard>
      )}

      <GlassModal
        onClose={() => setEditBlock(null)}
        open={Boolean(editBlock)}
        title="Ajuste administrativo de tiempo"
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
            label="Nota de auditoría"
            onChange={(e) => setEditNotes(e.target.value)}
            value={editNotes}
          />
          <div className="modal-actions">
            <GlassButton onClick={() => setEditBlock(null)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Guardar
            </GlassButton>
          </div>
        </form>
      </GlassModal>
    </section>
  )
}
