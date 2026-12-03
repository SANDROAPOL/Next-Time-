export interface ApiErrorPayload {
  detail?: string
  message?: string
}

export interface ApiRequestOptions extends RequestInit {
  suppressToast?: boolean
}
