"""Motor de clasificación: detecta Cliente y Categoría de Proceso de cada evento.

Niveles (orden estricto de prioridad, sección 3 de la especificación):
  1. Exacta     – la ruta del archivo cae dentro de una ruta raíz del cliente.
  2. Sistema    – encabezado de Aspel (COI/NOI/SAE) o portal fiscal: empresa, número o RFC.
  3. Heurística – alias / palabras clave del cliente en título, archivo o URL.
  4. Contexto   – herencia temporal para mensajería/correo (ver consolidation.py,
                  porque necesita los eventos vecinos).

Todo aquí son funciones puras: fáciles de probar y de reutilizar en el agente.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from urllib.parse import urlparse

# ---------------------------------------------------------------- procesos
NOMINAS = "Nóminas y Seguridad Social"
IMPUESTOS = "Contabilidad e Impuestos"
FACTURACION = "Facturación"
ENVIO = "Envío / Gestión de Información"
LLAMADAS = "Llamadas y Reuniones"
TRAMITES = "Trámites presenciales"
INTERNO = "Administración interna"
SIN_CLASIFICAR = "Sin clasificar"

PROCESSES = [NOMINAS, IMPUESTOS, FACTURACION, ENVIO, LLAMADAS, TRAMITES, INTERNO, SIN_CLASIFICAR]

# ---------------------------------------------------------------- herramientas
# nombre de ejecutable (minúsculas, sin .exe) -> etiqueta mostrada en Trazabilidad
TOOL_BY_PROCESS = {
    "excel": "Excel", "winword": "Word", "microsoft excel": "Excel", "microsoft word": "Word",
    "coi": "COI", "aspelcoi": "COI", "noi": "NOI", "aspelnoi": "NOI", "sae": "SAE", "aspelsae": "SAE",
    "acrobat": "PDF", "acrord32": "PDF", "foxitpdfreader": "PDF", "foxitreader": "PDF",
    "sumatrapdf": "PDF", "preview": "PDF", "vista previa": "PDF", "adobe acrobat reader": "PDF",
    "chrome": "Chrome", "google chrome": "Chrome", "msedge": "Edge", "microsoft edge": "Edge",
    "firefox": "Firefox", "safari": "Safari", "brave": "Brave",
    "whatsapp": "WhatsApp", "whatsapp.root": "WhatsApp",
    "outlook": "Outlook", "microsoft outlook": "Outlook", "olk": "Outlook", "mail": "Correo",
    "thunderbird": "Correo", "explorer": "Explorador", "finder": "Explorador",
    "teams": "Teams", "ms-teams": "Teams", "microsoft teams": "Teams", "zoom": "Zoom",
    "notepad": "Bloc de notas", "xmlviewer": "Visor XML",
}
BROWSERS = {"Chrome", "Edge", "Firefox", "Safari", "Brave"}
ASPEL = {"COI", "NOI", "SAE"}
COMM_TOOLS = {"WhatsApp", "Outlook", "Correo", "Gmail", "Teams"}

WEB_TOOLS = {  # dominio -> herramienta (para apps web dentro del navegador)
    "web.whatsapp.com": "WhatsApp",
    "mail.google.com": "Gmail",
    "outlook.office.com": "Outlook",
    "outlook.live.com": "Outlook",
}

# ---------------------------------------------------------------- portales
NOMINA_DOMAINS = ("idse.imss.gob.mx", "imss.gob.mx", "sua", "infonavit.org.mx", "infonavit")
SAT_DOMAINS = ("sat.gob.mx",)
FACTURA_DOMAINS = ("facturacion", "facturama", "factura", "contpaqi", "timbrado")
PORTAL_DOMAINS = NOMINA_DOMAINS + SAT_DOMAINS

# Palabras clave por proceso (ya normalizadas: minúsculas, sin acentos)
PROCESS_KEYWORDS = {
    NOMINAS: ["nomina", "nominas", "prenomina", "timbrado de nomina", "finiquito", "aguinaldo",
              "cuotas", "incidencias", "imss", "idse", "sua", "infonavit", "ptu", "recibos de nomina",
              "liquidacion", "vacaciones", "sbc"],
    FACTURACION: ["factura", "facturas", "facturacion", "cfdi", "complemento de pago", "rep",
                  "carta porte", "cancelacion", "nota de credito", "emision"],
    IMPUESTOS: ["impuesto", "impuestos", "declaracion", "declaraciones", "provisional", "anual",
                "diot", "opinion de cumplimiento", "papel de trabajo", "papel trabajo", "iva", "isr",
                "xml", "balanza", "contabilidad electronica", "conciliacion bancaria", "poliza",
                "polizas", "estados financieros", "estado de cuenta", "auxiliar", "depreciacion",
                "declarasat", "buzon tributario"],
}
# Orden de desempate si dos procesos empatan en coincidencias
PROCESS_TIEBREAK = [NOMINAS, FACTURACION, IMPUESTOS]


# ================================================================ utilidades
def norm(text: str | None) -> str:
    """minúsculas, sin acentos, separadores (_ - . / \\) convertidos en espacio."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[_\-\.\\/,;:|()\[\]{}+]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def norm_path(p: str | None) -> str:
    if not p:
        return ""
    p = unicodedata.normalize("NFKD", p)
    p = "".join(c for c in p if not unicodedata.combining(c))
    return p.replace("\\", "/").rstrip("/").lower()


