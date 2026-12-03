import {
  BarChart3,
  BriefcaseBusiness,
  ChevronLeft,
  Clock3,
  Command,
  LayoutDashboard,
  ListTodo,
  Settings2,
  X,
} from 'lucide-react'
import { NavLink } from 'react-router-dom'

const primaryLinks = [
  { label: 'Panel', to: '/', icon: LayoutDashboard },
  { label: 'Proyectos', to: '/projects', icon: BriefcaseBusiness },
  { label: 'Tareas', to: '/tasks', icon: ListTodo },
  { label: 'Historial', to: '/history', icon: Clock3 },
  { label: 'Reportes', to: '/reports', icon: BarChart3 },
]

interface SidebarProps {
  collapsed: boolean
  mobileOpen: boolean
  onCollapse: () => void
  onMobileClose: () => void
}

export function Sidebar({
  collapsed,
  mobileOpen,
  onCollapse,
  onMobileClose,
}: SidebarProps) {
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
          <span aria-hidden="true" className="brand-mark">
            <Command size={19} strokeWidth={2.2} />
          </span>
          {!collapsed && (
            <span className="brand-copy">
              <strong>tempo</strong>
              <small>TIME TRACKER</small>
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

        <div className="sidebar-section-label">{!collapsed && 'NAVEGACIÓN'}</div>
        <nav className="sidebar-nav">
          {primaryLinks.map(({ icon: Icon, label, to }) => (
            <NavLink
              aria-label={collapsed ? label : undefined}
              className={({ isActive }) => `nav-link${isActive ? ' nav-link--active' : ''}`}
              end={to === '/'}
              key={to}
              onClick={onMobileClose}
              title={collapsed ? label : undefined}
              to={to}
            >
              <Icon aria-hidden="true" size={19} strokeWidth={1.8} />
              {!collapsed && <span>{label}</span>}
              {!collapsed && to === '/' && <span aria-hidden="true" className="nav-active-dot" />}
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
          <Settings2 aria-hidden="true" size={19} strokeWidth={1.8} />
          {!collapsed && <span>Ajustes</span>}
        </NavLink>

        {!collapsed && (
          <div className="sidebar-footer">
            <span className="sidebar-avatar">TT</span>
            <span className="sidebar-user">
              <strong>Tu espacio</strong>
              <small>Conexión local</small>
            </span>
          </div>
        )}
      </aside>
    </>
  )
}
