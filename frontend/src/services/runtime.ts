/** Detecta si la interfaz corre dentro de la app de escritorio (Tauri) o en el navegador. */
export const isDesktop: boolean =
  typeof window !== 'undefined' && '__TAURI_INTERNALS__' in (window as unknown as Record<string, unknown>)

/** Puerto de la API embebida en la app de escritorio. */
export const DESKTOP_API_PORT = 47611

export const API_BASE_URL: string = isDesktop
  ? `http://127.0.0.1:${DESKTOP_API_PORT}/api`
  : import.meta.env.VITE_API_BASE_URL || '/api'

/** Llama un comando de la app de escritorio; en el navegador no hace nada. */
export async function desktop<T = unknown>(command: string, args?: Record<string, unknown>): Promise<T | undefined> {
  if (!isDesktop) return undefined
  const { invoke } = await import('@tauri-apps/api/core')
  return invoke<T>(command, args)
}

/** Escucha un evento de la app de escritorio. Devuelve la función para dejar de escuchar. */
export async function onDesktopEvent<T>(event: string, handler: (payload: T) => void): Promise<() => void> {
  if (!isDesktop) return () => undefined
  const { listen } = await import('@tauri-apps/api/event')
  return listen<T>(event, (e) => handler(e.payload))
}
