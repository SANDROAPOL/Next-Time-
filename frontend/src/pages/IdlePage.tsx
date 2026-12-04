import { Briefcase, PhoneCall, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { BrandMark } from '../components/brand/BrandMark'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassInput } from '../components/ui/GlassInput'
import { GlassSelect } from '../components/ui/GlassSelect'
import { desktop } from '../services/runtime'
import { fetchClients, fetchProcesses, resolveIdle } from '../services/timetrackerApi'
import type { Client } from '../types/api'

/** Notificación de retorno (Especificación 5.1): tres acciones sobre el tiempo inactivo. */
export function IdlePage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const minutes = Number(params.get('minutes') || '0')
  const [clients, setClients] = useState<Client[]>([])
  const [processes, setProcesses] = useState<string[]>([])
  const [clientId, setClientId] = useState('')
  const [process, setProcess] = useState('Llamadas y Reuniones')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [done, setDone] = useState('')

  useEffect(() => {
    fetchClients()
      .then((c) => setClients(c.filter((x) => x.active)))
      .catch(() => setClients([]))
    fetchProcesses()
      .then((p) => setProcesses(p.filter((x) => x !== 'Sin clasificar')))
      .catch(() => setProcesses([]))
  }, [])

  async function resolve(action: 'discard' | 'keep' | 'reassign') {
    setBusy(action)
    try {
      await resolveIdle(Number(id), {
        action,
        client_id: action === 'reassign' && clientId ? Number(clientId) : null,
        process: action === 'reassign' ? process : null,
        notes: action === 'reassign' && notes ? notes : null,
      })
      setDone(action === 'discard' ? 'Tiempo descartado.' : 'Listo, el tiempo se sumó a tu día.')
      window.setTimeout(() => void desktop('close_window'), 900)
    } catch {
      setBusy(null)
    }
  }

  return (
    <div className="idle-shell">
      <header className="idle-head">
        <BrandMark size={32} />
        <div>
          <h1>Estuviste inactivo durante {minutes} minutos.</h1>
          <p>¿Qué deseas hacer con este tiempo?</p>
        </div>
      </header>
      {done ? (
        <p className="idle-done">{done}</p>
      ) : (
        <>
          <div className="idle-row">
            <button className="idle-option" disabled={!!busy} onClick={() => resolve('discard')} type="button">
              <Trash2 size={18} />
              <span>
                <strong>1. Descartar tiempo</strong>
                <small>Comida, descanso personal</small>
              </span>
            </button>
            <button className="idle-option" disabled={!!busy} onClick={() => resolve('keep')} type="button">
              <Briefcase size={18} />
              <span>
                <strong>2. Mantener en la actividad anterior</strong>
                <small>Revisaba documentos físicos o impresos</small>
              </span>
            </button>
          </div>
          <section className="idle-option idle-option--main">
            <div className="idle-option-title">
              <PhoneCall size={18} />
              <strong>3. Reasignar a llamada o reunión</strong>
            </div>
            <div className="idle-fields">
              <GlassSelect
                aria-label="Cliente"
                onChange={(e) => setClientId(e.target.value)}
                options={clients.map((c) => ({ label: c.name, value: String(c.id) }))}
                placeholder="Cliente"
                value={clientId}
              />
              <GlassSelect
                aria-label="Proceso"
                onChange={(e) => setProcess(e.target.value)}
                options={processes.map((p) => ({ label: p, value: p }))}
                value={process}
              />
            </div>
            <GlassInput aria-label="Notas" onChange={(e) => setNotes(e.target.value)} placeholder="Notas (opcional): llamada con el cliente, junta presencial…" value={notes} />
            <GlassButton disabled={!clientId} loading={busy === 'reassign'} onClick={() => resolve('reassign')} variant="primary">
              Registrar como llamada o reunión
            </GlassButton>
          </section>
        </>
      )}
    </div>
  )
}
