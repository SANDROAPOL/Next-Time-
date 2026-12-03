import type { ApiErrorPayload, ApiRequestOptions } from '../types/api'
import { useToastStore } from '../store/toastStore'

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '/api'
const TOKEN_STORAGE_KEY = 'tempo-user-token'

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
    if (!suppressToast) {
      useToastStore.getState().addToast({
        kind: 'error',
        title: 'No se pudo conectar con la API',
        message,
      })
    }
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
    if (!suppressToast) {
      useToastStore.getState().addToast({
        kind: 'error',
        title: 'Error de API',
        message,
      })
    }
    throw new ApiError(message, response.status)
  }

  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}
