import { apiRequest } from './http'
import type {
  AppSettings,
  Client,
  ClientInput,
  DaySummaryResponse,
  Meeting,
  ProfitRow,
  SiteRow,
  TeamUser,
  LearnedRule,
  PendingCutsResponse,
  ReportRow,
  TeamDayMember,
  UserInput,
  UserPatch,
} from '../types/api'

/** Equipo activo; con `all` (solo admin) incluye a quienes se dieron de baja. */
export function fetchUsers(all = false): Promise<TeamUser[]> {
  return apiRequest<TeamUser[]>(all ? '/users?all=1' : '/users')
}

export function createUser(input: UserInput): Promise<TeamUser> {
  return apiRequest<TeamUser>('/users', { method: 'POST', body: JSON.stringify(input) })
}

export function updateUser(id: number, patch: UserPatch): Promise<TeamUser> {
  return apiRequest<TeamUser>(`/users/${id}`, { method: 'PATCH', body: JSON.stringify(patch) })
}

/** Dar de baja: ya no entra ni aparece en el equipo; su historial se conserva. */
export function deactivateUser(id: number): Promise<TeamUser> {
  return apiRequest<TeamUser>(`/users/${id}`, { method: 'DELETE' })
}

export function updateUserCost(userId: number, hourlyCost: number): Promise<{ ok: boolean }> {
  return apiRequest(`/users/${userId}/cost`, {
    method: 'PUT',
    body: JSON.stringify({ hourly_cost: hourlyCost }),
  })
}

/** Guarda que ya vio el recorrido de bienvenida de su rol. */
export function markTourDone(done: string): Promise<{ tour_done: string }> {
  return apiRequest('/me/tour', { method: 'PUT', body: JSON.stringify({ done }) })
}

export function changePassword(currentPassword: string, newPassword: string): Promise<{ ok: boolean }> {
  return apiRequest('/me/password', {
    method: 'PUT',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  })
}

// ---------------------------------------------------------------- reuniones
export function fetchCurrentMeeting(): Promise<{ meeting: Meeting | null }> {
  return apiRequest('/meetings/current', { suppressToast: true })
}

export function startMeeting(payload: {
  client_id: number | null
  notes?: string
  process?: string
}): Promise<{ meeting: Meeting }> {
  return apiRequest('/meetings/start', { method: 'POST', body: JSON.stringify(payload) })
}

export function stopMeeting(payload: {
  client_id?: number | null
  notes?: string
}): Promise<{ meeting_id: number; block_id: number; seconds: number }> {
  return apiRequest('/meetings/stop', { method: 'POST', body: JSON.stringify(payload) })
}

// ---------------------------------------------------------------- páginas y apps / rentabilidad
export function fetchSites(dateFrom: string, dateTo: string, everyone = false, userId?: number): Promise<SiteRow[]> {
  const params = new URLSearchParams({ date_from: dateFrom, date_to: dateTo })
  if (everyone) params.set('everyone', 'true')
  if (userId !== undefined) params.set('user_id', String(userId))
  return apiRequest<SiteRow[]>(`/sites?${params.toString()}`)
}

export function fetchProfitability(dateFrom: string, dateTo: string, userId?: number): Promise<ProfitRow[]> {
  const params = new URLSearchParams({ date_from: dateFrom, date_to: dateTo })
  if (userId !== undefined) params.set('user_id', String(userId))
  return apiRequest<ProfitRow[]>(`/reports/profitability?${params.toString()}`)
}

export function fetchProcesses(): Promise<string[]> {
  return apiRequest<string[]>('/processes')
}

export function fetchClients(): Promise<Client[]> {
  return apiRequest<Client[]>('/clients')
}

