import { Menu } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useLocation } from 'react-router-dom'
import { ThemeToggle } from './ThemeToggle'

const pageTitles: Record<string, string> = {
  '/': 'Panel',
  '/history': 'Historial',
  '/projects': 'Proyectos',
  '/reports': 'Reportes',
  '/settings': 'Ajustes',
  '/tasks': 'Tareas',
}

interface TopbarProps {
  onMobileMenu: () => void
}

export function Topbar({ onMobileMenu }: TopbarProps) {
  const { pathname } = useLocation()
  const [dateLabel, setDateLabel] = useState('Hoy')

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
        <h1>{pageTitles[pathname] || 'Workspace'}</h1>
      </div>
      <div className="topbar-spacer" />
      <div aria-label={`Fecha: ${dateLabel}`} className="date-pill">
        {dateLabel}
      </div>
      <ThemeToggle />
    </header>
  )
}
