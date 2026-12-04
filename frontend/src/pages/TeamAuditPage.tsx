import { AnimatePresence, motion } from 'framer-motion'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { ChevronDown, Lock, Pencil, RotateCcw, ShieldAlert, UserMinus, UserPlus, Users } from 'lucide-react'
import { DayRibbon } from '../components/ledger/DayRibbon'
import { CountUp } from '../components/motion/CountUp'
import { MemberForm } from '../components/team/MemberForm'
import { ToolChip, ToolChips, isSystemTool } from '../components/ToolIcon'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassInput } from '../components/ui/GlassInput'
import { GlassModal } from '../components/ui/GlassModal'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import {
  createUser,
  deactivateUser,
  fetchClients,
  fetchProcesses,
  fetchTeamDay,
  fetchTeamUserDay,
  fetchUsers,
  patchBlock,
  updateUser,
} from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import type { Client, DaySummaryResponse, TeamDayMember, TeamUser, TimeBlock, UserInput, UserPatch } from '../types/api'
import { formatClockHM, formatHM, todayIso, yesterdayIso } from '../utils/formatTime'
import { inkFor } from '../utils/ledgerColors'

const ROLE_LABEL: Record<string, string> = {
  contador: 'Contador(a)',
  coordinador: 'Coordinador(a)',
  admin: 'Administrador(a)',
}

const WEEKDAY = ['D', 'L', 'M', 'M', 'J', 'V', 'S']

function shiftDay(day: string, delta: number): string {
  const d = new Date(`${day}T12:00:00`)
  d.setDate(d.getDate() + delta)
  return d.toLocaleDateString('en-CA')
}

function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase())
    .join('')
}

