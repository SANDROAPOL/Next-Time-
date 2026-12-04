import {
  BriefcaseBusiness,
  Building2,
  ChevronDown,
  ChevronUp,
  Folder,
  Plus,
  Search,
  ShieldCheck,
  Tag,
  X,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { EmptyState } from '../components/ui/EmptyState'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import { createClient, fetchClients, updateClient } from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import type { Client, ClientInput } from '../types/api'
import { fluentColorFor, initialsFor } from '../utils/fluentColors'

type StatusFilter = 'all' | 'active' | 'inactive'

interface ClientDraft {
  name: string
  razon_social: string
  rfc: string
  hourly_rate: string
  active: boolean
  paths: string[]
  aspel_empresas: string[]
  keywords: string[]
}

function emptyDraft(): ClientDraft {
  return {
    name: '',
    razon_social: '',
    rfc: '',
    hourly_rate: '0',
    active: true,
    paths: [],
    aspel_empresas: [],
    keywords: [],
  }
}

function draftFromClient(c: Client): ClientDraft {
  return {
    name: c.name,
    razon_social: c.razon_social || '',
    rfc: c.rfc || '',
    hourly_rate: String(c.hourly_rate ?? 0),
    active: Boolean(c.active),
    paths: [...c.paths],
    aspel_empresas: [...c.aspel_empresas],
    keywords: [...c.keywords],
  }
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

  const [search, setSearch] = useState('')
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all')
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const [isCreating, setIsCreating] = useState(false)
  const [draft, setDraft] = useState<ClientDraft>(emptyDraft())

  const [newPath, setNewPath] = useState('')
  const [newAspel, setNewAspel] = useState('')
  const [newKeyword, setNewKeyword] = useState('')

  const [openSections, setOpenSections] = useState({
    n1: true,
    n2: true,
    n3: true,
  })

  const load = useCallback(async () => {
    if (!token) {
      setLoading(false)
      return
    }
    setLoading(true)
    try {
      const list = await fetchClients()
      setClients(list)
      setSelectedId((prev) => {
        if (prev && list.some((c) => c.id === prev)) return prev
        return list[0]?.id ?? null
      })
    } finally {
      setLoading(false)
    }
  }, [token])

  useEffect(() => {
    if (initialized) void load()
  }, [initialized, load])

  const selectedClient = useMemo(
    () => clients.find((c) => c.id === selectedId) ?? null,
    [clients, selectedId],
  )

  useEffect(() => {
    if (isCreating) return
    if (selectedClient) {
      setDraft(draftFromClient(selectedClient))
      setNewPath('')
      setNewAspel('')
      setNewKeyword('')
    }
  }, [selectedClient, isCreating])

  const filteredClients = useMemo(() => {
    const q = search.trim().toLowerCase()
    return clients.filter((c) => {
      if (statusFilter === 'active' && !c.active) return false
      if (statusFilter === 'inactive' && Boolean(c.active)) return false
      if (!q) return true
      return (
        c.name.toLowerCase().includes(q) ||
        (c.razon_social || '').toLowerCase().includes(q) ||
        (c.rfc || '').toLowerCase().includes(q) ||
        c.keywords.some((k) => k.toLowerCase().includes(q)) ||
        c.aspel_empresas.some((a) => a.toLowerCase().includes(q))
      )
    })
  }, [clients, search, statusFilter])

  const activeCount = useMemo(() => clients.filter((c) => Boolean(c.active)).length, [clients])
  const inactiveCount = clients.length - activeCount

  const startCreate = () => {
    setIsCreating(true)
    setDraft(emptyDraft())
    setNewPath('')
    setNewAspel('')
    setNewKeyword('')
  }

  const selectClient = (c: Client) => {
    setIsCreating(false)
    setSelectedId(c.id)
  }

  const discardChanges = () => {
    if (isCreating) {
      setIsCreating(false)
      if (selectedClient) setDraft(draftFromClient(selectedClient))
      return
    }
    if (selectedClient) setDraft(draftFromClient(selectedClient))
  }

  const addItem = (field: 'paths' | 'aspel_empresas' | 'keywords', raw: string, clear: () => void) => {
    const parts = raw
      .split(field === 'paths' ? /\n+/ : /[\n,]+/)
      .map((s) => s.trim())
      .filter(Boolean)
    if (parts.length === 0) return
    setDraft((prev) => ({
      ...prev,
      [field]: Array.from(new Set([...prev[field], ...parts])),
    }))
    clear()
  }

  const removeItem = (field: 'paths' | 'aspel_empresas' | 'keywords', value: string) => {
    setDraft((prev) => ({
      ...prev,
      [field]: prev[field].filter((item) => item !== value),
    }))
  }

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!draft.name.trim()) {
      addToast({ kind: 'error', title: 'Nombre requerido', message: 'Escribe el nombre del cliente.' })
      return
    }
    const payload: ClientInput = {
      name: draft.name.trim(),
      razon_social: draft.razon_social.trim(),
      rfc: draft.rfc.trim().toUpperCase(),
      aspel_empresas: draft.aspel_empresas,
      paths: draft.paths,
      keywords: draft.keywords,
      active: draft.active,
      hourly_rate: Math.max(0, Number(draft.hourly_rate.replace(/[$,\s]/g, '')) || 0),
    }

    setBusy(true)
    try {
      const res = isCreating || !selectedClient
        ? await createClient(payload)
        : await updateClient(selectedClient.id, payload)
      addToast({
        kind: 'success',
        title: isCreating ? 'Cliente creado' : 'Cliente actualizado',
        message: `Eventos pendientes reclasificados: ${res.reclassified_events}`,
      })
      setIsCreating(false)
      await load()
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="fl-page">
      <header className="fl-subhead">
        <div className="fl-subhead-title">
          <h1>Clientes</h1>
          <p className="fl-subtitle">
            Catálogo y reglas de clasificación automática (Niveles 1, 2 y 3)
          </p>
        </div>
        <div className="fl-subhead-actions">
          <span className="fl-badge">
            <ShieldCheck aria-hidden="true" size={13} />
            {isAdmin ? 'Admin' : 'Solo lectura'}
          </span>
          {isAdmin && (
            <button
              className="fl-btn fl-btn--primary"
              onClick={startCreate}
              type="button"
            >
              <Plus aria-hidden="true" size={15} />
              <span>Nuevo cliente</span>
            </button>
          )}
        </div>
      </header>

      {loading ? (
        <div className="fl-card fl-card--pad">
          <SkeletonLoader lines={5} />
        </div>
      ) : clients.length === 0 && !isCreating ? (
        <div className="fl-card fl-card--pad">
          <EmptyState
            description="No hay clientes registrados en el catálogo."
            icon={<BriefcaseBusiness size={24} />}
            title="Catálogo vacío"
          />
        </div>
      ) : (
        <div className="fl-master-detail">
          {/* COLUMNA IZQUIERDA: Lista buscable de clientes */}
          <div className="fl-card">
            <div style={{ padding: '12px 14px', borderBottom: '1px solid var(--fl-divider)', display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="fl-search-wrap">
                <Search aria-hidden="true" className="fl-search-icon" size={15} />
                <input
                  aria-label="Buscar cliente"
                  className="fl-input fl-search-input"
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder="Buscar por nombre, RFC o alias..."
                  type="search"
                  value={search}
                />
              </div>

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div className="fl-segmented">
                  {(
                    [
                      ['all', 'Todos'],
                      ['active', 'Activos'],
                      ['inactive', 'Inactivos'],
                    ] as const
                  ).map(([key, label]) => (
                    <button
                      className={`fl-seg-btn${statusFilter === key ? ' fl-seg-btn--active' : ''}`}
                      key={key}
                      onClick={() => setStatusFilter(key)}
                      type="button"
                    >
                      {label}
                    </button>
                  ))}
                </div>
                <span className="tnum" style={{ fontSize: 12, color: 'var(--fl-text-muted)' }}>
                  {filteredClients.length} clientes
                </span>
              </div>
            </div>

            <div className="fl-list" style={{ maxHeight: 620, overflowY: 'auto' }}>
              {filteredClients.length === 0 ? (
                <div className="fl-card--pad">
                  <EmptyState
                    description="Prueba con otro término de búsqueda o filtro."
                    icon={<Search size={20} />}
                    title="Sin coincidencias"
                  />
                </div>
              ) : (
                filteredClients.map((c) => {
                  const isSelected = !isCreating && c.id === selectedId
                  const color = fluentColorFor(c.name)
                  const ruleCount = c.paths.length + c.aspel_empresas.length + c.keywords.length
                  return (
                    <button
                      className={`fl-list-row fl-list-row--clickable${isSelected ? ' fl-list-row--selected' : ''}`}
                      key={c.id}
                      onClick={() => selectClient(c)}
                      type="button"
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 10, minWidth: 0 }}>
                        <span
                          className="fl-monogram"
                          style={{ background: `${color}1A`, color }}
                        >
                          {initialsFor(c.name)}
                        </span>
                        <div style={{ minWidth: 0 }}>
                          <div style={{ fontWeight: 600, fontSize: 13.5, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {c.name}
                          </div>
                          <div style={{ fontSize: 12, color: 'var(--fl-text-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                            {c.razon_social || 'Sin razón social'}
                          </div>
                          {c.rfc && (
                            <div className="mono" style={{ fontSize: 11, color: 'var(--fl-text-secondary)', marginTop: 1 }}>
                              {c.rfc}
                            </div>
                          )}
                        </div>
                      </div>

                      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: 4, flexShrink: 0 }}>
                        <span className={`fl-badge${c.active ? ' fl-badge--green' : ''}`}>
                          {c.active ? '● Activo' : '● Inactivo'}
                        </span>
                        <span className="fl-badge tnum">
                          {ruleCount} {ruleCount === 1 ? 'regla' : 'reglas'}
                        </span>
                      </div>
                    </button>
                  )
                })
              )}
            </div>

            <div className="fl-card-foot">
              <span>{activeCount} activos · {inactiveCount} inactivos</span>
            </div>
          </div>

          {/* COLUMNA DERECHA: Inspector y Reglas */}
          <form className="fl-col-stack" onSubmit={(e) => void handleSave(e)}>
            {/* Tarjeta de datos generales */}
            <div className="fl-card fl-card--pad" style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
                  <span
                    className="fl-monogram"
                    style={{
                      width: 44,
                      height: 44,
                      fontSize: 15,
                      background: `${fluentColorFor(draft.name || 'Nuevo')}1A`,
                      color: fluentColorFor(draft.name || 'Nuevo'),
                    }}
                  >
                    {initialsFor(draft.name || 'NC')}
                  </span>
                  <div>
                    <h2 style={{ margin: 0, fontSize: 18, fontWeight: 600 }}>
                      {isCreating ? 'Nuevo cliente' : draft.name || 'Selecciona un cliente'}
                    </h2>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 2, flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 12.5, color: 'var(--fl-text-muted)' }}>
                        {draft.razon_social || 'Sin razón social'}
                      </span>
                      {draft.rfc && (
                        <span className="fl-badge mono">{draft.rfc}</span>
                      )}
                    </div>
                  </div>
                </div>

                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8, fontSize: 13, fontWeight: 500 }}>
                  <span>Cliente activo</span>
                  <button
                    aria-checked={draft.active}
                    className={`fl-toggle${draft.active ? ' fl-toggle--on' : ''}`}
                    disabled={!isAdmin}
                    onClick={() => setDraft((d) => ({ ...d, active: !d.active }))}
                    role="switch"
                    type="button"
                  />
                </label>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 10 }}>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--fl-text-secondary)' }}>
                  <span>Nombre comercial</span>
                  <input
                    className="fl-input"
                    disabled={!isAdmin}
                    onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                    placeholder="Ej. Grupo Alfa"
                    required
                    value={draft.name}
                  />
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--fl-text-secondary)' }}>
                  <span>Razón social</span>
                  <input
                    className="fl-input"
                    disabled={!isAdmin}
                    onChange={(e) => setDraft((d) => ({ ...d, razon_social: e.target.value }))}
                    placeholder="Grupo Alfa S.A. de C.V."
                    value={draft.razon_social}
                  />
                </label>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--fl-text-secondary)' }}>
                  <span>RFC</span>
                  <input
                    className="fl-input mono"
                    disabled={!isAdmin}
                    onChange={(e) => setDraft((d) => ({ ...d, rfc: e.target.value.toUpperCase() }))}
                    placeholder="GAL010203XYZ"
                    value={draft.rfc}
                  />
                </label>
                {isAdmin && (
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: 'var(--fl-text-secondary)' }}>
                    <span>Tarifa / hora (MXN)</span>
                    <input
                      className="fl-input tnum"
                      inputMode="decimal"
                      onChange={(e) => setDraft((d) => ({ ...d, hourly_rate: e.target.value }))}
                      placeholder="0"
                      value={draft.hourly_rate}
                    />
                  </label>
                )}
              </div>
            </div>

            {/* Nivel 1 · Rutas de carpeta */}
            <div className="fl-card">
              <div
                className="fl-card-head"
                onClick={() => setOpenSections((s) => ({ ...s, n1: !s.n1 }))}
                style={{ cursor: 'pointer' }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <span className="fl-kpi-icon" style={{ width: 32, height: 32 }}>
                    <Folder size={16} />
                  </span>
                  <div>
                    <h3>Nivel 1 · Rutas de carpeta</h3>
                    <p>Clasifica según la ubicación de los archivos.</p>
                  </div>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span className="fl-badge tnum">{draft.paths.length} {draft.paths.length === 1 ? 'ruta' : 'rutas'}</span>
                  {openSections.n1 ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                </div>
              </div>

              {openSections.n1 && (
                <div className="fl-card--pad" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {draft.paths.length === 0 ? (
                    <span style={{ fontSize: 12.5, color: 'var(--fl-text-muted)' }}>
                      Sin rutas configuradas.
                    </span>
                  ) : (
                    draft.paths.map((p) => (
                      <div className="fl-path-row" key={p}>
                        <code className="mono" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {p}
                        </code>
                        {isAdmin && (
                          <button
                            aria-label={`Quitar ruta ${p}`}
                            className="fl-icon-btn"
                            onClick={() => removeItem('paths', p)}
                            style={{ width: 24, height: 24 }}
                            type="button"
                          >
                            <X size={13} />
                          </button>
                        )}
                      </div>
                    ))
                  )}

                  {isAdmin && (
                    <div style={{ display: 'flex', gap: 8 }}>
                      <input
                        className="fl-input mono"
                        onChange={(e) => setNewPath(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault()
                            addItem('paths', newPath, () => setNewPath(''))
                          }
                        }}
                        placeholder="Escribe una ruta de carpeta (ej. C:\Despacho\Clientes\Alfa\)"
                        value={newPath}
                      />
                      <button
                        className="fl-btn"
                        onClick={() => addItem('paths', newPath, () => setNewPath(''))}
                        type="button"
                      >
                        <Plus size={14} />
                        <span>Agregar ruta</span>
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Nivel 2 · Empresas Aspel / RFC */}
            <div className="fl-card">
              <div
                className="fl-card-head"
                onClick={() => setOpenSections((s) => ({ ...s, n2: !s.n2 }))}
                style={{ cursor: 'pointer' }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <span className="fl-kpi-icon" style={{ width: 32, height: 32 }}>
                    <Building2 size={16} />
                  </span>
                  <div>
                    <h3>Nivel 2 · Empresas Aspel / RFC</h3>
                    <p>Vincula empresas de Aspel COI/NOI/SAE y registros fiscales.</p>
                  </div>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span className="fl-badge tnum">{draft.aspel_empresas.length} reglas</span>
                  {openSections.n2 ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                </div>
              </div>

              {openSections.n2 && (
                <div className="fl-card--pad" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {draft.aspel_empresas.length > 0 && (
                    <div className="fl-chip-wrap">
                      {draft.aspel_empresas.map((item) => (
                        <span className="fl-chip mono" key={item}>
                          <span>{item}</span>
                          {isAdmin && (
                            <button
                              aria-label={`Quitar ${item}`}
                              onClick={() => removeItem('aspel_empresas', item)}
                              type="button"
                            >
                              <X size={12} />
                            </button>
                          )}
                        </span>
                      ))}
                    </div>
                  )}

                  {isAdmin && (
                    <div style={{ display: 'flex', gap: 8 }}>
                      <input
                        className="fl-input"
                        onChange={(e) => setNewAspel(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault()
                            addItem('aspel_empresas', newAspel, () => setNewAspel(''))
                          }
                        }}
                        placeholder="Nombre de empresa o RFC (separados por coma)..."
                        value={newAspel}
                      />
                      <button
                        className="fl-btn"
                        onClick={() => addItem('aspel_empresas', newAspel, () => setNewAspel(''))}
                        type="button"
                      >
                        <Plus size={14} />
                        <span>Agregar</span>
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Nivel 3 · Alias y palabras clave */}
            <div className="fl-card">
              <div
                className="fl-card-head"
                onClick={() => setOpenSections((s) => ({ ...s, n3: !s.n3 }))}
                style={{ cursor: 'pointer' }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <span className="fl-kpi-icon" style={{ width: 32, height: 32 }}>
                    <Tag size={16} />
                  </span>
                  <div>
                    <h3>Nivel 3 · Alias y palabras clave</h3>
                    <p>Identifica al cliente por palabras presentes en el título de ventana o URL.</p>
                  </div>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span className="fl-badge tnum">{draft.keywords.length} alias</span>
                  {openSections.n3 ? <ChevronUp size={16} /> : <ChevronDown size={16} />}
                </div>
              </div>

              {openSections.n3 && (
                <div className="fl-card--pad" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  {draft.keywords.length > 0 && (
                    <div className="fl-chip-wrap">
                      {draft.keywords.map((kw) => (
                        <span className="fl-chip mono" key={kw}>
                          <span>{kw}</span>
                          {isAdmin && (
                            <button
                              aria-label={`Quitar alias ${kw}`}
                              onClick={() => removeItem('keywords', kw)}
                              type="button"
                            >
                              <X size={12} />
                            </button>
                          )}
                        </span>
                      ))}
                    </div>
                  )}

                  {isAdmin && (
                    <div style={{ display: 'flex', gap: 8 }}>
                      <input
                        className="fl-input"
                        onChange={(e) => setNewKeyword(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') {
                            e.preventDefault()
                            addItem('keywords', newKeyword, () => setNewKeyword(''))
                          }
                        }}
                        placeholder="Escribe un alias o palabra clave..."
                        value={newKeyword}
                      />
                      <button
                        className="fl-btn"
                        onClick={() => addItem('keywords', newKeyword, () => setNewKeyword(''))}
                        type="button"
                      >
                        <Plus size={14} />
                        <span>Agregar alias</span>
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>

            {/* Sticky Bottom Action Bar */}
            {isAdmin && (
              <div className="fl-card">
                <div className="fl-card-foot" style={{ borderTop: 0, borderRadius: 8 }}>
                  <span>Al guardar se reclasificarán los eventos pendientes.</span>
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      className="fl-btn"
                      disabled={busy}
                      onClick={discardChanges}
                      type="button"
                    >
                      Descartar cambios
                    </button>
                    <button
                      className="fl-btn fl-btn--primary"
                      disabled={busy}
                      type="submit"
                    >
                      {busy ? 'Guardando...' : 'Guardar y reclasificar'}
                    </button>
                  </div>
                </div>
              </div>
            )}
          </form>
        </div>
      )}
    </section>
  )
}
