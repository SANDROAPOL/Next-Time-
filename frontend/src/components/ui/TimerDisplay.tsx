import { formatTime } from '../../utils/formatTime'

interface TimerDisplayProps {
  seconds: number
  state?: 'idle' | 'running' | 'paused'
  compact?: boolean
}

export function TimerDisplay({
  compact = false,
  seconds,
  state = 'idle',
}: TimerDisplayProps) {
  const stateLabel = {
    idle: 'Sin iniciar',
    paused: 'En pausa',
    running: 'En curso',
  }[state]

  return (
    <div className={`timer-display${compact ? ' timer-display--compact' : ''}`}>
      <span className={`timer-indicator timer-indicator--${state}`} aria-hidden="true" />
      <time className="timer-value" dateTime={`PT${Math.max(0, Math.floor(seconds))}S`}>
        {formatTime(seconds)}
      </time>
      <span className="timer-state">{stateLabel}</span>
    </div>
  )
}
