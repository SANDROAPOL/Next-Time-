/** Detecta si la interfaz corre dentro de la app de escritorio (Tauri) o en el navegador. */
export const isDesktop: boolean =
  typeof window !== 'undefined' && '__TAURI_INTERNALS__' in (window as unknown as Record<string, unknown>)

/**
 * Dirección de la API. En el navegador es relativa (`/api`); en la app de escritorio la da
 * la propia app (puerto local aleatorio por sesión de Windows, o un servidor central).
 */
export let API_BASE_URL: string = import.meta.env.VITE_API_BASE_URL || '/api'

/**
 * Modo ligero para escritorio remoto: sin desenfoques, animaciones ni transiciones, que por RDP
 * se transmiten como video y hacen lenta la interfaz. Automático en sesiones remotas; se puede
 * forzar con localStorage "nt-rdp-lite" = "on" | "off".
 */
export let isLiteMode = false

function applyLiteMode(remote: boolean) {
  let forced: string | null = null
  try {
    forced = localStorage.getItem('nt-rdp-lite')
  } catch {
    forced = null
  }
  isLiteMode = forced === 'on' || (forced !== 'off' && remote)
  document.documentElement.classList.toggle('rdp-lite', isLiteMode)
}

/** Debe terminar antes de la primera llamada a la API. */
export async function initRuntime(): Promise<void> {
  if (!isDesktop) {
    applyLiteMode(false)
    return
  }
  const { invoke } = await import('@tauri-apps/api/core')
  const remote = await invoke<boolean>('is_remote_session').catch(() => false)
  applyLiteMode(remote)
  API_BASE_URL = await invoke<string>('api_base')
}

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
