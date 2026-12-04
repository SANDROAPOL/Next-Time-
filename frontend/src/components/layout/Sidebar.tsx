import { motion } from 'framer-motion'
import {
  BriefcaseBusiness,
  ChevronLeft,
  Globe2,
  LayoutDashboard,
  Settings2,
  TrendingUp,
  UsersRound,
  X,
} from 'lucide-react'
import { BrandMark } from '../brand/BrandMark'
import { NavLink } from 'react-router-dom'
import { useSessionStore } from '../../store/sessionStore'

interface SidebarProps {
  collapsed: boolean
  mobileOpen: boolean
  onCollapse: () => void
  onMobileClose: () => void
}

function initialsFor(name?: string): string {
  if (!name) return 'TT'
  const parts = name.trim().split(/\s+/)
  return parts
    .slice(0, 2)
    .map((p) => p[0]?.toUpperCase() || '')
    .join('') || 'TT'
}

const ROLE_LABELS: Record<string, string> = {
  contador: 'Contador',
  coordinador: 'Coordinador',
  admin: 'Administrador',
}

export function Sidebar({
  collapsed,
  mobileOpen,
  onCollapse,
  onMobileClose,
}: SidebarProps) {
  const currentUser = useSessionStore((state) => state.currentUser)
  const role = currentUser?.role || 'contador'

  const primaryLinks = [
    { label: 'Mi día', to: '/', icon: LayoutDashboard },
    { label: 'Páginas y apps', to: '/sites', icon: Globe2 },
    ...(role === 'coordinador' || role === 'admin'
      ? [{ label: 'Equipo', to: '/history', icon: UsersRound }]
      : []),
    ...(role === 'admin'
      ? [
          { label: 'Rentabilidad', to: '/reports', icon: TrendingUp },
          { label: 'Clientes', to: '/projects', icon: BriefcaseBusiness },
        ]
      : []),
  ]

  return (
    <>
      {mobileOpen && (
        <button
          aria-label="Cerrar menú de navegación"
          className="mobile-backdrop"
          onClick={onMobileClose}
          type="button"
        />
      )}
      <aside
        aria-label="Navegación principal"
        className={`glass sidebar${collapsed ? ' sidebar--collapsed' : ''}${mobileOpen ? ' sidebar--mobile-open' : ''}`}
      >
        <div className="sidebar-brand">
          <BrandMark size={36} />
          {!collapsed && (
            <span className="brand-copy">
              <strong>Next Time</strong>
            </span>
          )}
          <button
            aria-label={collapsed ? 'Expandir menú' : 'Colapsar menú'}
            className="icon-button sidebar-collapse"
            onClick={onCollapse}
            title={collapsed ? 'Expandir menú' : 'Colapsar menú'}
            type="button"
          >
            <ChevronLeft aria-hidden="true" size={17} />
          </button>
          <button
            aria-label="Cerrar menú"
            className="icon-button sidebar-mobile-close"
            onClick={onMobileClose}
            type="button"
          >
            <X aria-hidden="true" size={18} />
          </button>
        </div>

        <div className="sidebar-section-label">{!collapsed && 'Mi trabajo'}</div>
        <nav className="sidebar-nav">
          {primaryLinks.map(({ icon: Icon, label, to }) => (
            <NavLink
              aria-label={collapsed ? label : undefined}
              className={({ isActive }) => `nav-link${isActive ? ' nav-link--active' : ''}`}
              data-tour={`nav-${to}`}
              end={to === '/'}
              key={to}
              onClick={onMobileClose}
              title={collapsed ? label : undefined}
              to={to}
            >
              {({ isActive }) => (
                <>
                  {isActive && (
                    <motion.span
                      className="nav-tab"
                      layoutId="nav-tab"
                      transition={{ type: 'spring', stiffness: 520, damping: 40 }}
                    />
                  )}
                  <Icon aria-hidden="true" size={19} strokeWidth={1.8} />
                  {!collapsed && <span>{label}</span>}
                </>
              )}
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-spacer" />
        <NavLink
          aria-label={collapsed ? 'Ajustes' : undefined}
          className={({ isActive }) => `nav-link${isActive ? ' nav-link--active' : ''}`}
          onClick={onMobileClose}
          title={collapsed ? 'Ajustes' : undefined}
          to="/settings"
        >
          {({ isActive }) => (
            <>
              {isActive && (
                <motion.span
                  className="nav-tab"
                  layoutId="nav-tab"
                  transition={{ type: 'spring', stiffness: 520, damping: 40 }}
                />
              )}
              <Settings2 aria-hidden="true" size={19} strokeWidth={1.8} />
              {!collapsed && <span>Ajustes</span>}
            </>
          )}
        </NavLink>

        {!collapsed && (
          <div className="sidebar-footer">
            <span className="sidebar-avatar">{initialsFor(currentUser?.name)}</span>
            <span className="sidebar-user">
              <strong>{currentUser?.name || 'Cargando…'}</strong>
              <small>{ROLE_LABELS[role] || role}</small>
            </span>
          </div>
        )}
      </aside>
    </>
  )
}
