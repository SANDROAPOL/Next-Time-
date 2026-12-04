import {
  ArrowRight,
  Brain,
  ChevronDown,
  ChevronUp,
  Save,
  Search,
  Settings2,
  ShieldCheck,
} from 'lucide-react'
import { useCallback, useEffect, useMemo, useState } from 'react'
import { PasswordCard, TeamCostCard } from '../components/AccountCards'
import { EmptyState } from '../components/ui/EmptyState'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import {
  fetchClients,
  fetchLearnedRules,
  fetchSettings,
  updateSettings,
} from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import type { Client, LearnedRule } from '../types/api'
import { fluentColorFor } from '../utils/fluentColors'

interface StepperRowProps {
  title: string
  description: string
  value: string
  min: number
  max: number
  disabled: boolean
  onChange: (next: string) => void
}

function StepperSettingRow({
  description,
  disabled,
  max,
  min,
  onChange,
  title,
  value,
}: StepperRowProps) {
  const num = Number(value) || min
  const step = (delta: number) => {
    const next = Math.min(max, Math.max(min, num + delta))
    onChange(String(next))
  }

  return (
    <div className="fl-list-row" style={{ padding: '14px 16px' }}>
      <div style={{ minWidth: 0 }}>
        <div style={{ fontWeight: 600, fontSize: 13.5 }}>{title}</div>
        <div style={{ fontSize: 12.5, color: 'var(--fl-text-muted)', marginTop: 2 }}>
          {description}
        </div>
      </div>

      <div className="fl-stepper" style={{ flexShrink: 0 }}>
        <input
          aria-label={title}
          disabled={disabled}
          max={max}
          min={min}
          onChange={(e) => onChange(e.target.value)}
          type="number"
          value={value}
        />
        <span>min</span>
        <button
          aria-label={`Disminuir ${title}`}
          disabled={disabled || num <= min}
          onClick={() => step(-1)}
          type="button"
        >
          <ChevronDown size={14} />
        </button>
        <button
          aria-label={`Aumentar ${title}`}
          disabled={disabled || num >= max}
          onClick={() => step(1)}
          type="button"
        >
          <ChevronUp size={14} />
        </button>
      </div>
    </div>
  )
}

