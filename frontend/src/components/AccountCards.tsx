import { KeyRound, Wallet } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'
import { changePassword, fetchUsers, updateUserCost } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import type { TeamUser } from '../types/api'
import { GlassButton } from './ui/GlassButton'
import { GlassCard } from './ui/GlassCard'
import { GlassInput } from './ui/GlassInput'

const ROLE: Record<string, string> = { contador: 'Contador', coordinador: 'Coordinador', admin: 'Administrador' }

/** Cambio de contraseña del usuario actual. */
export function PasswordCard() {
  const addToast = useToastStore((s) => s.addToast)
  const clear = useSessionStore((s) => s.clear)
  const [current, setCurrent] = useState('')
  const [pw, setPw] = useState('')
  const [pw2, setPw2] = useState('')
  const [busy, setBusy] = useState(false)
  const mismatch = pw2.length > 0 && pw !== pw2

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!current || pw.length < 8 || pw !== pw2) return
    setBusy(true)
    try {
      await changePassword(current, pw)
      addToast({ kind: 'success', title: 'Contraseña actualizada', message: 'Vuelve a iniciar sesión con la nueva contraseña.' })
      clear()
    } finally {
      setBusy(false)
    }
  }

  return (
    <GlassCard data-tour="password" padding="md">
      <div className="section-heading">
        <div>
          <h3>Mi cuenta</h3>
          <p>Cambia tu contraseña. Se cerrarán tus sesiones abiertas.</p>
        </div>
        <KeyRound aria-hidden="true" size={18} />
      </div>
      <form className="settings-form" onSubmit={(e) => void submit(e)}>
        <GlassInput
          autoComplete="current-password"
          label="Contraseña actual"
          onChange={(e) => setCurrent(e.target.value)}
          type="password"
          value={current}
        />
        <div className="hm-grid">
          <GlassInput autoComplete="new-password" hint="Mínimo 8 caracteres" label="Nueva contraseña" onChange={(e) => setPw(e.target.value)} type="password" value={pw} />
          <GlassInput
            autoComplete="new-password"
            error={mismatch ? 'No coincide' : undefined}
            label="Repite la contraseña"
            onChange={(e) => setPw2(e.target.value)}
            type="password"
            value={pw2}
          />
        </div>
        <div className="modal-actions">
          <GlassButton disabled={!current || pw.length < 8 || pw !== pw2} loading={busy} type="submit" variant="primary">
            Cambiar contraseña
          </GlassButton>
        </div>
      </form>
    </GlassCard>
  )
}

/** Costo por hora de cada colaborador (solo admin), base del cálculo de rentabilidad. */
export function TeamCostCard() {
  const addToast = useToastStore((s) => s.addToast)
  const [users, setUsers] = useState<TeamUser[]>([])
  const [draft, setDraft] = useState<Record<number, string>>({})

  useEffect(() => {
    fetchUsers()
      .then((u) => {
        setUsers(u)
        setDraft(Object.fromEntries(u.map((x) => [x.id, String(x.hourly_cost)])))
      })
      .catch(() => setUsers([]))
  }, [])

  async function save(u: TeamUser) {
    const value = Math.max(0, Number(draft[u.id]) || 0)
    await updateUserCost(u.id, value)
    addToast({ kind: 'success', title: 'Costo guardado', message: `${u.name}: $${value.toLocaleString('es-MX')} por hora` })
  }

  return (
    <GlassCard padding="md">
      <div className="section-heading">
        <div>
          <h3>Costo por hora del equipo</h3>
          <p>Lo que le cuesta al despacho una hora de cada colaborador. Se usa en Rentabilidad.</p>
        </div>
        <Wallet aria-hidden="true" size={18} />
      </div>
      <div className="table-scroll">
        <table className="tt-table">
          <thead>
            <tr>
              <th>Colaborador</th>
              <th>Rol</th>
              <th>Correo</th>
              <th className="num">Costo / hora (MXN)</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {users.map((u) => (
              <tr className="tt-row" key={u.id}>
                <td>
                  <strong>{u.name}</strong>
                </td>
                <td>{ROLE[u.role] || u.role}</td>
                <td className="muted-text">{u.email || '—'}</td>
                <td className="num">
                  <input
                    aria-label={`Costo por hora de ${u.name}`}
                    className="glass-input cost-input"
                    inputMode="decimal"
                    onChange={(e) => setDraft({ ...draft, [u.id]: e.target.value })}
                    value={draft[u.id] ?? ''}
                  />
                </td>
                <td>
                  <GlassButton onClick={() => void save(u)} size="sm">
                    Guardar
                  </GlassButton>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </GlassCard>
  )
}
