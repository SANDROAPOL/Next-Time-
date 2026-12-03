import type { ReactNode } from 'react'
import { GlassCard } from './GlassCard'

interface ChartCardProps {
  title: string
  description?: string
  action?: ReactNode
  children: ReactNode
  className?: string
}

export function ChartCard({
  action,
  children,
  className = '',
  description,
  title,
}: ChartCardProps) {
  return (
    <GlassCard className={`chart-card ${className}`}>
      <div className="chart-card-heading">
        <div>
          <h2>{title}</h2>
          {description && <p>{description}</p>}
        </div>
        {action}
      </div>
      <div className="chart-card-content">{children}</div>
    </GlassCard>
  )
}
