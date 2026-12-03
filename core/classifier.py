"""Motor de clasificación: detecta Cliente y Categoría de Proceso de cada evento.

Niveles (orden estricto de prioridad):
  1. Exacta       – la ruta del archivo cae dentro de una ruta raíz del cliente.
  2. Sistema      – encabezado de Aspel (COI/NOI/SAE) o portal fiscal: empresa, número o RFC.
  2.5 Aprendida   – Etapa 2 (level=5): firma específica aprendida del historial (learned_rules).
  3. Heurística   – alias / palabras clave del cliente en título, archivo o URL.
  4. Contexto     – herencia temporal para mensajería/correo (ver consolidation.py,
                    porque necesita los eventos vecinos).

Todo aquí son funciones puras: fáciles de probar y de reutilizar en el agente.
"""
from __future__ import annotations

import hashlib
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

# Títulos genéricos que NUNCA deben generar una regla aprendida global (Etapa 2)
GENERIC_WINDOW_TITLES = {
    "",
    "whatsapp",
    "whatsapp web",
    "outlook",
    "microsoft outlook",
    "correo",
    "mail",
    "gmail",
    "bandeja de entrada",
    "inbox",
    "recibidos",
    "enviados",
    "borradores",
    "google chrome",
    "chrome",
    "microsoft edge",
    "edge",
    "mozilla firefox",
    "firefox",
    "safari",
    "brave",
    "opera",
    "sin titulo",
    "untitled",
    "inicio",
    "home",
    "nueva pestana",
    "new tab",
    "explorador de archivos",
    "explorador",
    "file explorer",
    "windows explorer",
    "este equipo",
    "this pc",
    "teams",
    "microsoft teams",
    "zoom",
    "configuracion",
    "settings",
    "excel",
    "microsoft excel",
    "libro1",
    "libro 1",
    "word",
    "microsoft word",
    "documento1",
    "documento 1",
    "bloc de notas",
    "notepad",
    "acrobat reader",
    "adobe acrobat reader",
    "foxit pdf reader",
    "visor xml",
    "youtube",
    "google",
    "diot",
    "declaraciones",
    "factura electronica",
    "idse",
    "buzon tributario",
}

_APP_SUFFIX_RE = re.compile(
    r"\s*[-–—]\s*(?:"
    r"google chrome|chrome|microsoft edge|edge|mozilla firefox|firefox|brave|safari|"
    r"microsoft excel|excel|microsoft word|word|microsoft outlook|outlook|"
    r"adobe acrobat reader(?:\s*\([^)]*\))?|acrobat reader|foxit pdf reader|"
    r"bloc de notas|notepad|whatsapp|microsoft teams|teams"
    r")\s*$",
    re.IGNORECASE,
)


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


# ================================================================ Etapa 2: firmas aprendidas
def _is_generic_url(url: str) -> bool:
    if not url:
        return True
    u = urlparse(url if "://" in url else "https://" + url)
    host = (u.hostname or "").lower()
    if not host or host in ("about", "newtab", "extensions", "localhost", "127.0.0.1"):
        return True
    clean_path = (u.path or "").strip("/").lower()
    query = (u.query or "").strip().lower()
    frag = (u.fragment or "").strip("/").lower()

    # WhatsApp Web raíz (no contiene el chat en la URL)
    if host.endswith("web.whatsapp.com") and not clean_path and not query:
        return True

    # Bandejas raíz de correo / mensajería web sin hilo específico
    if host.endswith(("mail.google.com", "outlook.office.com", "outlook.live.com",
                      "outlook.office365.com", "teams.microsoft.com")):
        generic_frag = frag in ("", "inbox", "sent", "drafts", "spam", "trash", "starred", "all")
        generic_mail_path = bool(re.match(
            r"^(|mail(/u/\d+)?(/\d+)?(/(inbox|sent|drafts|archive|junkemail|deleteditems))?|owa(/.*)?)$",
            clean_path,
        ))
        if generic_mail_path and not query and generic_frag:
            return True

    # Buscadores / páginas raíz genéricas
    if any(host == d or host.endswith("." + d)
           for d in ("google.com", "google.com.mx", "bing.com", "duckduckgo.com", "youtube.com", "youtu.be")):
        if clean_path in ("", "search", "webhp") and not query:
            return True

    # Portales fiscales multi-cliente sin query específica del contribuyente
    if is_portal(url) and not query:
        return True

    return False


