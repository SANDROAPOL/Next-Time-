import { useEffect } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { MainLayout } from './components/layout/MainLayout'
import { ToastViewport } from './components/ui/ToastViewport'
import { ClientsPage } from './pages/ClientsPage'
import { IdlePage } from './pages/IdlePage'
import { LoginPage } from './pages/LoginPage'
import { PanelPage } from './pages/PanelPage'
import { ReportsPage } from './pages/ReportsPage'
import { SettingsPage } from './pages/SettingsPage'
import { SitesPage } from './pages/SitesPage'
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

function App() {
  const initialized = useSessionStore((s) => s.initialized)
  const user = useSessionStore((s) => s.currentUser)

  useEffect(() => {
    void useSessionStore.getState().bootstrap()
  }, [])

  if (!initialized) return <ThemeSync />
  if (!user) {
    return (
      <>
        <ThemeSync />
        <LoginPage />
        <ToastViewport />
      </>
    )
  }

  return (
    <>
      <ThemeSync />
      <Routes>
        <Route element={<PanelPage />} path="panel" />
        <Route element={<IdlePage />} path="idle/:id" />
        <Route element={<MainLayout />}>
          <Route index element={<WorkspacePage />} />
          <Route element={<SitesPage />} path="sites" />
          <Route element={<ClientsPage />} path="projects" />
          <Route element={<TeamAuditPage />} path="history" />
          <Route element={<ReportsPage />} path="reports" />
          <Route element={<SettingsPage />} path="settings" />
          <Route element={<Navigate replace to="/" />} path="*" />
        </Route>
      </Routes>
      <ToastViewport />
    </>
  )
}

export default App
