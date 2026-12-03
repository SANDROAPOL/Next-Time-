import type { HTMLAttributes } from 'react'

export interface GlassCardProps extends HTMLAttributes<HTMLElement> {
  as?: 'article' | 'section' | 'div'
  interactive?: boolean
  padding?: 'sm' | 'md' | 'lg'
}

export function GlassCard({
  as = 'div',
  className = '',
  interactive = false,
  padding = 'md',
  ...props
}: GlassCardProps) {
  const Component = as

  return (
    <Component
      className={`glass glass-card glass-card--${padding}${interactive ? ' glass-hover' : ''}${className ? ` ${className}` : ''}`}
      {...props}
    />
  )
}
