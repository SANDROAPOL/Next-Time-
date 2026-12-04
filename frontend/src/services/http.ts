import type { ApiErrorPayload, ApiRequestOptions } from '../types/api'
import { useToastStore } from '../store/toastStore'

import { useConnectionStore } from '../store/connectionStore'
import { API_BASE_URL } from './runtime'

export const TOKEN_STORAGE_KEY = 'nt-token'

/** Se llama cuando la API responde 401 (sesión vencida o cerrada). */
let onUnauthorized: (() => void) | null = null
export function setUnauthorizedHandler(fn: () => void): void {
  onUnauthorized = fn
}

export class ApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

function getActiveToken(): string {
  try {
    return localStorage.getItem(TOKEN_STORAGE_KEY) || ''
  } catch {
    return ''
  }
}

function getErrorMessage(payload: unknown, fallback: string): string {
  if (typeof payload === 'string' && payload.trim()) return payload
  if (payload && typeof payload === 'object') {
    const body = payload as ApiErrorPayload
    if (body.detail) return body.detail
    if (body.message) return body.message
  }
  return fallback
}

export async function apiRequest<T>(
  path: string,
  options: ApiRequestOptions = {},
): Promise<T> {
  const { suppressToast = false, headers, ...requestOptions } = options
  const endpoint = `${API_BASE_URL.replace(/\/$/, '')}/${path.replace(/^\//, '')}`
  let response: Response
  const requestHeaders = new Headers(headers)
  if (!requestHeaders.has('Accept')) requestHeaders.set('Accept', 'application/json')

  const token = getActiveToken()
  if (token && !requestHeaders.has('Authorization')) {
    requestHeaders.set('Authorization', `Bearer ${token}`)
  }
  if (typeof requestOptions.body === 'string' && !requestHeaders.has('Content-Type')) {
    requestHeaders.set('Content-Type', 'application/json')
  }

  try {
    response = await fetch(endpoint, {
      ...requestOptions,
      headers: requestHeaders,
    })
  } catch (error) {
    const message = error instanceof Error ? error.message : 'Error de conexión.'
    // sin red: lo explica el aviso fijo "Sin conexión" (no se llena de errores)
    useConnectionStore.getState().setOffline(true)
    throw new ApiError(message, 0)
  }

  if (!response.ok) {
    const body = await response.text()
    let payload: unknown = body
    try {
      payload = body ? JSON.parse(body) : undefined
    } catch {
      payload = body
    }
    const message = getErrorMessage(payload, `La solicitud falló (${response.status}).`)
    if (response.status === 503) {
      // sin conexión con la base: el aviso fijo lo explica; no se llenan de errores
      useConnectionStore.getState().setOffline(true)
      throw new ApiError(message, 503)
    }
    if (response.status === 401 && !path.includes('login')) {
      onUnauthorized?.()
      throw new ApiError(message, 401)
    }
    if (!suppressToast) {
      useToastStore.getState().addToast({
        kind: 'error',
        title: 'No se pudo completar',
        message,
      })
    }
    throw new ApiError(message, response.status)
  }

  useConnectionStore.getState().setOffline(false)
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}
