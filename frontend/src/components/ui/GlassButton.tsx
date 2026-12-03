import type { ButtonHTMLAttributes, ReactNode } from 'react'
import { LoaderCircle } from 'lucide-react'

export type GlassButtonVariant = 'primary' | 'ghost' | 'danger'

interface GlassButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: GlassButtonVariant
  size?: 'sm' | 'md' | 'lg'
  icon?: ReactNode
  loading?: boolean
}

export function GlassButton({
  children,
  className = '',
  icon,
  loading = false,
  size = 'md',
  type = 'button',
  variant = 'ghost',
  disabled,
  ...props
}: GlassButtonProps) {
  return (
    <button
      className={`glass-button glass-button--${variant} glass-button--${size}${className ? ` ${className}` : ''}`}
      type={type}
      disabled={disabled || loading}
      aria-busy={loading}
      {...props}
    >
      {loading ? <LoaderCircle aria-hidden="true" className="spin" size={16} /> : icon}
      <span>{children}</span>
    </button>
  )
}
