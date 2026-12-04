import { motion } from 'framer-motion'
import { useState } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { Sidebar } from './Sidebar'
import { Topbar } from './Topbar'
import { OfflineBanner } from '../OfflineBanner'
import { ShieldAlert } from 'lucide-react'
import { Link } from 'react-router-dom'
import { useSessionStore } from '../../store/sessionStore'

export function MainLayout() {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const { pathname } = useLocation()
  const defaultPassword = useSessionStore((s) => s.currentUser?.default_password)

  return (
    <div className="app-shell">
      <Sidebar
        collapsed={collapsed}
        mobileOpen={mobileOpen}
        onCollapse={() => setCollapsed((value) => !value)}
        onMobileClose={() => setMobileOpen(false)}
      />
      <div className={`main-column${collapsed ? ' main-column--wide' : ''}`}>
        <Topbar onMobileMenu={() => setMobileOpen(true)} />
        <OfflineBanner />
        {defaultPassword && (
          <div className="security-banner" role="alert">
            <ShieldAlert aria-hidden="true" size={18} />
            <span>
              <strong>Estás usando la contraseña de prueba.</strong> Es pública: cámbiala antes de usar Next Time con datos
              reales del despacho.
            </span>
            <Link className="glass-button glass-button--sm" to="/settings">
              Cambiar contraseña
            </Link>
          </div>
        )}
        <main className="main-content">
          <motion.div
            animate={{ opacity: 1, y: 0 }}
            initial={{ opacity: 0, y: 10 }}
            key={pathname}
            transition={{ duration: 0.24, ease: 'easeOut' }}
          >
            <Outlet />
          </motion.div>
        </main>
      </div>
    </div>
  )
}
