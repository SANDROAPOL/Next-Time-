import type { ReactNode } from 'react'
import { ArrowDownRight, ArrowUpRight, Minus } from 'lucide-react'

interface StatCardProps {
  label: string
  value: string
  detail?: string
  icon: ReactNode
  tone?: 'violet' | 'cyan' | 'pink' | 'blue'
  trend?: 'up' | 'down' | 'neutral'
}

export function StatCard({
  detail,
  icon,
  label,
  tone = 'violet',
  trend,
  value,
}: StatCardProps) {
  const TrendIcon = trend === 'up' ? ArrowUpRight : trend === 'down' ? ArrowDownRight : Minus

  return (
    <article className={`glass stat-card stat-card--${tone}`}>
      <div className="stat-card-top">
        <span className="stat-card-icon">{icon}</span>
        {trend && (
          <span className={`stat-trend stat-trend--${trend}`}>
            <TrendIcon aria-hidden="true" size={14} />
            {trend === 'neutral' ? '—' : detail}
          </span>
        )}
      </div>
      <p className="stat-label">{label}</p>
      <p className="stat-value">{value}</p>
      {!trend && detail && <p className="stat-detail">{detail}</p>}
    </article>
  )
}
