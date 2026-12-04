/**
 * Marca de Next Time.
 *
 * Un reloj a las 10:10 cuyas manecillas forman la "palomita" con la que el contador marca una
 * cifra revisada: tiempo registrado y comprobado. La manecilla larga sale de la carátula por un
 * hueco (lo siguiente, "next") y el eje es amarillo marcatextos.
 * Se dibuja con `currentColor`: toma la tinta del lugar donde esté (papel o índice oscuro).
 * Ícono de la app (con fondo): src-tauri/icons/logo.svg.
 */
export function BrandMark({ size = 36, animate = false }: { size?: number; animate?: boolean }) {
  return (
    <svg
      aria-hidden="true"
      className={`brand-svg${animate ? ' brand-svg--animate' : ''}`}
      height={size}
      viewBox="10.5 10 43 43"
      width={size}
    >
      <path
        d="M40.33 15.92A19 19 0 1 0 46.55 20.79"
        fill="none"
        stroke="currentColor"
        strokeLinecap="round"
        strokeOpacity="0.42"
        strokeWidth="3.6"
      />
      <path d="M32 19.2v3" stroke="currentColor" strokeLinecap="round" strokeOpacity="0.42" strokeWidth="2.6" />
      <path className="brand-hour" d="M32 33l-8.29-5.59" stroke="currentColor" strokeLinecap="round" strokeWidth="6.6" />
      <path className="brand-minute" d="M32 33l15.7-20.09" stroke="currentColor" strokeLinecap="round" strokeWidth="3.8" />
      <circle cx="32" cy="33" fill="#FFD23F" r="3.6" />
    </svg>
  )
}
