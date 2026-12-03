import { useEffect } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { MainLayout } from './components/layout/MainLayout'
import { ClientsPage } from './pages/ClientsPage'
import { ReportsPage } from './pages/ReportsPage'
import { SettingsPage } from './pages/SettingsPage'
import { TeamAuditPage } from './pages/TeamAuditPage'
import { WorkspacePage } from './pages/WorkspacePage'
import { useSessionStore } from './store/sessionStore'
import { useThemeStore } from './store/themeStore'

function ThemeSync() {
  const theme = useThemeStore((state) => state.theme)

  useEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])

  return null
}

function SessionBootstrap() {
  useEffect(() => {
    void useSessionStore.getState().bootstrap()
  }, [])

  return null
}

function App() {
  return (
    <>
      <ThemeSync />
      <SessionBootstrap />
      <Routes>
        <Route element={<MainLayout />}>
          <Route index element={<WorkspacePage />} />
          <Route path="projects" element={<ClientsPage />} />
          <Route path="history" element={<TeamAuditPage />} />
          <Route path="reports" element={<ReportsPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  )
}

export default App
