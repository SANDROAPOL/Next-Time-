/**
 * Marca de Next Time.
 *
 * Un reloj a las 10:10 cuyas manecillas forman la "palomita" con la que el contador marca una
 * cifra revisada: tiempo registrado y comprobado. La manecilla larga sale de la carátula por un
 * hueco (lo siguiente, "next") y el eje es amarillo marcatextos.
 * Fuente maestra: src-tauri/icons/logo.svg (de ahí salen el favicon y los íconos de Windows).
 */
export function BrandMark({ size = 36, animate = false }: { size?: number; animate?: boolean }) {
  return (
    <svg
      aria-hidden="true"
      className={`brand-svg${animate ? ' brand-svg--animate' : ''}`}
      height={size}
      viewBox="0 0 64 64"
      width={size}
    >
      <path d="M32 1C60.5 1 63 3.5 63 32S60.5 63 32 63 1 60.5 1 32 3.5 1 32 1Z" fill="#4E3F94" />
      <path d="M40.33 15.92A19 19 0 1 0 46.55 20.79" fill="none" stroke="#C9BFF5" strokeLinecap="round" strokeWidth="3.2" />
      <path d="M32 19.2v3" stroke="#C9BFF5" strokeLinecap="round" strokeWidth="2.4" />
      <path className="brand-hour" d="M32 33l-8.29-5.59" stroke="#fff" strokeLinecap="round" strokeWidth="6.4" />
      <path className="brand-minute" d="M32 33l15.7-20.09" stroke="#fff" strokeLinecap="round" strokeWidth="3.6" />
      <circle cx="32" cy="33" fill="#FFD25A" r="3.4" />
    </svg>
  )
}
