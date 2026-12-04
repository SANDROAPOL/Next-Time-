import { LogIn } from 'lucide-react'
import { useState, type FormEvent } from 'react'
import { BrandMark } from '../components/brand/BrandMark'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassInput } from '../components/ui/GlassInput'
import { ApiError } from '../services/http'
import { isDesktop } from '../services/runtime'
import { useSessionStore } from '../store/sessionStore'

export function LoginPage() {
  const login = useSessionStore((s) => s.login)
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      await login(email, password)
    } catch (e) {
      setError(
        e instanceof ApiError && e.status === 0
          ? 'No hay conexión con Next Time. Revisa que la app esté abierta.'
          : e instanceof Error
            ? e.message
            : 'No se pudo iniciar sesión',
      )
      setPassword('')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="login-screen">
      <div className="login-glow" aria-hidden="true" />
      <form className="glass login-card" onSubmit={submit}>
        <div className="login-brand">
          <BrandMark animate size={52} />
          <div>
            <strong>Next Time</strong>
            <small>Time Tracker para despachos contables</small>
          </div>
        </div>
        <h1>Inicia sesión</h1>
        <p className="login-sub">
          {isDesktop
            ? 'Al entrar, el agente empieza a registrar tu jornada en esta computadora.'
            : 'Consulta y concilia tu jornada desde el navegador.'}
        </p>
        <GlassInput
          autoComplete="username"
          autoFocus
          label="Correo"
          onChange={(e) => setEmail(e.target.value)}
          placeholder="tu@despacho.mx"
          required
          type="email"
          value={email}
        />
        <GlassInput
          autoComplete="current-password"
          label="Contraseña"
          onChange={(e) => setPassword(e.target.value)}
          required
          type="password"
          value={password}
        />
        {error && (
          <p className="login-error" role="alert">
            {error}
          </p>
        )}
        <GlassButton icon={<LogIn aria-hidden="true" size={17} />} loading={busy} size="lg" type="submit" variant="primary">
          Entrar
        </GlassButton>
        <p className="login-privacy">
          Sin capturas de pantalla ni registro de teclas. Tus supervisores solo ven tu día cuando ya terminó.
        </p>
      </form>
    </div>
  )
}
