import { useCallback, useEffect, useState } from 'react'
import { Brain, Save, Settings2 } from 'lucide-react'
import { EmptyState } from '../components/ui/EmptyState'
import { GlassButton } from '../components/ui/GlassButton'
import { GlassCard } from '../components/ui/GlassCard'
import { GlassInput } from '../components/ui/GlassInput'
import { SkeletonLoader } from '../components/ui/SkeletonLoader'
import {
  fetchClients,
  fetchLearnedRules,
  fetchSettings,
  updateSettings,
} from '../services/timetrackerApi'
import { useSessionStore } from '../store/sessionStore'
import { useToastStore } from '../store/toastStore'
import { PasswordCard, TeamCostCard } from '../components/AccountCards'
import type { Client, LearnedRule } from '../types/api'

export function SettingsPage() {
  const token = useSessionStore((s) => s.token)
  const initialized = useSessionStore((s) => s.initialized)
  const currentUser = useSessionStore((s) => s.currentUser)
  const addToast = useToastStore((s) => s.addToast)
  const isAdmin = currentUser?.role === 'admin'

  const [idleThreshold, setIdleThreshold] = useState('5')
  const [contextWindow, setContextWindow] = useState('5')
  const [deadTimeMin, setDeadTimeMin] = useState('10')
  const [maxIdle, setMaxIdle] = useState('240')
  const [rules, setRules] = useState<LearnedRule[]>([])
  const [clients, setClients] = useState<Client[]>([])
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
      setMaxIdle(settingsRes.max_recoverable_idle_minutes || '240')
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
        max_recoverable_idle_minutes: Number(maxIdle),
      })
      addToast({ kind: 'success', title: 'Configuración actualizada' })
      await load()
    } finally {
      setSaving(false)
    }
  }

  const clientName = (cid: number) =>
    clients.find((c) => c.id === cid)?.name || `Cliente #${cid}`

  return (
    <section className="page-stack">
      <header className="page-intro">
        <div>
          <p className="eyebrow">PARÁMETROS Y ETAPA 2</p>
          <h2>Ajustes y reglas aprendidas</h2>
          <p className="page-description">
            Umbrales del motor heurístico, tiempos muertos y memoria automática de reasignaciones.
          </p>
        </div>
      </header>

      {loading ? (
        <GlassCard padding="md">
          <SkeletonLoader lines={4} />
        </GlassCard>
      ) : (
        <>
          <GlassCard padding="md">
            <div className="section-heading">
              <div>
                <h3>Parámetros del motor</h3>
                <p>
                  {isAdmin
                    ? 'Valores globales aplicados al algoritmo y al corte de día.'
                    : 'Solo el Administrador puede modificar estos umbrales.'}
                </p>
              </div>
              <Settings2 aria-hidden="true" size={18} />
            </div>

            <form className="settings-form" onSubmit={(e) => void handleSave(e)}>
              <div className="hm-grid">
                <GlassInput
                  disabled={!isAdmin}
                  label="Umbral inactividad (3–10 min)"
                  max={10}
                  min={3}
                  onChange={(e) => setIdleThreshold(e.target.value)}
                  type="number"
                  value={idleThreshold}
                />
                <GlassInput
                  disabled={!isAdmin}
                  label="Ventana herencia Nivel 4 (1–5 min)"
                  max={5}
                  min={1}
                  onChange={(e) => setContextWindow(e.target.value)}
                  type="number"
                  value={contextWindow}
                />
                <GlassInput
                  disabled={!isAdmin}
                  label="Hueco mínimo tiempo muerto (min)"
                  max={60}
                  min={3}
                  onChange={(e) => setDeadTimeMin(e.target.value)}
                  type="number"
                  value={deadTimeMin}
                />
                <GlassInput
                  disabled={!isAdmin}
                  label="Tope inactividad recuperable (min)"
                  max={720}
                  min={30}
                  onChange={(e) => setMaxIdle(e.target.value)}
                  type="number"
                  value={maxIdle}
                />
              </div>
              {isAdmin && (
                <div className="modal-actions">
                  <GlassButton
                    icon={<Save aria-hidden="true" size={15} />}
                    loading={saving}
                    type="submit"
                    variant="primary"
                  >
                    Guardar parámetros
                  </GlassButton>
                </div>
              )}
            </form>
          </GlassCard>

          <GlassCard padding="md">
            <div className="section-heading">
              <div>
                <h3>Reglas aprendidas (Etapa 2 · {rules.length})</h3>
                <p>Firmas memorizadas automáticamente al reasignar bloques en la bandeja.</p>
              </div>
              <Brain aria-hidden="true" size={18} />
            </div>

            {rules.length === 0 ? (
              <EmptyState
                description="Cuando reasignes un archivo o URL sin clasificar, el sistema guardará aquí la regla para futuras jornadas."
                icon={<Brain size={24} />}
                title="Aún no hay reglas aprendidas"
              />
            ) : (
              <div className="table-scroll">
                <table className="tt-table">
                  <thead>
                    <tr>
                      <th>Tipo</th>
                      <th>Patrón detectado</th>
                      <th>Cliente</th>
                      <th>Proceso</th>
                      <th>Aciertos</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rules.map((r) => (
                      <tr className="tt-row" key={r.id}>
                        <td>
                          <span className="badge-pill">{r.signature_type}</span>
                        </td>
                        <td>
                          <code className="file-path-code">{r.pattern_preview}</code>
                        </td>
                        <td>
                          <strong>{clientName(r.client_id)}</strong>
                        </td>
                        <td>{r.process}</td>
                        <td>{r.confidence_hits}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </GlassCard>
          {isAdmin && <TeamCostCard />}
          <PasswordCard />
        </>
      )}
    </section>
  )
}
