import { ArrowLeft } from 'lucide-react'
import { Link, useLocation } from 'react-router-dom'
import { GlassCard } from '../components/ui/GlassCard'

const modules: Record<string, { phase: string; title: string; description: string }> = {
  '/projects': {
    phase: 'Fase 3',
    title: 'Proyectos',
    description: 'Organiza clientes y proyectos; inicia un timer desde cada espacio.',
  },
  '/tasks': {
    phase: 'Fase 3',
    title: 'Tareas',
    description: 'Filtra tareas por proyecto y estado para saber qué sigue.',
  },
  '/history': {
    phase: 'Fase 4',
    title: 'Historial',
    description: 'Consulta y busca sesiones con filtros de fechas y proyectos.',
  },
  '/reports': {
    phase: 'Fase 4',
    title: 'Reportes',
    description: 'Visualiza tendencias y distribución del tiempo con gráficos.',
  },
  '/settings': {
    phase: 'Fase 5',
    title: 'Ajustes',
    description: 'Administra tu perfil, preferencias y apariencia.',
  },
}

export function ModulePreviewPage() {
  const { pathname } = useLocation()
  const module = modules[pathname] ?? modules['/projects']

  return (
    <section className="page-stack module-preview">
      <p className="eyebrow">{module.phase.toUpperCase()}</p>
      <GlassCard className="preview-card" padding="lg">
        <span className="preview-phase">{module.phase} · En preparación</span>
        <h2>{module.title}</h2>
        <p>{module.description}</p>
        <p className="preview-note">
          Esta sección se habilitará en una fase posterior.
        </p>
        <Link className="glass-button link-reset" to="/">
          <ArrowLeft aria-hidden="true" size={16} />
          <span>Volver al inicio</span>
        </Link>
      </GlassCard>
    </section>
  )
}