/** Suma segundos por una llave, de mayor a menor. */
function sumBy<T>(items: T[], key: (x: T) => string, secs: (x: T) => number) {
  const m = new Map<string, number>()
  for (const it of items) m.set(key(it), (m.get(key(it)) || 0) + secs(it))
  return Array.from(m.entries())
    .map(([k, s]) => ({ k, s }))
    .sort((a, b) => b.s - a.s)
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
  const [details, setDetails] = useState<Record<number, DaySummaryResponse>>({})
  const [week, setWeek] = useState<Record<number, (number | null)[]>>({})
  const [openId, setOpenId] = useState<number | null>(null)
  const [clients, setClients] = useState<Client[]>([])
  const [processes, setProcesses] = useState<string[]>([])
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)

  const [people, setPeople] = useState<TeamUser[]>([])
  const [form, setForm] = useState<{ user: TeamUser | null } | null>(null)
  const [leaving, setLeaving] = useState<TeamUser | null>(null)

  const [editBlock, setEditBlock] = useState<TimeBlock | null>(null)
  const [editHours, setEditHours] = useState('0')
  const [editMinutes, setEditMinutes] = useState('0')
  const [editNotes, setEditNotes] = useState('')

  const weekDays = useMemo(() => Array.from({ length: 7 }, (_, i) => shiftDay(selectedDay, i - 6)), [selectedDay])

  const loadDetails = useCallback(async (list: TeamDayMember[], day: string) => {
    const pairs = await Promise.all(
      list
        .filter((m) => m.can_inspect)
        .map((m) =>
          fetchTeamUserDay(m.user_id, day)
            .then((d) => [m.user_id, d] as const)
            .catch(() => null),
        ),
    )
    const out: Record<number, DaySummaryResponse> = {}
    for (const p of pairs) if (p) out[p[0]] = p[1]
    setDetails(out)
  }, [])

  const loadTeam = useCallback(async () => {
    if (!token || !canAccessAudit) return
    setLoading(true)
    try {
      const [teamRes, clientsRes, procsRes, ...weekRes] = await Promise.all([
        fetchTeamDay(selectedDay),
        fetchClients(),
        fetchProcesses(),
        ...weekDays.map((d) => fetchTeamDay(d).catch(() => [] as TeamDayMember[])),
      ])
      setMembers(teamRes)
      setClients(clientsRes)
      setProcesses(procsRes)
      const w: Record<number, (number | null)[]> = {}
      for (const m of teamRes) {
        w[m.user_id] = weekRes.map((list) => {
          const x = list.find((y) => y.user_id === m.user_id)
          return x && x.can_inspect ? x.total_seconds : null
        })
      }
      setWeek(w)
      setPeople(await fetchUsers(role === 'admin').catch(() => [] as TeamUser[]))
      await loadDetails(teamRes, selectedDay)
    } finally {
      setLoading(false)
    }
  }, [canAccessAudit, loadDetails, role, selectedDay, token, weekDays])

  useEffect(() => {
    if (initialized) void loadTeam()
  }, [initialized, loadTeam])

  const refreshOne = async (userId: number) => {
    const d = await fetchTeamUserDay(userId, selectedDay)
    setDetails((cur) => ({ ...cur, [userId]: d }))
    setMembers(await fetchTeamDay(selectedDay))
  }

  const handleAdminReassign = async (userId: number, block: TimeBlock, clientId: string, process: string) => {
    setBusy(true)
    try {
      await patchBlock(block.id, { client_id: clientId ? Number(clientId) : null, process, reassign: true })
      addToast({ kind: 'success', title: 'Bloque actualizado' })
      await refreshOne(userId)
    } finally {
      setBusy(false)
    }
  }

  const saveMember = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true)
    try {
      await fn()
      addToast({ kind: 'success', title: ok })
      setForm(null)
      setLeaving(null)
      await loadTeam()
    } catch {
      // el error ya se mostró como aviso
    } finally {
      setBusy(false)
    }
  }

  const onCreate = (input: UserInput) =>
    void saveMember(() => createUser(input), `${input.name} se agregó al equipo`)
  const onUpdate = (id: number, patch: UserPatch) =>
    Object.keys(patch).length === 0
      ? setForm(null)
      : void saveMember(() => updateUser(id, patch), 'Cambios guardados')

  const submitAdminTime = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!editBlock || openId === null) return
    const totalSec = Math.max(0, (Number(editHours || 0) * 60 + Number(editMinutes || 0)) * 60)
    setBusy(true)
    try {
      await patchBlock(editBlock.id, { total_seconds: totalSec, notes: editNotes.trim() || undefined })
      setEditBlock(null)
      addToast({ kind: 'success', title: 'Duración corregida' })
      await refreshOne(openId)
    } finally {
      setBusy(false)
    }
  }

  if (!canAccessAudit) {
    return (
      <section className="page-stack">
        <EmptyState
          description="Solo Coordinación (lectura) y Administración (edición) ven las jornadas del equipo, y siempre después del cierre del día."
          icon={<ShieldAlert size={24} />}
          title="Acceso restringido"
        />
      </section>
    )
  }

  const visible = members.filter((m) => m.can_inspect && m.total_seconds !== null)
  const teamTotal = visible.reduce((a, m) => a + (m.total_seconds || 0), 0)
  const closedCount = members.filter((m) => m.closed).length
  const unclassified = Object.values(details).reduce((a, d) => a + d.totals.unclassified, 0)
  const pendingDead = Object.values(details).reduce((a, d) => a + d.dead_times.length, 0)

  return (
    <section className="page-stack">
      <header className="ledger-head">
        <div>
          <h1 className="ledger-title">Equipo</h1>
          <p className="ledger-date">
            {members.length} {members.length === 1 ? 'persona' : 'personas'},{' '}
            {role === 'admin' ? 'puedes corregir sus jornadas' : 'solo lectura'}
          </p>
        </div>
        <div className="ledger-total">
          <small>Horas del equipo</small>
          <strong>
            <CountUp format={formatClockHM} value={teamTotal} />
          </strong>
        </div>
      </header>

      <div className="ledger-controls">
        <div className="day-controls">
          <input
            aria-label="Día a revisar"
            className="glass-input day-picker"
            max={todayIso()}
            onChange={(e) => setSelectedDay(e.target.value)}
            type="date"
            value={selectedDay}
          />
          <span className="privacy-note">
            <Lock aria-hidden="true" size={13} />
            El día de cada persona se ve cuando cierra su corte, nunca en tiempo real.
          </span>
        </div>
        {role === 'admin' && (
          <GlassButton
            data-tour="add-person"
            icon={<UserPlus aria-hidden="true" size={16} />}
            onClick={() => setForm({ user: null })}
            variant="primary"
          >
            Agregar persona
          </GlassButton>
        )}
      </div>

      <dl className="ledger-sums">
        <div>
          <dt>Cortes cerrados</dt>
          <dd>
            {closedCount} de {members.length}
          </dd>
        </div>
        <div className={unclassified > 0 ? 'ledger-sums--alert' : undefined}>
          <dt>Sin cliente</dt>
          <dd>{formatClockHM(unclassified)}</dd>
        </div>
        <div className={pendingDead > 0 ? 'ledger-sums--alert' : undefined}>
          <dt>Tiempos muertos sin explicar</dt>
          <dd>{pendingDead}</dd>
        </div>
      </dl>

      {loading ? (
        <SkeletonLoader lines={5} />
      ) : members.length === 0 ? (
        <EmptyState description="Cuando des de alta a tu equipo aparecerá aquí." icon={<Users size={24} />} title="Sin equipo todavía" />
      ) : (
        <div className="kardex-grid">
          {members.map((m, i) => (
            <MemberCard
              index={i}
              onDeactivate={
                role === 'admin' && m.user_id !== currentUser?.id
                  ? () => setLeaving(people.find((p) => p.id === m.user_id) ?? null)
                  : undefined
              }
              onEditPerson={
                role === 'admin' ? () => setForm({ user: people.find((p) => p.id === m.user_id) ?? null }) : undefined
              }
              busy={busy}
              canEdit={role === 'admin' && Boolean(details[m.user_id]?.can_edit)}
              clients={clients}
              detail={details[m.user_id]}
              isToday={selectedDay === todayIso()}
              key={m.user_id}
              m={m}
              onEditTime={(b) => {
                const mins = Math.max(0, Math.round(b.total_seconds / 60))
                setEditBlock(b)
                setEditHours(String(Math.floor(mins / 60)))
                setEditMinutes(String(mins % 60))
                setEditNotes('')
              }}
              onReassign={(b, cid, proc) => void handleAdminReassign(m.user_id, b, cid, proc)}
              onToggle={() => setOpenId((cur) => (cur === m.user_id ? null : m.user_id))}
              open={openId === m.user_id}
              processes={processes}
              selectedDay={selectedDay}
              week={week[m.user_id] || []}
              weekDays={weekDays}
            />
          ))}
        </div>
      )}

      {role === 'admin' && people.some((p) => p.active === false) && (
        <section className="former-team">
          <h3>Dados de baja</h3>
          <p>No entran a Next Time ni aparecen en el equipo; sus horas pasadas se conservan.</p>
          <ul>
            {people
              .filter((p) => p.active === false)
              .map((p) => (
                <li key={p.id}>
                  <span className="kardex-avatar kardex-avatar--sm">{initials(p.name)}</span>
                  <span className="former-who">
                    <strong>{p.name}</strong>
                    <small>
                      {ROLE_LABEL[p.role] || p.role} · {p.email}
                    </small>
                  </span>
                  <GlassButton
                    disabled={busy}
                    icon={<RotateCcw aria-hidden="true" size={14} />}
                    onClick={() => void saveMember(() => updateUser(p.id, { active: true }), `${p.name} volvió al equipo`)}
                    size="sm"
                  >
                    Reactivar
                  </GlassButton>
                </li>
              ))}
          </ul>
        </section>
      )}

      <MemberForm
        busy={busy}
        onClose={() => setForm(null)}
        onCreate={onCreate}
        onUpdate={onUpdate}
        open={form !== null}
        user={form?.user ?? null}
      />

      <GlassModal onClose={() => setLeaving(null)} open={leaving !== null} size="sm" title={`Dar de baja a ${leaving?.name ?? ''}`}>
        <div className="modal-form">
          <p className="modal-lead">
            {leaving?.name} ya no podrá entrar a Next Time y su agente dejará de registrar. Sus horas y cortes anteriores
            se conservan para reportes y rentabilidad. Puedes reactivarla cuando quieras.
          </p>
          <div className="modal-actions">
            <GlassButton onClick={() => setLeaving(null)}>Cancelar</GlassButton>
            <GlassButton
              icon={<UserMinus aria-hidden="true" size={15} />}
              loading={busy}
              onClick={() =>
                leaving && void saveMember(() => deactivateUser(leaving.id), `${leaving.name} se dio de baja`)
              }
              variant="danger"
            >
              Dar de baja a {leaving?.name?.split(' ')[0]}
            </GlassButton>
          </div>
        </div>
      </GlassModal>

      <GlassModal onClose={() => setEditBlock(null)} open={Boolean(editBlock)} title="Corregir duración">
        <form className="modal-form" onSubmit={(e) => void submitAdminTime(e)}>
          <div className="hm-grid">
            <GlassInput label="Horas" min={0} onChange={(e) => setEditHours(e.target.value)} type="number" value={editHours} />
            <GlassInput
              label="Minutos"
              max={59}
              min={0}
              onChange={(e) => setEditMinutes(e.target.value)}
              type="number"
              value={editMinutes}
            />
          </div>
          <GlassInput label="Motivo de la corrección" onChange={(e) => setEditNotes(e.target.value)} value={editNotes} />
          <div className="modal-actions">
            <GlassButton onClick={() => setEditBlock(null)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Guardar corrección
            </GlassButton>
          </div>
        </form>
      </GlassModal>
    </section>
  )
}

