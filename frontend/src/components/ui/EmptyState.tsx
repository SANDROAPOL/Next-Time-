import type { ReactNode } from 'react'

interface EmptyStateProps {
  title: string
  description: string
  icon: ReactNode
  action?: ReactNode
}

export function EmptyState({ action, description, icon, title }: EmptyStateProps) {
  return (
    <div className="empty-state">
      <span className="empty-state-icon">{icon}</span>
      <h3>{title}</h3>
      <p>{description}</p>
      {action && <div className="empty-state-action">{action}</div>}
    </div>
  )
}
