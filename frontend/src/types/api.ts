export interface ApiErrorPayload {
  detail?: string
  message?: string
}

export interface ApiRequestOptions extends RequestInit {
  suppressToast?: boolean
}

export type UserRole = 'contador' | 'coordinador' | 'admin'

export interface SessionUser {
  id: number
  username?: string
  name: string
  role: UserRole
  email?: string | null
  /** Sigue con la contraseña de prueba (pública): hay que cambiarla. */
  default_password?: boolean
  /** Recorrido de bienvenida ya visto ("contador:1"); vacío si es nuevo. */
  tour_done?: string
}

export interface Meeting {
  id: number
  user_id: number
  client_id: number | null
  process: string
  notes: string
  start_ts: string
  end_ts: string | null
  block_id: number | null
}

export interface SiteRow {
  client: string
  label: string
  kind: 'web' | 'app'
  seconds: number
  top: { title: string; seconds: number }[]
}

export interface ProfitRow {
  client: string
  seconds: number
  hours: number
  revenue: number
  cost: number
  margin: number
  margin_pct: number | null
}

export interface TeamUser {
  id: number
  name: string
  role: UserRole
  email?: string | null
  hourly_cost: number
  username?: string
  active?: boolean
}

export interface UserInput {
  name: string
  email: string
  role: UserRole
  password: string
  hourly_cost: number
}

export interface UserPatch {
  name?: string
  email?: string
  role?: UserRole
  hourly_cost?: number
  active?: boolean
  password?: string
}

export interface Client {
  id: number
  name: string
  razon_social: string | null
  rfc: string | null
  aspel_empresas: string[]
  paths: string[]
  keywords: string[]
  active: number | boolean
  hourly_rate?: number
}

export interface ClientInput {
  name: string
  razon_social: string
  rfc: string
  aspel_empresas: string[]
  paths: string[]
  keywords: string[]
  active: boolean
  hourly_rate?: number
}

export interface AppSettings {
  idle_threshold_minutes?: string
  context_window_minutes?: string
  sample_seconds?: string
  dead_time_min_minutes?: string
  max_recoverable_idle_minutes?: string
  [key: string]: string | undefined
}

export interface BlockFile {
  tool: string
  label: string
  path: string
  url: string
  seconds: number
}

export interface TimeBlock {
  id: number
  day: string
  client_id: number | null
  client_name: string | null
  process: string
  status: 'pending' | 'confirmed' | 'discarded' | string
  origin: 'auto' | 'adjusted' | 'manual' | string
  origin_label: string
  auto_seconds: number
  adjustment_seconds: number
  total_seconds: number
  tools: string[]
  files: BlockFile[]
  detection: string | null
  first_start: string | null
  last_end: string | null
  event_count: number
  notes: string
}

export interface IdlePeriod {
  id: number
  user_id: number
  agent_idle_id: string
  day: string
  start_ts: string
  end_ts: string
  seconds: number
  status: string
  source?: 'agent' | 'gap' | string
  block_id: number | null
}

export interface DayTotals {
  tracked: number
  confirmed: number
  pending: number
  unclassified: number
}

export interface DayClosure {
  id?: number
  user_id: number
  day: string
  closed_at: string
  closed_by: number
  total_seconds: number
  notes: string
}

/** Tramo real de actividad en la cinta del día. */
export interface TimelineSpan {
  block_id: number | null
  start: string
  end: string
}

export interface DaySummaryResponse {
  user_id: number
  day: string
  blocks: TimeBlock[]
  dead_times: IdlePeriod[]
  idle: IdlePeriod[]
  timeline?: TimelineSpan[]
  unclassified: TimeBlock[]
  closed: boolean
  /** El día se cerró solo a las 23:59 y el usuario aún debe completarlo. */
  auto_closed?: boolean
  closure: DayClosure | null
  blocking_reasons: string[]
  can_close: boolean
  totals: DayTotals
  user?: {
    id: number
    username?: string
    name: string
    role: UserRole
  }
  can_view?: boolean
  can_edit?: boolean
}

export interface PendingCutsResponse {
  days: string[]
}

export interface TeamDayMember {
  user_id: number
  username: string
  name: string
  role: UserRole
  day: string
  closed: boolean
  auto_closed?: boolean
  closed_at: string | null
  can_inspect: boolean
  can_edit: boolean
  total_seconds: number | null
  confirmed_seconds: number | null
}

export interface ReportRow {
  client: string | null
  process: string
  seconds: number
  cost: number
}

export interface LearnedRule {
  id: number
  signature_hash: string
  signature_type: string
  pattern_preview: string
  client_id: number
  process: string
  confidence_hits: number
  created_by: number | null
  updated_at: string
}
