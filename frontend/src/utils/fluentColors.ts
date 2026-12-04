export const FLUENT_CHART_PALETTE = [
  '#0067C0',
  '#6B5CE7',
  '#00877A',
  '#B56500',
  '#7C4DFF',
  '#2B88D8',
  '#D83B01',
  '#6B7280',
]

/** Color determinista de la paleta Fluent para clientes y procesos. */
export function fluentColorFor(key?: string | null): string {
  const label = (key || '').trim()
  if (!label || label === 'Sin asignar' || label === 'Sin cliente') {
    return '#B56500'
  }
  let hash = 0
  for (let i = 0; i < label.length; i++) {
    hash = (hash * 31 + label.charCodeAt(i)) >>> 0
  }
  return FLUENT_CHART_PALETTE[hash % (FLUENT_CHART_PALETTE.length - 1)]
}

/** Iniciales de 2 letras para avatares y monogramas. */
export function initialsFor(name?: string | null): string {
  if (!name) return 'NT'
  const parts = name.trim().split(/\s+/).filter(Boolean)
  if (parts.length === 0) return 'NT'
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase()
  return `${parts[0][0] || ''}${parts[1][0] || ''}`.toUpperCase()
}

/** Desplaza una fecha ISO (YYYY-MM-DD) N días. */
export function shiftIsoDay(iso: string, deltaDays: number): string {
  const d = new Date(`${iso}T12:00:00`)
  if (Number.isNaN(d.getTime())) return iso
  d.setDate(d.getDate() + deltaDays)
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}
