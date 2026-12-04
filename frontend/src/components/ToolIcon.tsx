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
  Reunión: Users,
  Manual: PenLine,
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