def signature_for_event(
    process_name: str,
    title: str,
    file_path: str,
    url: str,
) -> tuple[str, str, str] | None:
    """Extrae una firma estable SHA-256 (signature_hash, signature_type, pattern_preview)
    para reglas aprendidas de Etapa 2, o None si el evento es genérico/ambiguo.
    """
    # 1. Ruta específica de archivo (máxima especificidad)
    fp = norm_path(file_path)
    if fp and not re.fullmatch(r"[a-z]:|/", fp):
        sig_hash = hashlib.sha256(f"file_path:{fp}".encode("utf-8")).hexdigest()
        return (sig_hash, "file_path", (file_path or "").strip()[:180])

    # 2. URL específica (host + path, excluyendo bandejas raíz de correo/WhatsApp y portales genéricos)
    if url and not _is_generic_url(url):
        u = urlparse(url if "://" in url else "https://" + url)
        host = (u.hostname or "").lower()
        clean_path = (u.path or "").rstrip("/").lower()
        query = (u.query or "").strip().lower()
        frag = (u.fragment or "").strip("/").lower()
        norm_u = f"{host}{clean_path}"
        if query:
            norm_u += f"?{query}"
        if frag and frag not in ("inbox",):
            norm_u += f"#{frag}"
        if norm_u:
            sig_hash = hashlib.sha256(f"url:{norm_u}".encode("utf-8")).hexdigest()
            preview = f"{host}{u.path or ''}" + (f"?{u.query}" if u.query else "")
            return (sig_hash, "url", preview[:180])

    # 3. Título de ventana específico (excluyendo títulos genéricos como "WhatsApp", "Outlook", etc.)
    raw_title = (title or "").strip()
    if raw_title:
        # Limpiar contadores de notificaciones p. ej. "(3) WhatsApp" o "WhatsApp (2)"
        cleaned = re.sub(r"^\(\d+\)\s*", "", raw_title)
        cleaned = re.sub(r"\s*\(\d+\)$", "", cleaned).strip()
        core_subject = _APP_SUFFIX_RE.sub("", cleaned).strip()
        # Segunda pasada por si había doble sufijo (p. ej. "WhatsApp - Google Chrome")
        core_subject = _APP_SUFFIX_RE.sub("", core_subject).strip()

        full_norm = norm(cleaned)
        core_norm = norm(core_subject)
        if not core_norm or len(core_norm) < 4:
            return None
        if core_norm in GENERIC_WINDOW_TITLES or full_norm in GENERIC_WINDOW_TITLES:
            return None
        if re.match(r"^(bandeja de entrada|inbox|correo|recibidos|sin titulo|untitled)\b", core_norm):
            return None

        sig_hash = hashlib.sha256(f"window_title:{full_norm}".encode("utf-8")).hexdigest()
        return (sig_hash, "window_title", cleaned[:180])

    return None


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


def classify(
    process_name: str,
    title: str,
    file_path: str,
    url: str,
    catalog: list[CompiledClient],
    learned_rules: dict[str, dict] | None = None,
) -> RuleResult:
    """Cascada de clasificación (niveles 1, 2, 2.5 Etapa 2, y 3). El nivel 4 vive en consolidation.apply_context."""
    tool = tool_for(process_name, url)
    detected_proc = detect_process(tool, title, file_path, url)

    # Prioridad 1: Ruta de carpeta exacta
    cid = level1_path(file_path, title, catalog)
    if cid is not None:
        return RuleResult(cid, 1, detected_proc, tool)

    # Prioridad 2: Encabezado de software contable / portal fiscal
    cid = level2_system(tool, title, url, catalog)
    if cid is not None:
        return RuleResult(cid, 2, detected_proc, tool)

    # Prioridad 2.5 (Etapa 2): Regla aprendida por firma específica del historial
    if learned_rules:
        sig = signature_for_event(process_name, title, file_path, url)
        if sig is not None:
            rule = learned_rules.get(sig[0])
            if rule and int(rule.get("confidence_hits", 1)) >= 1 and rule.get("client_id") is not None:
                learned_proc = rule.get("process")
                if learned_proc == SIN_CLASIFICAR:
                    learned_proc = None
                return RuleResult(rule["client_id"], 5, learned_proc or detected_proc, tool)

    # Prioridad 3: Diccionario de alias y palabras clave
    cid = level3_keywords(title, file_path, url, catalog)
    if cid is not None:
        return RuleResult(cid, 3, detected_proc, tool)

    return RuleResult(None, None, detected_proc, tool)
