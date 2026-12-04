/**
 * Tinta de cada cliente en la cinta del día y en los renglones: colores de lápiz de contador,
 * distinguibles entre sí sobre papel claro y sobre tinta oscura. Siempre el mismo por cliente.
 */
const INKS = ['#1F5C45', '#3E6FB0', '#B8741A', '#7A4FA0', '#2A8A8A', '#A3473A', '#5D6E2A', '#B0507E']
export const NO_CLIENT_INK = '#8A958D'

export function inkFor(clientId: number | null | undefined): string {
  if (clientId === null || clientId === undefined) return NO_CLIENT_INK
  return INKS[Math.abs(clientId) % INKS.length]
}

/** Tinta de cada proceso del despacho (para la gráfica "Por proceso"). */
const PROCESS_INKS: Record<string, string> = {
  'Nóminas y Seguridad Social': '#3E6FB0',
  'Contabilidad e Impuestos': '#1F5C45',
  Facturación: '#B8741A',
  'Envío / Gestión de Información': '#2A8A8A',
  'Llamadas y Reuniones': '#7A4FA0',
  'Trámites presenciales': '#A3473A',
  'Administración interna': '#5D6E2A',
}

export function processInk(process: string): string {
  return PROCESS_INKS[process] ?? NO_CLIENT_INK
}
