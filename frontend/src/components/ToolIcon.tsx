import {
  Calculator,
  Landmark,
  Receipt,
  FileSpreadsheet,
  FileText,
  Folder,
  Globe2,
  Mail,
  MessageCircle,
  PenLine,
  Phone,
  Users,
  Video,
  type LucideIcon,
} from 'lucide-react'

const ICONS: Record<string, LucideIcon> = {
  Excel: FileSpreadsheet,
  Word: FileText,
  PDF: FileText,
  'Visor XML': FileText,
  'Bloc de notas': FileText,
  COI: Calculator,
  NOI: Calculator,
  SAE: Calculator,
  Banco: Landmark,
  FACTURe: Receipt,
  Caja: Receipt,
  PROD: Calculator,
  CONTPAQi: Calculator,
  SUA: Calculator,
  DIOT: FileText,
  DeclaraSAT: FileText,
  Chrome: Globe2,
  Edge: Globe2,
  Firefox: Globe2,
  Safari: Globe2,
  Brave: Globe2,
  WhatsApp: MessageCircle,
  Outlook: Mail,
  Gmail: Mail,
  Correo: Mail,
  Teams: Video,
  Zoom: Video,
  Meet: Video,
  Webex: Video,
  Explorador: Folder,
  Teléfono: Phone,
  'Portal SAT': Landmark,
  'IMSS IDSE': Landmark,
  Reunión: Users,
  Manual: PenLine,
}

/** Ícono de una herramienta conocida (o null si no hay uno propio). */
export function toolIconFor(tool: string): LucideIcon | null {
  return ICONS[tool] ?? null
}

/** Icono pequeño de la herramienta usada en un bloque (Especificación 6.1, Trazabilidad). */
export function ToolChip({ tool }: { tool: string }) {
  const Icon = ICONS[tool]
  return (
    <span className="tool-chip" title={tool}>
      {Icon && <Icon aria-hidden="true" size={12} strokeWidth={2.2} />}
      {tool}
    </span>
  )
}

/** Procesos de Windows que no son trabajo (buscador, menú inicio, instaladores, el propio Next Time). */
const SYSTEM_TOOLS = new Set(
  [
    'searchhost', 'shellhost', 'shellexperiencehost', 'startmenuexperiencehost', 'lockapp', 'logonui',
    'textinputhost', 'msiexec', 'consent', 'openwith', 'rundll32', 'dllhost', 'sihost', 'ctfmon',
    'smartscreen', 'securityhealthsystray', 'searchapp', 'searchui', 'next-time', 'next time', 'nt-server',
  ].map((s) => s.toLowerCase()),
)

export function isSystemTool(tool: string): boolean {
  return SYSTEM_TOOLS.has(tool.trim().toLowerCase())
}

/** Etiquetas de herramientas de un renglón: las primeras 4 y "+N" con el resto en la ayuda. */
export function ToolChips({ tools, max = 4 }: { tools: string[]; max?: number }) {
  const clean = tools.filter((t) => !isSystemTool(t))
  const shown = clean.slice(0, max)
  const rest = clean.slice(max)
  return (
    <div className="tool-chips">
      {shown.map((t) => (
        <ToolChip key={t} tool={t} />
      ))}
      {rest.length > 0 && (
        <span className="tool-more" title={rest.join(', ')}>
          +{rest.length}
        </span>
      )}
    </div>
  )
}