def looks_like_path(s: str) -> bool:
    return bool(re.match(r"^([a-zA-Z]:[\\/]|\\\\|/)", s or ""))


def word_re(term: str) -> re.Pattern:
    return re.compile(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])")


def tool_for(process_name: str, url: str = "") -> str:
    """Etiqueta de herramienta para la columna Trazabilidad."""
    if url:
        host = urlparse(url if "://" in url else "https://" + url).hostname or ""
        for dom, tool in WEB_TOOLS.items():
            if host.endswith(dom):
                return tool
    p = (process_name or "").strip().lower()
    p = re.sub(r"\.(exe|app)$", "", p)
    if p in TOOL_BY_PROCESS:
        return TOOL_BY_PROCESS[p]
    for key, tool in TOOL_BY_PROCESS.items():
        if key in p:
            return tool
    return process_name.rsplit(".", 1)[0] if process_name else "Otro"


def url_host_path(url: str) -> tuple[str, str]:
    if not url:
        return "", ""
    u = urlparse(url if "://" in url else "https://" + url)
    return (u.hostname or "").lower(), (u.path or "") + ("?" + u.query if u.query else "")


def is_portal(url: str) -> bool:
    host, _ = url_host_path(url)
    return any(d in host for d in PORTAL_DOMAINS)


def is_comm(tool: str) -> bool:
    return tool in COMM_TOOLS


# ================================================================ catálogo compilado
@dataclass
class CompiledClient:
    id: int
    name: str
    paths: list[str]
    rfc: str
    razon_norm: str
    name_norm: str
    empresas: set[str]
    keywords: list[tuple[str, re.Pattern]]  # (término normalizado, regex)


def compile_catalog(clients: list[dict]) -> list[CompiledClient]:
    out = []
    for c in clients:
        kws = set()
        for k in c.get("keywords", []) + [c.get("name") or "", c.get("razon_social") or "", c.get("rfc") or ""]:
            nk = norm(k)
            if nk:
                kws.add(nk)
        # razón social sin el régimen societario también funciona como alias
        rs = re.sub(r"\b(s ?a|s de r ?l|de c ?v|sa de cv|s de rl de cv|sc|sapi)\b", " ", norm(c.get("razon_social")))
        rs = re.sub(r"\s+", " ", rs).strip()
        if len(rs) >= 4:
            kws.add(rs)
        out.append(CompiledClient(
            id=c["id"], name=c["name"],
            paths=[norm_path(p) for p in c.get("paths", []) if p],
            rfc=(c.get("rfc") or "").upper().strip(),
            razon_norm=norm(c.get("razon_social")),
            name_norm=norm(c.get("name")),
            empresas={str(e).lstrip("0") or "0" for e in c.get("aspel_empresas", [])},
            keywords=sorted(((k, word_re(k)) for k in kws), key=lambda kv: -len(kv[0])),
        ))
    return out


# ================================================================ niveles 1-3
RFC_RE = re.compile(r"\b([A-ZÑ&]{3,4}\d{6}[A-Z0-9]{3})\b")
EMPRESA_RE = re.compile(r"empresa\s*(?:no\.?|num\.?|#)?\s*0*(\d{1,3})\s*(?:[-–:]\s*(.+))?", re.I)


