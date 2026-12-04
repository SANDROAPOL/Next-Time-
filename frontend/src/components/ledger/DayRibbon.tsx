import type { IdlePeriod, TimeBlock, TimelineSpan } from '../../types/api'
import { inkFor } from '../../utils/ledgerColors'

interface Props {
  day: string
  timeline: TimelineSpan[]
  blocks: TimeBlock[]
  deadTimes: IdlePeriod[]
  isToday: boolean
  /** Versión chica para las fichas del equipo (sin horas debajo). */
  compact?: boolean
}

const hourOf = (iso: string) => {
  const d = new Date(iso)
  return d.getHours() + d.getMinutes() / 60 + d.getSeconds() / 3600
}

/**
 * Cinta del día: la jornada de izquierda a derecha, cada tramo con la tinta de su cliente y los
 * tiempos muertos tachados en rojo, como se tacha un renglón en el libro.
 */
export function DayRibbon({ timeline, blocks, deadTimes, isToday, compact = false }: Props) {
  const byBlock = new Map(blocks.map((b) => [b.id, b]))
  // servidores anteriores no mandan la cinta: se arma con el inicio y fin de cada bloque
  const source: TimelineSpan[] = timeline.length
    ? timeline
    : blocks
        .filter((b) => b.first_start && b.last_end)
        .map((b) => ({ block_id: b.id, start: b.first_start as string, end: b.last_end as string }))
  const spans = source.filter((t) => byBlock.get(t.block_id ?? -1)?.status !== 'discarded')
  const now = new Date()
  const nowH = now.getHours() + now.getMinutes() / 60
  const marks = [
    ...spans.flatMap((s) => [hourOf(s.start), hourOf(s.end)]),
    ...deadTimes.flatMap((d) => [hourOf(d.start_ts), hourOf(d.end_ts)]),
  ]
  const from = Math.min(8, Math.floor(Math.min(...marks, 24)))
  const to = Math.max(19, Math.ceil(Math.max(...marks, isToday ? nowH : 0)))
  const span = to - from
  const pct = (h: number) => `${(((h - from) / span) * 100).toFixed(3)}%`
  const width = (a: number, b: number) => `${Math.max(0.25, ((b - a) / span) * 100).toFixed(3)}%`
  const ticks: number[] = []
  for (let h = from; h <= to; h += span > 12 ? 3 : 2) ticks.push(h)

  return (
    <figure aria-label="Cinta del día" className={`ribbon${compact ? ' ribbon--compact' : ''}`}>
      <div className="ribbon-track">
        {spans.map((s, i) => {
          const b = byBlock.get(s.block_id ?? -1)
          const a = hourOf(s.start)
          const z = hourOf(s.end)
          return (
            <span
              className="ribbon-seg"
              key={`${s.start}-${i}`}
              style={{
                left: pct(a),
                width: width(a, z),
                background: inkFor(b?.client_id),
                animationDelay: `${Math.round(((a - from) / span) * 900)}ms`,
              }}
              title={`${b?.client_name ?? 'Sin cliente'} · ${b?.process ?? ''}`}
            />
          )
        })}
        {deadTimes.map((d) => (
          <span
            className="ribbon-seg ribbon-seg--dead"
            key={d.id}
            style={{
              left: pct(hourOf(d.start_ts)),
              width: width(hourOf(d.start_ts), hourOf(d.end_ts)),
              animationDelay: `${Math.round(((hourOf(d.start_ts) - from) / span) * 900) + 250}ms`,
            }}
            title="Fuera de la computadora, sin explicar"
          />
        ))}
        {isToday && nowH > from && nowH < to && <span className="ribbon-now" style={{ left: pct(nowH) }} />}
      </div>
      {!compact && (
        <div className="ribbon-hours" aria-hidden="true">
          {ticks.map((h) => (
            <span key={h} style={{ left: pct(h) }}>
              {h}:00
            </span>
          ))}
        </div>
      )}
    </figure>
  )
}
