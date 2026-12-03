import { useId, type InputHTMLAttributes } from 'react'

interface GlassInputProps extends InputHTMLAttributes<HTMLInputElement> {
  label?: string
  hint?: string
  error?: string
}

export function GlassInput({
  className = '',
  error,
  hint,
  id,
  label,
  ...props
}: GlassInputProps) {
  const generatedId = useId()
  const inputId = id || generatedId
  const descriptionId = `${inputId}-description`

  return (
    <div className="field">
      {label && <label className="field-label" htmlFor={inputId}>{label}</label>}
      <input
        {...props}
        id={inputId}
        className={`glass-input${error ? ' glass-input--error' : ''}${className ? ` ${className}` : ''}`}
        aria-invalid={Boolean(error)}
        aria-describedby={error || hint ? descriptionId : undefined}
      />
      {(error || hint) && (
        <span
          className={`field-hint${error ? ' field-hint--error' : ''}`}
          id={descriptionId}
        >
          {error || hint}
        </span>
      )}
    </div>
  )
}
