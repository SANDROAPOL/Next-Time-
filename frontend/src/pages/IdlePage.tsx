import { Briefcase, Coffee, PhoneCall } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useParams, useSearchParams } from 'react-router-dom'
import { BrandMark } from '../components/brand/BrandMark'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassInput } from '../components/ui/GlassInput'
import { GlassSelect } from '../components/ui/GlassSelect'
import { desktop } from '../services/runtime'
import { fetchClients, resolveIdle } from '../services/timetrackerApi'
import type { Client } from '../types/api'

/** Ventana emergente al regresar: ¿qué hiciste mientras no usabas la computadora? */
export function IdlePage() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const minutes = Number(params.get('minutes') || '0')
  const [clients, setClients] = useState<Client[]>([])
  const [clientId, setClientId] = useState('')
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState<string | null>(null)
  const [done, setDone] = useState('')

  useEffect(() => {
    fetchClients()
      .then((c) => setClients(c.filter((x) => x.active)))
      .catch(() => setClients([]))
  }, [])

  async function resolve(action: 'reassign' | 'keep' | 'discard') {
    setBusy(action)
    try {
      await resolveIdle(Number(id), {
        action,
        client_id: action === 'reassign' && clientId ? Number(clientId) : null,
        notes: notes || null,
      })
      setDone(action === 'discard' ? 'Listo, no se contará.' : 'Listo, se sumó a tu día.')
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
          <h1>Estuviste {minutes} min fuera de la computadora</h1>
          <p>¿Qué hiciste en ese tiempo? Así no se pierde el trabajo que no se ve en pantalla.</p>
        </div>
      </header>
      {done ? (
        <p className="idle-done">{done}</p>
      ) : (
        <>
          <section className="idle-option idle-option--main">
            <div className="idle-option-title">
              <PhoneCall size={18} />
              <strong>Reunión o llamada con un cliente</strong>
            </div>
            <div className="idle-fields">
              <GlassSelect
                aria-label="Cliente"
                onChange={(e) => setClientId(e.target.value)}
                options={clients.map((c) => ({ label: c.name, value: String(c.id) }))}
                placeholder="Elige el cliente"
                value={clientId}
              />
              <GlassInput aria-label="Notas" onChange={(e) => setNotes(e.target.value)} placeholder="Notas (opcional)" value={notes} />
            </div>
            <GlassButton disabled={!clientId} loading={busy === 'reassign'} onClick={() => resolve('reassign')} variant="primary">
              Registrar como reunión
            </GlassButton>
          </section>
          <div className="idle-row">
            <button className="idle-option" disabled={!!busy} onClick={() => resolve('keep')} type="button">
              <Briefcase size={18} />
              <span>
                <strong>Seguí con lo mismo</strong>
                <small>Se suma a la actividad anterior</small>
              </span>
            </button>
            <button className="idle-option" disabled={!!busy} onClick={() => resolve('discard')} type="button">
              <Coffee size={18} />
              <span>
                <strong>No fue trabajo</strong>
                <small>Comida, pausa personal</small>
              </span>
            </button>
          </div>
          <button className="idle-later" onClick={() => void desktop('close_window')} type="button">
            Decidir después en el Corte de Día
          </button>
        </>
      )}
    </div>
  )
}
