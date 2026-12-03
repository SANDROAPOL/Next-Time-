import { Square, Users } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { fetchClients, fetchCurrentMeeting, startMeeting, stopMeeting } from '../services/timetrackerApi'
import { useToastStore } from '../store/toastStore'
import type { Client, Meeting } from '../types/api'
import { formatHM, formatTime } from '../utils/formatTime'
import { GlassButton } from './ui/GlassButton'
import { GlassInput } from './ui/GlassInput'
import { GlassModal } from './ui/GlassModal'
import { GlassSelect } from './ui/GlassSelect'

/** Escucha cambios de reunión entre componentes (barra superior, panel compacto). */
const MEETING_EVENT = 'nt-meeting-changed'

interface Props {
  compact?: boolean
  onSaved?: () => void
}

/** Botón para cronometrar reuniones y llamadas que la computadora no ve. */
export function MeetingButton({ compact = false, onSaved }: Props) {
  const addToast = useToastStore((s) => s.addToast)
  const [meeting, setMeeting] = useState<Meeting | null>(null)
  const [now, setNow] = useState(Date.now())
  const [open, setOpen] = useState(false)
  const [clients, setClients] = useState<Client[]>([])
  const [clientId, setClientId] = useState('')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)

  const refresh = useCallback(async () => {
    try {
      setMeeting((await fetchCurrentMeeting()).meeting)
    } catch {
      // sin sesión o sin conexión: el botón queda inactivo
    }
  }, [])

  useEffect(() => {
    void refresh()
    const poll = window.setInterval(refresh, 30_000)
    const onChange = () => void refresh()
    window.addEventListener(MEETING_EVENT, onChange)
    return () => {
      window.clearInterval(poll)
      window.removeEventListener(MEETING_EVENT, onChange)
    }
  }, [refresh])

  useEffect(() => {
    if (!meeting) return
    const t = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(t)
  }, [meeting])

  async function openDialog() {
    setNotes('')
    setClientId(meeting?.client_id ? String(meeting.client_id) : '')
    setOpen(true)
    try {
      setClients((await fetchClients()).filter((c) => c.active))
    } catch {
      setClients([])
    }
  }

  async function submit() {
    setBusy(true)
    try {
      const cid = clientId ? Number(clientId) : null
      if (meeting) {
        const r = await stopMeeting({ client_id: cid, ...(notes ? { notes } : {}) })
        addToast({ kind: 'success', title: 'Reunión registrada', message: `Se agregaron ${formatHM(r.seconds)} a tu día.` })
        onSaved?.()
      } else {
        await startMeeting({ client_id: cid, notes })
      }
      setOpen(false)
      await refresh()
      window.dispatchEvent(new Event(MEETING_EVENT))
    } catch {
      // el error ya se mostró como aviso
    } finally {
      setBusy(false)
    }
  }

  const elapsed = meeting ? Math.max(0, (now - new Date(meeting.start_ts).getTime()) / 1000) : 0
  const clientName = (id: number | null) => clients.find((c) => c.id === id)?.name

  return (
    <>
      <button
        className={`meeting-button${meeting ? ' meeting-button--live' : ''}${compact ? ' meeting-button--compact' : ''}`}
        onClick={openDialog}
        title={meeting ? 'Detener y guardar la reunión' : 'Cronometrar una reunión o llamada'}
        type="button"
      >
        {meeting ? <Square aria-hidden="true" size={14} /> : <Users aria-hidden="true" size={16} />}
        <span>{meeting ? formatTime(elapsed) : 'Reunión'}</span>
        {meeting && <span className="meeting-dot" aria-hidden="true" />}
      </button>

      <GlassModal onClose={() => setOpen(false)} open={open} size="sm" title={meeting ? 'Terminar reunión' : 'Iniciar reunión o llamada'}>
        <div className="modal-form">
          <p className="modal-lead">
            {meeting
              ? `Llevas ${formatHM(elapsed)}${meeting.client_id && clientName(meeting.client_id) ? ` con ${clientName(meeting.client_id)}` : ''}. Se guardará como un bloque de “Llamadas y Reuniones”.`
              : 'El reloj corre aunque no uses la computadora. Al detenerlo, el tiempo se suma a tu día.'}
          </p>
          <GlassSelect
            label="Cliente"
            onChange={(e) => setClientId(e.target.value)}
            options={clients.map((c) => ({ label: c.name, value: String(c.id) }))}
            placeholder="Sin cliente por ahora"
            value={clientId}
          />
          <GlassInput label="Notas (opcional)" onChange={(e) => setNotes(e.target.value)} placeholder="Ej. Revisión de la declaración anual" value={notes} />
          <div className="modal-actions">
            <GlassButton onClick={() => setOpen(false)}>Cancelar</GlassButton>
            <GlassButton loading={busy} onClick={submit} variant={meeting ? 'danger' : 'primary'}>
              {meeting ? 'Detener y guardar' : 'Iniciar'}
            </GlassButton>
          </div>
        </div>
      </GlassModal>
    </>
  )
}
