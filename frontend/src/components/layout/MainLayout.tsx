import { motion } from 'framer-motion'
import { Outlet, useLocation } from 'react-router-dom'
import { OfflineBanner } from '../OfflineBanner'
import { CommandHeader } from './CommandHeader'
import { QuickActionRail } from './QuickActionRail'

export function MainLayout() {
  const { pathname } = useLocation()

  return (
    <div className="fl-shell">
      <CommandHeader />
      <OfflineBanner />
      <div className="fl-body">
        <QuickActionRail />
        <main className="fl-main">
          <motion.div
            animate={{ opacity: 1, y: 0 }}
            initial={{ opacity: 0, y: 8 }}
            key={pathname}
            transition={{ duration: 0.2, ease: 'easeOut' }}
          >
            <Outlet />
          </motion.div>
        </main>
      </div>
    </div>
  )
}