interface CardProps {
  index: number
  onEditPerson?: () => void
  onDeactivate?: () => void
  m: TeamDayMember
  detail?: DaySummaryResponse
  week: (number | null)[]
  weekDays: string[]
  selectedDay: string
  isToday: boolean
  open: boolean
  onToggle: () => void
  canEdit: boolean
  busy: boolean
  clients: Client[]
  processes: string[]
  onReassign: (b: TimeBlock, clientId: string, process: string) => void
  onEditTime: (b: TimeBlock) => void
}

/** Ficha de kárdex de una persona: cerrada muestra lo esencial; abierta, todo su día. */
function MemberCard({
  index,
  onEditPerson,
  onDeactivate,
  m,
  detail,
  week,
  weekDays,
  selectedDay,
  isToday,
  open,
  onToggle,
  canEdit,
  busy,
  clients,
  processes,
  onReassign,
  onEditTime,
}: CardProps) {
  const locked = !m.can_inspect || m.total_seconds === null
  const empty = !locked && (m.total_seconds || 0) === 0 && (detail?.blocks.length ?? 0) === 0
  const blocks = (detail?.blocks || []).filter((b) => b.status !== 'discarded')
  const byClient = sumBy(
    blocks,
    (b) => (b.client_id === null ? '' : String(b.client_id)),
    (b) => b.total_seconds,
  ).map((x) => ({
    ...x,
    id: x.k === '' ? null : Number(x.k),
    name: x.k === '' ? 'Sin cliente' : blocks.find((b) => String(b.client_id) === x.k)?.client_name || 'Cliente',
  }))
  const byProcess = sumBy(blocks, (b) => b.process, (b) => b.total_seconds)
  const byTool = sumBy(
    blocks.flatMap((b) =>
      b.files.length ? b.files.map((f) => ({ tool: f.tool, s: f.seconds })) : b.tools.map((t) => ({ tool: t, s: 0 })),
    ),
    (x) => x.tool,
    (x) => x.s,
  ).filter((t) => !isSystemTool(t.k))
  const maxClient = Math.max(1, ...byClient.map((x) => x.s))
  const maxProcess = Math.max(1, ...byProcess.map((x) => x.s))
  const weekMax = Math.max(3600, ...week.map((v) => v || 0)) * 1.15
  const confirmedPct =
    detail && detail.totals.tracked > 0 ? Math.round((detail.totals.confirmed / detail.totals.tracked) * 100) : 0

  const status = m.auto_closed
    ? { cls: 'auto', text: 'Cerrado 23:59' }
    : m.closed
      ? { cls: 'closed', text: 'Corte cerrado' }
      : { cls: 'open', text: selectedDay < todayIso() ? 'Sin cerrar' : 'En curso' }

  return (
    <motion.article
      className={`kardex${open ? ' kardex--open' : ''}${locked ? ' kardex--locked' : ''}`}
      layout="position"
      style={{ ['--i' as string]: index }}
      transition={{ type: 'spring', stiffness: 380, damping: 36 }}
    >
      <button aria-expanded={open} className="kardex-head" disabled={locked || empty} onClick={onToggle} type="button">
        <span className="kardex-avatar" style={{ background: inkFor(m.user_id + 2) }}>
          {initials(m.name)}
        </span>
        <span className="kardex-id">
          <strong>{m.name}</strong>
          <small>{ROLE_LABEL[m.role] || m.role}</small>
        </span>
        <span className={`kardex-status kardex-status--${status.cls}`}>{status.text}</span>
        {!locked && !empty && <ChevronDown aria-hidden="true" className="kardex-chevron" size={18} />}
      </button>

      {locked ? (
        <p className="kardex-locked-note">
          <Lock aria-hidden="true" size={14} />
          Su día se podrá revisar cuando cierre su corte.
        </p>
      ) : empty ? (
        <p className="kardex-locked-note">Sin actividad registrada este día.</p>
      ) : (
        <>
          <div className="kardex-summary">
            <div className="kardex-total">
              <small>Registrado</small>
              <strong>
                <CountUp format={formatClockHM} value={m.total_seconds || 0} />
              </strong>
            </div>
            <div className="kardex-meter" title={`${confirmedPct}% confirmado`}>
              <small>Confirmado</small>
              <div className="kardex-meter-bar">
                <span style={{ width: `${confirmedPct}%` }} />
              </div>
              <em>
                <CountUp value={confirmedPct} />%
              </em>
            </div>
          </div>

          {detail && (
            <DayRibbon
              blocks={detail.blocks}
              compact={!open}
              day={selectedDay}
              deadTimes={detail.dead_times}
              isToday={isToday}
              timeline={detail.timeline ?? []}
            />
          )}

          <div aria-label="Horas de los últimos 7 días" className="kardex-week">
            {week.map((v, i) => (
              <div className={`kardex-week-day${weekDays[i] === selectedDay ? ' is-current' : ''}`} key={weekDays[i]}>
                <em className="kardex-week-value">{v ? formatClockHM(v) : ''}</em>
                <span className="kardex-week-col">
                  <span
                    className={`kardex-week-bar${v === null ? ' is-empty' : ''}`}
                    style={{
                      height: v === null ? '100%' : `${Math.max(4, ((v || 0) / weekMax) * 100)}%`,
                      animationDelay: `${index * 70 + i * 45 + 200}ms`,
                    }}
                    title={v === null ? 'Sin cerrar' : formatHM(v)}
                  />
                </span>
                <small>{WEEKDAY[new Date(`${weekDays[i]}T12:00:00`).getDay()]}</small>
              </div>
            ))}
          </div>
        </>
      )}

      {(onEditPerson || onDeactivate) && (
        <div className="kardex-actions">
          {onEditPerson && (
            <button className="kardex-action" onClick={onEditPerson} type="button">
              <Pencil aria-hidden="true" size={14} />
              Editar
            </button>
          )}
          {onDeactivate && (
            <button className="kardex-action kardex-action--danger" onClick={onDeactivate} type="button">
              <UserMinus aria-hidden="true" size={14} />
              Dar de baja
            </button>
          )}
        </div>
      )}

      <AnimatePresence initial={false}>
      {open && detail && !empty && (
        <motion.div
          animate={{ height: 'auto', opacity: 1 }}
          className="kardex-body"
          exit={{ height: 0, opacity: 0 }}
          initial={{ height: 0, opacity: 0 }}
          transition={{ duration: 0.32, ease: [0.2, 0.8, 0.2, 1] }}
        >
          <section>
            <h4>Por cliente</h4>
            <ul className="kardex-bars">
              {byClient.map((c) => (
                <li key={c.k}>
                  <span className="kardex-bar-label">
                    <i className="ledger-swatch" style={{ background: inkFor(c.id) }} />
                    {c.name}
                  </span>
                  <span className="kardex-bar-track">
                    <span style={{ width: `${(c.s / maxClient) * 100}%`, background: inkFor(c.id) }} />
                  </span>
                  <b>{formatClockHM(c.s)}</b>
                </li>
              ))}
            </ul>
          </section>

          <section>
            <h4>Por proceso</h4>
            <ul className="kardex-bars">
              {byProcess.map((p) => (
                <li key={p.k}>
                  <span className="kardex-bar-label">{p.k}</span>
                  <span className="kardex-bar-track">
                    <span style={{ width: `${(p.s / maxProcess) * 100}%` }} />
                  </span>
                  <b>{formatClockHM(p.s)}</b>
                </li>
              ))}
            </ul>
          </section>

          <section className="kardex-tools">
            <h4>Herramientas</h4>
            <div className="tool-chips">
              {byTool.map((t) => (
                <span className="kardex-tool" key={t.k}>
                  <ToolChip tool={t.k} />
                  {t.s > 0 && <small>{formatHM(t.s)}</small>}
                </span>
              ))}
            </div>
            <p className={`kardex-dead${detail.dead_times.length ? ' is-alert' : ''}`}>
              {detail.dead_times.length === 0
                ? 'Sin tiempos muertos pendientes.'
                : `${detail.dead_times.length} tiempo(s) muerto(s) sin explicar, ${formatHM(
                    detail.dead_times.reduce((a, d) => a + d.seconds, 0),
                  )} en total.`}
            </p>
          </section>

          <section className="kardex-blocks">
            <h4>{canEdit ? 'Bloques del día (puedes corregirlos)' : 'Bloques del día'}</h4>
            <div className="table-scroll">
              <table className="tt-table">
                <thead>
                  <tr>
                    <th>Cliente</th>
                    <th>Proceso</th>
                    <th>Herramientas</th>
                    <th>Tiempo</th>
                  </tr>
                </thead>
                <tbody>
                  {detail.blocks.map((b) => (
                    <tr className={b.status === 'discarded' ? 'tt-row--discarded' : undefined} key={b.id}>
                      <td>
                        <div className="ledger-client">
                          <i aria-hidden="true" className="ledger-swatch" style={{ background: inkFor(b.client_id) }} />
                          {canEdit ? (
                            <select
                              aria-label={`Cliente del bloque ${b.id}`}
                              className="glass-input tt-select"
                              disabled={busy}
                              onChange={(e) => onReassign(b, e.target.value, b.process)}
                              value={b.client_id !== null ? String(b.client_id) : ''}
                            >
                              <option value="">Sin cliente</option>
                              {clients.map((c) => (
                                <option key={c.id} value={String(c.id)}>
                                  {c.name}
                                </option>
                              ))}
                            </select>
                          ) : (
                            b.client_name || 'Sin cliente'
                          )}
                        </div>
                      </td>
                      <td>
                        {canEdit ? (
                          <select
                            aria-label={`Proceso del bloque ${b.id}`}
                            className="glass-input tt-select"
                            disabled={busy}
                            onChange={(e) => onReassign(b, b.client_id !== null ? String(b.client_id) : '', e.target.value)}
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
                        <ToolChips tools={b.tools} />
                      </td>
                      <td>
                        {canEdit ? (
                          <button className="time-edit-btn" disabled={busy} onClick={() => onEditTime(b)} type="button">
                            <strong>{formatClockHM(b.total_seconds)}</strong>
                          </button>
                        ) : (
                          <strong>{formatClockHM(b.total_seconds)}</strong>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </motion.div>
      )}
      </AnimatePresence>
    </motion.article>
  )
}
