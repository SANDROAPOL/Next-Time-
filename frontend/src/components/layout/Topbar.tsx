import { LogOut, Menu } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { useSessionStore } from '../../store/sessionStore'
import { MeetingButton } from '../MeetingButton'
import { ThemeToggle } from './ThemeToggle'

const pageTitles: Record<string, string> = {
  '/': 'Mi día',
  '/sites': 'Páginas y apps',
  '/history': 'Equipo',
  '/projects': 'Clientes',
  '/reports': 'Rentabilidad',
  '/settings': 'Ajustes',
}

interface TopbarProps {
  onMobileMenu: () => void
}

export function Topbar({ onMobileMenu }: TopbarProps) {
  const { pathname } = useLocation()
  const [dateLabel, setDateLabel] = useState('Hoy')
  const logout = useSessionStore((s) => s.logout)

  useEffect(() => {
    const formatter = new Intl.DateTimeFormat('es-MX', { day: 'numeric', month: 'short', weekday: 'short' })
    const updateDate = () => setDateLabel(formatter.format(new Date()))
    updateDate()
    const timer = window.setInterval(updateDate, 60_000)
    return () => window.clearInterval(timer)
  }, [])

  return (
    <header className="glass topbar">
      <button aria-label="Abrir menú de navegación" className="icon-button mobile-menu-button" onClick={onMobileMenu} type="button">
        <Menu aria-hidden="true" size={20} />
      </button>
      <div className="topbar-title">
        <h1>{pageTitles[pathname] || 'Next Time'}</h1>
      </div>
      <div className="topbar-spacer" />
      <MeetingButton onSaved={() => window.dispatchEvent(new Event('nt-day-changed'))} />
      <div aria-label={`Fecha: ${dateLabel}`} className="date-pill">
        {dateLabel}
      </div>
      <ThemeToggle />
      <button aria-label="Cerrar sesión" className="icon-button" onClick={() => void logout()} title="Cerrar sesión" type="button">
        <LogOut aria-hidden="true" size={18} />
      </button>
    </header>
  )
}
