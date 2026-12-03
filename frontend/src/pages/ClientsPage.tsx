import { useCallback, useEffect, useState } from 'react'
import { BriefcaseBusiness, Edit3, Plus } from 'lucide-react'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassCard } from '../components/ui/GlassCard'
import { GlassInput } from '../components/ui/GlassInput'
import { GlassModal } from '../components/ui/GlassModal'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { createClient, fetchClients, updateClient } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import type { Client, ClientInput } from '../types/api'

function splitLinesOrCommas(raw: string): string[] {
  return raw
    .split(/[\n,]+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

export function ClientsPage() {
  const token = useSessionStore((s) => s.token)
  const initialized = useSessionStore((s) => s.initialized)
  const currentUser = useSessionStore((s) => s.currentUser)
  const addToast = useToastStore((s) => s.addToast)
  const isAdmin = currentUser?.role === 'admin'

  const [clients, setClients] = useState<Client[]>([])
  const [loading, setLoading] = useState(true)
  const [busy, setBusy] = useState(false)

  const [modalOpen, setModalOpen] = useState(false)
  const [editingId, setEditingId] = useState<number | null>(null)
  const [name, setName] = useState('')
  const [razonSocial, setRazonSocial] = useState('')
  const [rfc, setRfc] = useState('')
  const [aspel, setAspel] = useState('')
  const [paths, setPaths] = useState('')
  const [keywords, setKeywords] = useState('')
  const [active, setActive] = useState(true)
  const [rate, setRate] = useState('0')

  const load = useCallback(async () => {
    if (!token) return
    setLoading(true)
    try {
      setClients(await fetchClients())
    } finally {
      setLoading(false)
    }
  }, [token])

  useEffect(() => {
    if (initialized) void load()
  }, [initialized, load])

  const openCreate = () => {
    setEditingId(null)
    setName('')
    setRazonSocial('')
    setRfc('')
    setAspel('')
    setPaths('')
    setKeywords('')
    setActive(true)
    setRate('0')
    setModalOpen(true)
  }

  const openEdit = (c: Client) => {
    setEditingId(c.id)
    setName(c.name)
    setRazonSocial(c.razon_social || '')
    setRfc(c.rfc || '')
    setAspel(c.aspel_empresas.join(', '))
    setPaths(c.paths.join('\n'))
    setKeywords(c.keywords.join(', '))
    setActive(Boolean(c.active))
    setRate(String(c.hourly_rate ?? 0))
    setModalOpen(true)
  }

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    const payload: ClientInput = {
      name: name.trim(),
      razon_social: razonSocial.trim(),
      rfc: rfc.trim().toUpperCase(),
      aspel_empresas: splitLinesOrCommas(aspel),
      paths: paths
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean),
      keywords: splitLinesOrCommas(keywords),
      active,
      hourly_rate: Math.max(0, Number(rate.replace(/[$,\s]/g, '')) || 0),
    }
    setBusy(true)
    try {
      const res =
        editingId === null
          ? await createClient(payload)
          : await updateClient(editingId, payload)
      addToast({
        kind: 'success',
        title: editingId === null ? 'Cliente creado' : 'Cliente actualizado',
        message: `Eventos pendientes reclasificados: ${res.reclassified_events}`,
      })
      setModalOpen(false)
      await load()
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="page-stack">
      <header className="page-intro">
        <div>
          <p className="eyebrow">CATÁLOGO Y REGLAS DE CLASIFICACIÓN</p>
          <h2>Clientes</h2>
          <p className="page-description">
            Rutas de carpeta (Nivel 1), empresas Aspel/RFC (Nivel 2) y alias (Nivel 3).
          </p>
        </div>
        {isAdmin && (
          <GlassButton
            icon={<Plus aria-hidden="true" size={16} />}
            onClick={openCreate}
            variant="primary"
          >
            Nuevo cliente
          </GlassButton>
        )}
      </header>

      {loading ? (
        <GlassCard padding="md">
          <SkeletonLoader lines={4} />
        </GlassCard>
      ) : clients.length === 0 ? (
        <GlassCard padding="lg">
          <EmptyState
            description="No hay clientes registrados en el catálogo."
            icon={<BriefcaseBusiness size={24} />}
            title="Catálogo vacío"
          />
        </GlassCard>
      ) : (
        <div className="cards-grid">
          {clients.map((c) => (
            <GlassCard className="client-card" key={c.id} padding="md">
              <div className="client-card-head">
                <div>
                  <h3>{c.name}</h3>
                  <small className="muted-text">{c.razon_social || 'Sin razón social'}</small>
                </div>
                <div className="client-card-actions">
                  <span className={`badge-pill${c.active ? '' : ' badge-pill--muted'}`}>
                    {c.active ? 'Activo' : 'Inactivo'}
                  </span>
                  {isAdmin && (
                    <GlassButton
                      icon={<Edit3 aria-hidden="true" size={14} />}
                      onClick={() => openEdit(c)}
                      size="sm"
                    >
                      Editar
                    </GlassButton>
                  )}
                </div>
              </div>
              <dl className="client-meta">
                <div>
                  <dt>RFC</dt>
                  <dd>{c.rfc || '—'}</dd>
                </div>
                <div>
                  <dt>Aspel</dt>
                  <dd>{c.aspel_empresas.length ? c.aspel_empresas.join(', ') : '—'}</dd>
                </div>
                <div>
                  <dt>Rutas raíz</dt>
                  <dd>
                    {c.paths.length ? (
                      <code className="file-path-code">{c.paths.join(' · ')}</code>
                    ) : (
                      '—'
                    )}
                  </dd>
                </div>
                {isAdmin && (
                  <div>
                    <dt>Tarifa por hora</dt>
                    <dd>{c.hourly_rate ? `$${c.hourly_rate.toLocaleString('es-MX')} MXN` : 'Sin capturar'}</dd>
                  </div>
                )}
                <div>
                  <dt>Alias / Palabras clave</dt>
                  <dd>{c.keywords.length ? c.keywords.join(', ') : '—'}</dd>
                </div>
              </dl>
            </GlassCard>
          ))}
        </div>
      )}

      <GlassModal
        onClose={() => setModalOpen(false)}
        open={modalOpen}
        size="lg"
        title={editingId === null ? 'Nuevo cliente' : 'Editar cliente'}
      >
        <form className="modal-form" onSubmit={(e) => void handleSubmit(e)}>
          <GlassInput
            label="Nombre corto"
            onChange={(e) => setName(e.target.value)}
            required
            value={name}
          />
          <GlassInput
            label="Razón social"
            onChange={(e) => setRazonSocial(e.target.value)}
            value={razonSocial}
          />
          <div className="hm-grid">
            <GlassInput
              label="RFC"
              onChange={(e) => setRfc(e.target.value)}
              value={rfc}
            />
            <GlassInput
              label="Empresas Aspel (separadas por coma)"
              onChange={(e) => setAspel(e.target.value)}
              placeholder="04, 07"
              value={aspel}
            />
          </div>
          <div className="field">
            <label className="field-label" htmlFor="client-paths">
              Rutas raíz de carpeta (una por línea)
            </label>
            <textarea
              className="glass-input glass-textarea"
              id="client-paths"
              onChange={(e) => setPaths(e.target.value)}
              placeholder="Z:\Despacho\Clientes\BS_ECOLOGICO"
              rows={3}
              value={paths}
            />
          </div>
          <GlassInput
            label="Alias y palabras clave (separadas por coma)"
            onChange={(e) => setKeywords(e.target.value)}
            placeholder="BS, BS Ecologico"
            value={keywords}
          />
          <GlassInput
            hint="Se usa en Rentabilidad: horas confirmadas × tarifa."
            inputMode="decimal"
            label="Tarifa por hora que se cobra al cliente (MXN)"
            onChange={(e) => setRate(e.target.value)}
            value={rate}
          />
          <label className="checkbox-row">
            <input
              checked={active}
              onChange={(e) => setActive(e.target.checked)}
              type="checkbox"
            />
            <span>Cliente activo</span>
          </label>
          <div className="modal-actions">
            <GlassButton onClick={() => setModalOpen(false)}>Cancelar</GlassButton>
            <GlassButton loading={busy} type="submit" variant="primary">
              Guardar y reclasificar
            </GlassButton>
          </div>
        </form>
      </GlassModal>
    </section>
  )
}
