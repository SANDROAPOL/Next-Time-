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
