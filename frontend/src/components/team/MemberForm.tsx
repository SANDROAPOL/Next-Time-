import { Eye, EyeOff, Wand2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import type { TeamUser, UserInput, UserPatch, UserRole } from '../../types/api'
import { GlassButton } from '../ui/GlassButton'
import { GlassInput } from '../ui/GlassInput'
import { GlassModal } from '../ui/GlassModal'

const ROLES: { value: UserRole; title: string; text: string }[] = [
  { value: 'contador', title: 'Contador(a)', text: 'Registra su tiempo y cierra su corte del día.' },
  { value: 'coordinador', title: 'Coordinador(a)', text: 'Además revisa al equipo (solo lectura, días cerrados).' },
  { value: 'admin', title: 'Administrador(a)', text: 'Gestiona equipo y clientes, y corrige jornadas.' },
]

/** Contraseña fácil de dictar: sin 0/O ni 1/l. */
function generatePassword(): string {
  const chars = 'ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789'
  const bytes = new Uint32Array(12)
  crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => chars[b % chars.length]).join('')
}

interface Props {
  open: boolean
  /** null = alta nueva */
  user: TeamUser | null
  busy: boolean
  onClose: () => void
  onCreate: (input: UserInput) => void
  onUpdate: (id: number, patch: UserPatch) => void
}

export function MemberForm({ open, user, busy, onClose, onCreate, onUpdate }: Props) {
  const editing = user !== null
  const [name, setName] = useState('')
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<UserRole>('contador')
  const [cost, setCost] = useState('0')
  const [password, setPassword] = useState('')
  const [showPw, setShowPw] = useState(false)

  useEffect(() => {
    if (!open) return
    setName(user?.name ?? '')
    setEmail(user?.email ?? '')
    setRole(user?.role ?? 'contador')
    setCost(String(user?.hourly_cost ?? 0))
    setPassword('')
    setShowPw(false)
  }, [open, user])

  const submit = (e: React.FormEvent) => {
    e.preventDefault()
    const hourly = Math.max(0, Number(cost) || 0)
    if (editing && user) {
      const patch: UserPatch = {}
      if (name.trim() !== user.name) patch.name = name.trim()
      if (email.trim().toLowerCase() !== (user.email ?? '').toLowerCase()) patch.email = email.trim()
      if (role !== user.role) patch.role = role
      if (hourly !== user.hourly_cost) patch.hourly_cost = hourly
      if (password) patch.password = password
      onUpdate(user.id, patch)
    } else {
      onCreate({ name: name.trim(), email: email.trim(), role, password, hourly_cost: hourly })
    }
  }

  return (
    <GlassModal onClose={onClose} open={open} size="lg" title={editing ? `Editar a ${user?.name}` : 'Agregar persona al equipo'}>
      <form className="modal-form member-form" onSubmit={submit}>
        <div className="member-form-row">
          <GlassInput autoComplete="off" label="Nombre completo" onChange={(e) => setName(e.target.value)} required value={name} />
          <GlassInput
            autoComplete="off"
            label="Correo con el que entra"
            onChange={(e) => setEmail(e.target.value)}
            placeholder="nombre@despacho.mx"
            required
            type="email"
            value={email}
          />
        </div>

        <fieldset className="role-picker">
          <legend className="field-label">Rol</legend>
          {ROLES.map((r) => (
            <label className={`role-option${role === r.value ? ' is-on' : ''}`} key={r.value}>
              <input checked={role === r.value} name="role" onChange={() => setRole(r.value)} type="radio" value={r.value} />
              <strong>{r.title}</strong>
              <small>{r.text}</small>
            </label>
          ))}
        </fieldset>

        <div className="member-form-row member-form-row--wide-last">
          <GlassInput
            hint="Para calcular la rentabilidad por cliente."
            label="Costo por hora (MXN)"
            min={0}
            onChange={(e) => setCost(e.target.value)}
            step="0.01"
            type="number"
            value={cost}
          />
          <div className="field">
            <label className="field-label" htmlFor="member-password">
              {editing ? 'Nueva contraseña (opcional)' : 'Contraseña inicial'}
            </label>
            <div className="password-row">
              <input
                autoComplete="new-password"
                className="glass-input"
                id="member-password"
                minLength={editing && !password ? undefined : 8}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={editing ? 'Déjala vacía para no cambiarla' : 'Mínimo 8 caracteres'}
                required={!editing}
                type={showPw ? 'text' : 'password'}
                value={password}
              />
              <button
                aria-label={showPw ? 'Ocultar contraseña' : 'Mostrar contraseña'}
                className="icon-button"
                onClick={() => setShowPw((v) => !v)}
                title={showPw ? 'Ocultar' : 'Mostrar'}
                type="button"
              >
                {showPw ? <EyeOff size={16} /> : <Eye size={16} />}
              </button>
              <button
                className="glass-button glass-button--sm"
                onClick={() => {
                  setPassword(generatePassword())
                  setShowPw(true)
                }}
                type="button"
              >
                <Wand2 aria-hidden="true" size={14} />
                Generar
              </button>
            </div>
            <span className="field-hint">
              {editing ? 'Al cambiarla se cierran sus sesiones abiertas.' : 'Compártela con la persona; podrá cambiarla en Ajustes.'}
            </span>
          </div>
        </div>

        <div className="modal-actions">
          <GlassButton onClick={onClose}>Cancelar</GlassButton>
          <GlassButton loading={busy} type="submit" variant="primary">
            {editing ? 'Guardar cambios' : 'Agregar al equipo'}
          </GlassButton>
        </div>
      </form>
    </GlassModal>
  )
}
