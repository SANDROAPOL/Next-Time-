import { X } from 'lucide-react'
import { Cell, Pie, PieChart, ResponsiveContainer, Tooltip } from 'recharts'
import type { TimeBlock } from '../../types/api'
import { formatClockHM } from '../../utils/formatTime'
import { inkFor, processInk } from '../../utils/ledgerColors'
import { canAnimate } from '../../utils/motion'
import { CountUp } from '../motion/CountUp'

export type DonutMode = 'client' | 'process'

export interface DonutSlice {
  key: string
  name: string
  seconds: number
  color: string
  pct: number
}

/** Llave de agrupación de un bloque según el modo (la misma que usa el filtro de la tabla). */
export function sliceKey(b: TimeBlock, mode: DonutMode): string {
  return mode === 'client' ? (b.client_id === null ? 'none' : String(b.client_id)) : b.process || 'Sin clasificar'
}

export function buildSlices(blocks: TimeBlock[], mode: DonutMode): DonutSlice[] {
  const map = new Map<string, { name: string; seconds: number; color: string }>()
  for (const b of blocks) {
    if (b.status === 'discarded' || b.total_seconds <= 0) continue
    const key = sliceKey(b, mode)
    const cur = map.get(key)
    if (cur) cur.seconds += b.total_seconds
    else
      map.set(key, {
        name: mode === 'client' ? b.client_name || 'Sin cliente' : b.process || 'Sin clasificar',
        seconds: b.total_seconds,
        color: mode === 'client' ? inkFor(b.client_id) : processInk(b.process),
      })
  }
  const sum = Array.from(map.values()).reduce((a, v) => a + v.seconds, 0) || 1
  return Array.from(map.entries())
    .map(([key, v]) => ({ key, ...v, pct: Math.round((v.seconds / sum) * 100) }))
    .sort((a, b) => b.seconds - a.seconds)
}

interface Props {
  slices: DonutSlice[]
  total: number
  mode: DonutMode
  onMode: (m: DonutMode) => void
  filter: string | null
  onFilter: (key: string | null) => void
}

/**
 * Distribución del día en una dona (de la rama feat/fluent-ui de Emmanuel, en el estilo del libro):
 * por cliente o por proceso; al tocar un segmento o un renglón de la leyenda se filtra la tabla.
 */
export function DayDonut({ slices, total, mode, onMode, filter, onFilter }: Props) {
  const toggle = (key: string) => onFilter(filter === key ? null : key)
  const active = slices.find((s) => s.key === filter)
  const max = Math.max(1, ...slices.map((s) => s.seconds))

  return (
    <section className="donut-card" aria-label="Distribución del tiempo">
      <header className="donut-head">
        <div>
          <h3>Distribución del tiempo</h3>
          <p>Toca un segmento para ver solo esos bloques.</p>
        </div>
        <div className="segmented" role="tablist">
          {(['client', 'process'] as const).map((m) => (
            <button
              aria-selected={mode === m}
              className={`segmented-btn${mode === m ? ' is-active' : ''}`}
              key={m}
              onClick={() => {
                onMode(m)
                onFilter(null)
              }}
              role="tab"
              type="button"
            >
              {m === 'client' ? 'Por cliente' : 'Por proceso'}
            </button>
          ))}
        </div>
      </header>

      <div className="donut-body">
        <div className="donut-wrap">
          <ResponsiveContainer>
            <PieChart>
              <Pie
                animationDuration={900}
                animationEasing="ease-out"
                cx="50%"
                cy="50%"
                data={slices}
                dataKey="seconds"
                innerRadius="68%"
                isAnimationActive={canAnimate()}
                nameKey="name"
                onClick={(_d, index) => {
                  const s = slices[index]
                  if (s) toggle(s.key)
                }}
                outerRadius="98%"
                paddingAngle={slices.length > 1 ? 1.5 : 0}
                startAngle={90}
                endAngle={-270}
                stroke="var(--sheet)"
                strokeWidth={2}
              >
                {slices.map((s) => (
                  <Cell
                    fill={s.color}
                    key={s.key}
                    opacity={filter && filter !== s.key ? 0.28 : 1}
                    style={{ cursor: 'pointer', outline: 'none' }}
                  />
                ))}
              </Pie>
              <Tooltip
                contentStyle={{
                  background: 'var(--sheet)',
                  border: '1px solid var(--ink)',
                  borderRadius: 10,
                  color: 'var(--ink)',
                  fontSize: 13,
                }}
                formatter={(v) => formatClockHM(Number(v))}
              />
            </PieChart>
          </ResponsiveContainer>
          <div className="donut-center">
            <strong>
              <CountUp format={formatClockHM} value={active ? active.seconds : total} />
            </strong>
            <small>{active ? active.name : 'Total del día'}</small>
          </div>
        </div>

        <ul className="donut-legend">
          {slices.map((s) => (
            <li key={s.key}>
              <button
                aria-pressed={filter === s.key}
                className={`donut-row${filter === s.key ? ' is-active' : ''}${filter && filter !== s.key ? ' is-dim' : ''}`}
                onClick={() => toggle(s.key)}
                type="button"
              >
                <i className="ledger-swatch" style={{ background: s.color }} />
                <span className="donut-row-name">{s.name}</span>
                <span className="donut-row-bar">
                  <span style={{ width: `${(s.seconds / max) * 100}%`, background: s.color }} />
                </span>
                <b>{formatClockHM(s.seconds)}</b>
                <em>{s.pct}%</em>
              </button>
            </li>
          ))}
        </ul>
      </div>

      {active && (
        <button className="donut-filter" onClick={() => onFilter(null)} type="button">
          Viendo solo: <strong>{active.name}</strong>
          <X aria-hidden="true" size={14} />
        </button>
      )}
    </section>
  )
}
