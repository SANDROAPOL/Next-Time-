import { LogOut } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { NavLink, useNavigate } from 'react-router-dom'
import { fetchDay } from '../../services/timetrackerApi'
import { useSessionStore } from '../../store/sessionStore'
import { initialsFor } from '../../utils/fluentColors'
import { formatClockHM, todayIso } from '../../utils/formatTime'
import { BrandMark } from '../brand/BrandMark'
import { MeetingButton } from '../MeetingButton'
import { ThemeToggle } from './ThemeToggle'

const ROLE_LABELS: Record<string, string> = {
  contador: 'Contador',
  coordinador: 'Coordinador',
  admin: 'Administrador',
}

interface DaySummaryDetail {
  tracked: number
  pendingAlerts: number
}

export function CommandHeader() {
  const navigate = useNavigate()
  const currentUser = useSessionStore((s) => s.currentUser)
  const logout = useSessionStore((s) => s.logout)
  const role = currentUser?.role || 'contador'

  const [todayTracked, setTodayTracked] = useState(0)
  const [menuOpen, setMenuOpen] = useState(false)
  const popoverRef = useRef<HTMLDivElement>(null)

  useEffect(() => {
    let active = true
    fetchDay(todayIso())
      .then((res) => {
        if (active) setTodayTracked(res.totals?.tracked || 0)
      })
      .catch(() => {
        // sin conexión o sesión expirada
      })

    const onSummary = (ev: Event) => {
      const detail = (ev as CustomEvent<DaySummaryDetail>).detail
      if (detail && typeof detail.tracked === 'number') {
        setTodayTracked(detail.tracked)
      }
    }
    window.addEventListener('nt-day-summary', onSummary)
    return () => {
      active = false
      window.removeEventListener('nt-day-summary', onSummary)
    }
  }, [])

  useEffect(() => {
    if (!menuOpen) return
    const onDocClick = (e: MouseEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) {
        setMenuOpen(false)
      }
    }
    document.addEventListener('mousedown', onDocClick)
    return () => document.removeEventListener('mousedown', onDocClick)
  }, [menuOpen])

  const tabs = [
    { label: 'Mi Día', to: '/', end: true },
    { label: 'Páginas y apps', to: '/sites', end: false },
    ...(role === 'admin' ? [{ label: 'Clientes', to: '/projects', end: false }] : []),
    ...(role === 'coordinador' || role === 'admin'
      ? [{ label: 'Auditoría', to: '/history', end: false }]
      : []),
    ...(role === 'admin' ? [{ label: 'Reportes', to: '/reports', end: false }] : []),
    { label: 'Configuración', to: '/settings', end: false },
  ]

  return (
    <header className="fl-command-header">
      <div className="fl-command-bar">
        <NavLink className="fl-brand" to="/">
          <BrandMark size={26} />
          <span>tempo</span>
        </NavLink>

        <nav aria-label="Navegación principal" className="fl-tabs">
          {tabs.map((tab) => (
            <NavLink
              className={({ isActive }) => `fl-tab${isActive ? ' fl-tab--active' : ''}`}
              end={tab.end}
              key={tab.to}
              to={tab.to}
            >
              {tab.label}
            </NavLink>
          ))}
        </nav>

        <div className="fl-header-right" ref={popoverRef}>
          <MeetingButton
            compact
            onSaved={() => window.dispatchEvent(new Event('nt-day-changed'))}
          />
          <button
            className="fl-session-pill tnum"
            onClick={() => navigate('/')}
            title="Ir a Mi Día"
            type="button"
          >
            <span aria-hidden="true" className="fl-session-dot" />
            <span>{formatClockHM(todayTracked)}h</span>
            <small>hoy</small>
          </button>

          <ThemeToggle />

          <button
            aria-expanded={menuOpen}
            aria-label="Menú de usuario"
            className="fl-avatar-btn"
            onClick={() => setMenuOpen((v) => !v)}
            title={currentUser?.name || 'Cuenta'}
            type="button"
          >
            {initialsFor(currentUser?.name)}
            <span aria-hidden="true" className="fl-avatar-status" />
          </button>

          {menuOpen && (
            <div className="fl-popover" role="menu">
              <div className="fl-popover-user">
                <strong>{currentUser?.name || 'Usuario'}</strong>
                <small>{ROLE_LABELS[role] || role}</small>
                {currentUser?.email && <small>{currentUser.email}</small>}
              </div>
              <button
                className="fl-btn fl-btn--subtle"
                onClick={() => {
                  setMenuOpen(false)
                  void logout()
                }}
                style={{ justifyContent: 'flex-start', width: '100%' }}
                type="button"
              >
                <LogOut aria-hidden="true" size={15} />
                <span>Cerrar sesión</span>
              </button>
            </div>
          )}
        </div>
      </div>
    </header>
  )
}
