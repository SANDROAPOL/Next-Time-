/** Marca de Next Time: un reloj con una flecha hacia adelante. */
export function BrandMark({ size = 36 }: { size?: number }) {
  return (
    <svg aria-hidden="true" className="brand-svg" height={size} viewBox="0 0 40 40" width={size}>
      <rect fill="var(--brand)" height="40" rx="12" width="40" />
      <circle cx="19" cy="21" fill="none" r="10" stroke="#fff" strokeWidth="2.6" />
      <path d="M19 15.5V21l3.6 2.4" fill="none" stroke="#fff" strokeLinecap="round" strokeWidth="2.6" />
      <path d="M28.5 9.5l3 3-3 3" fill="none" stroke="#fff" strokeLinecap="round" strokeLinejoin="round" strokeWidth="2.4" />
    </svg>
  )
}