def level1_path(file_path: str, title: str, catalog: list[CompiledClient]) -> int | None:
    candidates = [norm_path(file_path)]
    if looks_like_path(title):  # p. ej. Explorador con "ruta completa en la barra de título"
        candidates.append(norm_path(title.split(" - ")[0]))
    best, best_len = None, -1
    for cand in filter(None, candidates):
        for c in catalog:
            for root in c.paths:
                if (cand == root or cand.startswith(root + "/")) and len(root) > best_len:
                    best, best_len = c.id, len(root)
    return best


def level2_system(tool: str, title: str, url: str, catalog: list[CompiledClient]) -> int | None:
    if tool not in ASPEL and not is_portal(url):
        return None
    # RFC visible en barra de título o sesión del portal
    for rfc in RFC_RE.findall((title or "").upper()):
        for c in catalog:
            if c.rfc and c.rfc == rfc:
                return c.id
    m = EMPRESA_RE.search(title or "")
    if m:
        num = m.group(1).lstrip("0") or "0"
        name_part = norm(m.group(2) or "")
        if name_part:  # el nombre de la empresa es más confiable que el número
            for c in catalog:
                if c.razon_norm and (c.razon_norm in name_part or name_part in c.razon_norm):
                    return c.id
                if c.name_norm and c.name_norm in name_part:
                    return c.id
        hits = [c.id for c in catalog if num in c.empresas]
        if len(hits) == 1:
            return hits[0]
    return None


def level3_keywords(title: str, file_path: str, url: str, catalog: list[CompiledClient]) -> int | None:
    fname = file_path.replace("\\", "/").rsplit("/", 1)[-1] if file_path else ""
    host, path = url_host_path(url)
    text = " ".join(filter(None, [norm(title), norm(fname), norm(path)]))
    if not text:
        return None
    best_len, winners = 0, set()
    for c in catalog:
        for term, rx in c.keywords:
            if len(term) < best_len:
                break  # keywords van ordenadas de mayor a menor longitud
            if rx.search(text):
                if len(term) > best_len:
                    best_len, winners = len(term), {c.id}
                else:
                    winners.add(c.id)
                break
    return winners.pop() if len(winners) == 1 else None  # empate = ambiguo


# ================================================================ proceso
def detect_process(tool: str, title: str, file_path: str, url: str) -> str | None:
    """Categoría por aplicación + palabras clave. None = no determinable por sí solo."""
    if tool == "NOI":
        return NOMINAS
    if tool == "COI":
        return IMPUESTOS
    if tool == "SAE":
        return FACTURACION
    host, path = url_host_path(url)
    fname = file_path.replace("\\", "/").rsplit("/", 1)[-1] if file_path else ""
    # la ruta completa cuenta: carpetas como "...\\Nominas\\" o "...\\Impuestos\\" son pista
    text = " ".join(filter(None, [norm(title), norm(file_path), norm(path), norm(host)]))
    if fname.lower().endswith(".xml"):
        return IMPUESTOS
    scores = {}
    for proc, kws in PROCESS_KEYWORDS.items():
        n = sum(1 for k in kws if word_re(k).search(text))
        if n:
            scores[proc] = n
    if scores:
        top = max(scores.values())
        for proc in PROCESS_TIEBREAK:
            if scores.get(proc) == top:
                return proc
    if host:
        if any(d in host for d in NOMINA_DOMAINS):
            return NOMINAS
        if any(d in host for d in FACTURA_DOMAINS):
            return FACTURACION
        if any(d in host for d in SAT_DOMAINS):
            return IMPUESTOS
    if is_comm(tool):
        return ENVIO
    return None


@dataclass
class RuleResult:
    client_id: int | None
    level: int | None
    process: str | None
    tool: str


def classify(process_name: str, title: str, file_path: str, url: str,
             catalog: list[CompiledClient]) -> RuleResult:
    """Niveles 1-3 (stateless). El nivel 4 se aplica en consolidation.apply_context."""
    tool = tool_for(process_name, url)
    cid, level = level1_path(file_path, title, catalog), 1
    if cid is None:
        cid, level = level2_system(tool, title, url, catalog), 2
    if cid is None:
        cid, level = level3_keywords(title, file_path, url, catalog), 3
    if cid is None:
        level = None
    return RuleResult(cid, level, detect_process(tool, title, file_path, url), tool)
