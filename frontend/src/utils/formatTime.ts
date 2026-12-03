export function formatTime(totalSeconds: number): string {
  const seconds = Math.max(0, Math.floor(totalSeconds))
  const hours = Math.floor(seconds / 3600)
  const minutes = Math.floor((seconds % 3600) / 60)
  const remainder = seconds % 60

  return [hours, minutes, remainder]
    .map((part) => String(part).padStart(2, '0'))
    .join(':')
}

export function formatHM(totalSeconds: number): string {
  const mins = Math.max(0, Math.round(totalSeconds / 60))
  const h = Math.floor(mins / 60)
  const m = mins % 60
  if (h === 0) return `${m} min`
  return `${h} h ${String(m).padStart(2, '0')} min`
}

export function formatClockHM(totalSeconds: number): string {
  const mins = Math.max(0, Math.round(totalSeconds / 60))
  const h = Math.floor(mins / 60)
  const m = mins % 60
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`
}

function toLocalIsoDate(d: Date): string {
  const y = d.getFullYear()
  const m = String(d.getMonth() + 1).padStart(2, '0')
  const day = String(d.getDate()).padStart(2, '0')
  return `${y}-${m}-${day}`
}

export function todayIso(): string {
  return toLocalIsoDate(new Date())
}

export function yesterdayIso(): string {
  const d = new Date()
  d.setDate(d.getDate() - 1)
  return toLocalIsoDate(d)
}

export function monthStartIso(): string {
  const d = new Date()
  d.setDate(1)
  return toLocalIsoDate(d)
}

export function formatShortTimestamp(iso?: string | null): string {
  if (!iso) return ''
  const idx = iso.indexOf('T')
  if (idx !== -1) return iso.slice(idx + 1, idx + 6)
  return iso.slice(0, 16)
}
