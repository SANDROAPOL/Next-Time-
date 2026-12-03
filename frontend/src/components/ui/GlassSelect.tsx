import { useId, type SelectHTMLAttributes } from 'react'

export interface GlassSelectOption {
  label: string
  value: string
  disabled?: boolean
}

interface GlassSelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  label?: string
  options: GlassSelectOption[]
  placeholder?: string
}

export function GlassSelect({
  className = '',
  id,
  label,
  options,
  placeholder,
  ...props
}: GlassSelectProps) {
  const generatedId = useId()
  const selectId = id || generatedId

  return (
    <div className="field">
      {label && <label className="field-label" htmlFor={selectId}>{label}</label>}
      <select
        {...props}
        id={selectId}
        className={`glass-input glass-select${className ? ` ${className}` : ''}`}
      >
        {placeholder && <option value="">{placeholder}</option>}
        {options.map((option) => (
          <option disabled={option.disabled} key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
    </div>
  )
}
