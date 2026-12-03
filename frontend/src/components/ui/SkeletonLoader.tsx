interface SkeletonLoaderProps {
  lines?: number
  className?: string
  height?: number
}

export function SkeletonLoader({
  className = '',
  height = 16,
  lines = 3,
}: SkeletonLoaderProps) {
  return (
    <div
      aria-busy="true"
      aria-label="Cargando contenido"
      className={`skeleton-stack${className ? ` ${className}` : ''}`}
      role="status"
    >
      {Array.from({ length: Math.max(1, lines) }, (_, index) => (
        <span
          className="glass-skeleton"
          key={index}
          style={{ height, width: index === lines - 1 ? '62%' : '100%' }}
        />
      ))}
    </div>
  )
}
