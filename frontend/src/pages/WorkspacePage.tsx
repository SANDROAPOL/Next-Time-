import { Check, CircleDot, Layers3, Palette, Radio, Route } from 'lucide-react'
import { GlassCard } from '../components/ui/GlassCard'

const foundationItems = [
  { label: 'Sistema visual', detail: 'Tema claro y oscuro', icon: Palette },
  { label: 'Componentes', detail: 'Controles reutilizables', icon: Layers3 },
  { label: 'Navegación', detail: 'Secciones del panel', icon: Route },
  { label: 'API local', detail: 'Conexión preparada', icon: Radio },
]

export function WorkspacePage() {
  return (
    <section className="page-stack">
      <header className="page-intro">
        <div>
          <p className="eyebrow">TIME TRACKER</p>
          <h2>Tu espacio de trabajo</h2>
          <p className="page-description">
            Una base clara para organizar tu seguimiento de tiempo.
          </p>
        </div>
        <div className="workspace-badge">
          <CircleDot aria-hidden="true" size={15} />
          Preparado para conectar
        </div>
      </header>

      <GlassCard
        aria-labelledby="foundation-title"
        as="section"
        className="foundation-card"
        padding="md"
      >
        <div className="foundation-heading">
          <div>
            <h3 id="foundation-title">La base del panel</h3>
            <p>Lo esencial, sin ruido.</p>
          </div>
          <span className="foundation-count">04</span>
        </div>

        <div className="foundation-list">
          {foundationItems.map(({ detail, icon: Icon, label }) => (
            <article className="foundation-item" key={label}>
              <span className="foundation-icon">
                <Icon aria-hidden="true" size={17} strokeWidth={1.8} />
              </span>
              <span className="foundation-copy">
                <strong>{label}</strong>
                <small>{detail}</small>
              </span>
              <span className="foundation-state">
                <Check aria-hidden="true" size={14} />
                Listo
              </span>
            </article>
          ))}
        </div>
      </GlassCard>
    </section>
  )
}