export function createClient(payload: ClientInput): Promise<{ id: number; reclassified_events: number }> {
  return apiRequest('/clients', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateClient(
  clientId: number,
  payload: ClientInput,
): Promise<{ id: number; reclassified_events: number }> {
  return apiRequest(`/clients/${clientId}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function fetchSettings(): Promise<AppSettings> {
  return apiRequest<AppSettings>('/settings')
}

export function updateSettings(payload: {
  idle_threshold_minutes?: number
  context_window_minutes?: number
  dead_time_min_minutes?: number
  max_recoverable_idle_minutes?: number
}): Promise<AppSettings> {
  return apiRequest<AppSettings>('/settings', {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
}

export function fetchLearnedRules(): Promise<LearnedRule[]> {
  return apiRequest<LearnedRule[]>('/learned-rules')
}

export function fetchDay(day: string, userId?: number): Promise<DaySummaryResponse> {
  const params = new URLSearchParams({ day })
  if (userId !== undefined) params.set('user_id', String(userId))
  return apiRequest<DaySummaryResponse>(`/day?${params.toString()}`)
}

export function fetchPendingCuts(): Promise<PendingCutsResponse> {
  return apiRequest<PendingCutsResponse>('/cuts/pending')
}

export function closeDayCut(
  day: string,
  notes = '',
  userId?: number,
): Promise<{ closed: boolean; day: string; total_seconds: number }> {
  return apiRequest(`/day/${encodeURIComponent(day)}/close`, {
    method: 'POST',
    body: JSON.stringify({ notes, user_id: userId ?? null }),
  })
}

export function patchBlock(
  blockId: number,
  payload: {
    client_id?: number | null
    process?: string
    total_seconds?: number
    notes?: string
    phone?: boolean
    reassign?: boolean
  },
): Promise<{ id: number }> {
  return apiRequest(`/blocks/${blockId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function confirmBlocks(
  ids: number[],
  userId?: number,
): Promise<{ confirmed: number[]; skipped_unclassified: number[] }> {
  return apiRequest('/blocks/confirm', {
    method: 'POST',
    body: JSON.stringify({ ids, user_id: userId ?? null }),
  })
}

export function confirmDay(
  day: string,
  userId?: number,
): Promise<{ confirmed: number[]; skipped_unclassified: number[] }> {
  const params = new URLSearchParams()
  if (userId !== undefined) params.set('user_id', String(userId))
  const qs = params.toString()
  return apiRequest(`/day/${encodeURIComponent(day)}/confirm${qs ? `?${qs}` : ''}`, {
    method: 'POST',
  })
}

export function mergeBlocks(ids: number[], userId?: number): Promise<{ id: number }> {
  return apiRequest('/blocks/merge', {
    method: 'POST',
    body: JSON.stringify({ ids, user_id: userId ?? null }),
  })
}

export function splitBlock(
  blockId: number,
  payload: {
    seconds: number
    client_id: number | null
    process: string
    notes?: string
  },
): Promise<{ id: number }> {
  return apiRequest(`/blocks/${blockId}/split`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function discardBlocks(ids: number[], userId?: number): Promise<{ ok: boolean }> {
  return apiRequest('/blocks/discard', {
    method: 'POST',
    body: JSON.stringify({ ids, user_id: userId ?? null }),
  })
}

export function addManualBlock(payload: {
  day: string
  client_id: number | null
  process: string
  seconds: number
  notes: string
  phone?: boolean
  user_id?: number
}): Promise<{ id: number }> {
  return apiRequest('/blocks/manual', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function resolveIdle(
  idleId: number,
  payload: {
    action: 'discard' | 'keep' | 'reassign'
    client_id?: number | null
    process?: string | null
    notes?: string | null
  },
): Promise<{ status: string; block_id?: number }> {
  return apiRequest(`/idle/${idleId}/resolve`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function fetchTeamDay(day: string): Promise<TeamDayMember[]> {
  return apiRequest<TeamDayMember[]>(`/team/day?day=${encodeURIComponent(day)}`)
}

export function fetchTeamUserDay(targetUserId: number, day: string): Promise<DaySummaryResponse> {
  return apiRequest<DaySummaryResponse>(
    `/team/users/${targetUserId}/day?day=${encodeURIComponent(day)}`,
  )
}

export function fetchReportSummary(
  dateFrom: string,
  dateTo: string,
  userId?: number,
): Promise<ReportRow[]> {
  const params = new URLSearchParams({ date_from: dateFrom, date_to: dateTo })
  if (userId !== undefined) params.set('user_id', String(userId))
  return apiRequest<ReportRow[]>(`/reports/summary?${params.toString()}`)
}
