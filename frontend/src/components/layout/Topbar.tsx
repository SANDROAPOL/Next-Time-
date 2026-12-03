import { Menu } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useSessionStore } from '../../store/sessionStore'
import { ThemeToggle } from './ThemeToggle'

const pageTitles: Record<string, string> = {
  '/': 'Mi Día',
  '/history': 'Auditoría al Cierre',
  '/projects': 'Clientes',
  '/reports': 'Reportes Confirmados',
  '/settings': 'Ajustes',
}

interface TopbarProps {
  onMobileMenu: () => void
}

export function Topbar({ onMobileMenu }: TopbarProps) {
  const { pathname } = useLocation()
  const [dateLabel, setDateLabel] = useState('Hoy')
  const users = useSessionStore((state) => state.users)
  const token = useSessionStore((state) => state.token)
  const setToken = useSessionStore((state) => state.setToken)

  useEffect(() => {
    const formatter = new Intl.DateTimeFormat('es-MX', {
      day: 'numeric',
      month: 'short',
      weekday: 'short',
    })
    const updateDate = () => setDateLabel(formatter.format(new Date()))
    updateDate()
    const timer = window.setInterval(updateDate, 60_000)
    return () => window.clearInterval(timer)
  }, [])

  return (
    <header className="glass topbar">
      <button
        aria-label="Abrir menú de navegación"
        className="icon-button mobile-menu-button"
        onClick={onMobileMenu}
        type="button"
      >
        <Menu aria-hidden="true" size={20} />
      </button>
      <div className="topbar-title">
        <h1>{pageTitles[pathname] || 'Time Tracker'}</h1>
      </div>
      <div className="topbar-spacer" />
      {users.length > 0 && (
        <label className="topbar-user-picker">
          <span className="sr-only">Usuario activo</span>
          <select
            aria-label="Cambiar usuario activo"
            className="glass-input topbar-user-select"
            onChange={(event) => setToken(event.target.value)}
            value={token}
          >
            {users.map((u) => (
              <option key={u.id} value={u.token}>
                {u.name} ({u.role})
              </option>
            ))}
          </select>
        </label>
      )}
      <div aria-label={`Fecha: ${dateLabel}`} className="date-pill">
        {dateLabel}
      </div>
      <ThemeToggle />
    </header>
  )
}
