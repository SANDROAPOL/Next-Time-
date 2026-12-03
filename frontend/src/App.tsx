import { useEffect } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { MainLayout } from './components/layout/MainLayout'
import { ModulePreviewPage } from './pages/ModulePreviewPage'
import { WorkspacePage } from './pages/WorkspacePage'
import { useThemeStore } from './store/themeStore'

function ThemeSync() {
  const theme = useThemeStore((state) => state.theme)

  useEffect(() => {
    document.documentElement.dataset.theme = theme
  }, [theme])

  return null
}

function App() {
  return (
    <>
      <ThemeSync />
      <Routes>
        <Route element={<MainLayout />}>
          <Route index element={<WorkspacePage />} />
          <Route path="projects" element={<ModulePreviewPage />} />
          <Route path="tasks" element={<ModulePreviewPage />} />
          <Route path="history" element={<ModulePreviewPage />} />
          <Route path="reports" element={<ModulePreviewPage />} />
          <Route path="settings" element={<ModulePreviewPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  )
}

export default App