export function SettingsPage() {
  const token = useSessionStore((s) => s.token)
  const initialized = useSessionStore((s) => s.initialized)
  const currentUser = useSessionStore((s) => s.currentUser)
  const addToast = useToastStore((s) => s.addToast)
  const isAdmin = currentUser?.role === 'admin'

  const [idleThreshold, setIdleThreshold] = useState('5')
  const [contextWindow, setContextWindow] = useState('5')
  const [deadTimeMin, setDeadTimeMin] = useState('10')
  const [rules, setRules] = useState<LearnedRule[]>([])
  const [clients, setClients] = useState<Client[]>([])
  const [ruleSearch, setRuleSearch] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    if (!token) {
      setLoading(false)
      return
    }
    setLoading(true)
    try {
      const [settingsRes, rulesRes, clientsRes] = await Promise.all([
        fetchSettings(),
        fetchLearnedRules(),
        fetchClients(),
      ])
      setIdleThreshold(settingsRes.idle_threshold_minutes || '5')
      setContextWindow(settingsRes.context_window_minutes || '5')
      setDeadTimeMin(settingsRes.dead_time_min_minutes || '10')
      setRules(rulesRes)
      setClients(clientsRes)
    } finally {
      setLoading(false)
    }
  }, [token])

  useEffect(() => {
    if (initialized) void load()
  }, [initialized, load])

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault()
    setSaving(true)
    try {
      await updateSettings({
        idle_threshold_minutes: Number(idleThreshold),
        context_window_minutes: Number(contextWindow),
        dead_time_min_minutes: Number(deadTimeMin),
      })
      addToast({ kind: 'success', title: 'Configuración actualizada' })
      await load()
    } finally {
      setSaving(false)
    }
  }

  const clientName = useCallback(
    (cid: number) => clients.find((c) => c.id === cid)?.name || `Cliente #${cid}`,
    [clients],
  )

  const filteredRules = useMemo(() => {
    const q = ruleSearch.trim().toLowerCase()
    if (!q) return rules
    return rules.filter(
      (r) =>
        r.pattern_preview.toLowerCase().includes(q) ||
        r.process.toLowerCase().includes(q) ||
        r.signature_type.toLowerCase().includes(q) ||
        clientName(r.client_id).toLowerCase().includes(q),
    )
  }, [clientName, ruleSearch, rules])

  return (
    <section className="fl-settings-col">
      <header className="fl-subhead">
        <div className="fl-subhead-title">
          <h1>Configuración</h1>
          <p className="fl-subtitle">
            Parámetros del motor heurístico y memoria automática de reasignaciones (Etapa 2).
          </p>
        </div>
        <span className="fl-badge">
          <ShieldCheck size={13} />
          {isAdmin ? 'Admin · Edición habilitada' : 'Solo lectura'}
        </span>
      </header>

      {loading ? (
        <div className="fl-card fl-card--pad">
          <SkeletonLoader lines={5} />
        </div>
      ) : (
        <>
          {/* Sección 1: Parámetros del motor */}
          <form className="fl-card" onSubmit={(e) => void handleSave(e)}>
            <div className="fl-card-head">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span className="fl-kpi-icon" style={{ width: 34, height: 34 }}>
                  <Settings2 size={17} />
                </span>
                <div>
                  <h3>Parámetros del motor</h3>
                  <p>
                    {isAdmin
                      ? 'Valores globales del motor. Si alguien no cierra su día, se cierra solo a las 23:59.'
                      : 'Solo el Administrador puede modificar estos umbrales.'}
                  </p>
                </div>
              </div>
            </div>

            <div className="fl-list">
              <StepperSettingRow
                description="Minutos sin actividad antes de marcar tiempo inactivo (3–10 min)"
                disabled={!isAdmin}
                max={10}
                min={3}
                onChange={setIdleThreshold}
                title="Umbral de inactividad"
                value={idleThreshold}
              />
              <StepperSettingRow
                description="Ventana de minutos para herencia de contexto Nivel 4 (1–5 min)"
                disabled={!isAdmin}
                max={5}
                min={1}
                onChange={setContextWindow}
                title="Ventana de contexto (Nivel 4)"
                value={contextWindow}
              />
              <StepperSettingRow
                description="Hueco mínimo en minutos para considerar un bloque muerto recuperable (3–60 min)"
                disabled={!isAdmin}
                max={60}
                min={3}
                onChange={setDeadTimeMin}
                title="Hueco mínimo de tiempo muerto"
                value={deadTimeMin}
              />
            </div>

            {isAdmin && (
              <div className="fl-card-foot">
                <span>Los cambios aplican a los próximos eventos detectados.</span>
                <button
                  className="fl-btn fl-btn--primary"
                  disabled={saving}
                  type="submit"
                >
                  <Save size={14} />
                  <span>{saving ? 'Guardando...' : 'Guardar parámetros'}</span>
                </button>
              </div>
            )}
          </form>

          {/* Sección 2: Reglas aprendidas (Etapa 2) */}
          <div className="fl-card">
            <div className="fl-card-head">
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <span className="fl-kpi-icon" style={{ width: 34, height: 34 }}>
                  <Brain size={17} />
                </span>
                <div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <h3>Reglas aprendidas automáticamente</h3>
                    <span className="fl-badge tnum">{rules.length} reglas</span>
                  </div>
                  <p>Firmas memorizadas al reasignar bloques en la bandeja.</p>
                </div>
              </div>

              <div className="fl-search-wrap" style={{ width: 240 }}>
                <Search aria-hidden="true" className="fl-search-icon" size={14} />
                <input
                  aria-label="Buscar regla aprendida"
                  className="fl-input fl-input--sm fl-search-input"
                  onChange={(e) => setRuleSearch(e.target.value)}
                  placeholder="Buscar patrón o cliente..."
                  type="search"
                  value={ruleSearch}
                />
              </div>
            </div>

            {filteredRules.length === 0 ? (
              <div className="fl-card--pad">
                <EmptyState
                  description="Cuando reasignes un archivo o URL sin clasificar, el sistema guardará aquí la regla para futuras jornadas."
                  icon={<Brain size={24} />}
                  title={rules.length === 0 ? 'Aún no hay reglas aprendidas' : 'Sin coincidencias'}
                />
              </div>
            ) : (
              <div className="fl-list" style={{ maxHeight: 420, overflowY: 'auto' }}>
                {filteredRules.map((r) => {
                  const cname = clientName(r.client_id)
                  const dotColor = fluentColorFor(cname)
                  return (
                    <div className="fl-list-row" key={r.id}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0, flex: 1, flexWrap: 'wrap' }}>
                        <code className="fl-chip mono" style={{ maxWidth: 260, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {r.pattern_preview}
                        </code>
                        <ArrowRight size={14} style={{ color: 'var(--fl-text-muted)', flexShrink: 0 }} />
                        <div style={{ minWidth: 0 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontWeight: 600, fontSize: 13 }}>
                            <span className="fl-dot" style={{ background: dotColor }} />
                            <span>{cname}</span>
                          </div>
                          <div style={{ fontSize: 12, color: 'var(--fl-text-muted)' }}>
                            {r.process}
                          </div>
                        </div>
                      </div>

                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                        <span className="fl-badge">{r.signature_type}</span>
                        <span className="fl-badge tnum">
                          {r.confidence_hits} {r.confidence_hits === 1 ? 'vez' : 'veces'}
                        </span>
                      </div>
                    </div>
                  )
                })}
              </div>
            )}
          </div>

          {isAdmin && <TeamCostCard />}
          <PasswordCard />
        </>
      )}
    </section>
  )
}
