"""Prueba funcional de extremo a extremo de Next Time contra un servidor en marcha.

Simula una mañana de trabajo de una contadora nueva, como la mandaría el agente, y recorre
todas las funciones con los tres roles. Uso: python3 e2e_api.py http://127.0.0.1:47614
"""
import json
import sys
import urllib.error
import urllib.request

BASE = sys.argv[1].rstrip("/")
DAY = "2026-12-04"
results = []


def call(method, path, token=None, body=None):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    data = json.dumps(body).encode() if body is not None else None
    try:
        with urllib.request.urlopen(req, data, timeout=20) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw.decode(errors="replace")


def check(area, name, ok, detail=""):
    results.append((area, name, bool(ok), detail))
    print(f"{'PASS' if ok else 'FAIL'} [{area}] {name}" + (f" · {detail}" if detail else ""))


def login(email, pw="NextTime123!"):
    s, b = call("POST", "/api/login", body={"email": email, "password": pw})
    return b.get("token") if s == 200 and isinstance(b, dict) else None


def ev(i, start, end, proc, title, path="", url=""):
    return {"id": f"e2e-{i}", "start": f"{DAY}T{start}:00-06:00", "end": f"{DAY}T{end}:00-06:00",
            "process_name": proc, "window_title": title, "file_path": path, "url": url}


def block_of(day, pred):
    return [b for b in day["blocks"] if pred(b)]


# ---------------------------------------------------------------- 1. acceso y roles
s, _ = call("GET", "/api/health")
check("Servicio", "el servicio responde /api/health", s == 200, f"status {s}")
admin = login("admin@despacho.mx")
coord = login("carlos@despacho.mx")
check("Acceso", "entran administrador y coordinador", admin and coord)
check("Acceso", "contraseña equivocada no entra", login("admin@despacho.mx", "mala") is None)

s, clients = call("GET", "/api/clients", admin)
cid = {c["name"]: c["id"] for c in clients} if s == 200 else {}
check("Clientes", "catálogo de clientes cargado", len(cid) >= 4, f"{len(cid)} clientes")

# ---------------------------------------------------------------- 2. alta de personas (CRUD)
s, nuevo = call("POST", "/api/users", admin, {"name": "Laura Prueba E2E", "email": "laura.e2e@despacho.mx",
                                             "role": "contador", "password": "Laura2026!", "hourly_cost": 180})
check("Equipo", "admin da de alta a una contadora", s == 200, f"status {s}")
laura_id = nuevo.get("id") if isinstance(nuevo, dict) else None
s, _ = call("POST", "/api/users", coord, {"name": "X", "email": "x.e2e@despacho.mx", "role": "admin", "password": "Xxxxxxxx1"})
check("Equipo", "coordinador NO puede dar de alta", s == 403, f"status {s}")
s, _ = call("POST", "/api/users", admin, {"name": "Dup", "email": "laura.e2e@despacho.mx", "role": "contador", "password": "Laura2026!"})
check("Equipo", "correo duplicado rechazado", s in (409, 422), f"status {s}")
laura = login("laura.e2e@despacho.mx", "Laura2026!")
check("Acceso", "la persona nueva entra con su contraseña", laura)
s, me = call("GET", "/api/me", laura)
check("Recorrido", "persona nueva aún no ve el recorrido", s == 200 and me.get("tour_done") == "", f"tour_done={me.get('tour_done')!r}")
check("Acceso", "su rol es contador", me.get("role") == "contador")

# ---------------------------------------------------------------- 3. una mañana de trabajo (agente)
morning = [
    ev(1, "05:00", "05:40", "EXCEL.EXE", "Nómina quincena - Excel", r"Z:\Despacho\Clientes\PLANETA_VERDE\nomina.xlsx"),
    ev(2, "05:40", "05:55", "chrome.exe", "Portal SAT - Google Chrome", url="https://portalcfdi.facturaelectronica.sat.gob.mx/"),
    ev(3, "05:55", "06:10", "OUTLOOK.EXE", "RE: Declaración Ferretera del Norte - Outlook"),
    ev(4, "06:10", "06:30", "notepad.exe", "notas sueltas - Bloc de notas"),
    ev(5, "06:30", "06:45", "ApplicationFrameHost.exe", "Calculadora"),
    ev(6, "06:45", "06:50", "svchost.exe", ""),
]
s, r = call("POST", "/api/agent/events", laura, {"events": morning})
check("Agente", "el API recibe los eventos del agente", s == 200, f"status {s}")
s, _ = call("POST", "/api/agent/events", laura, {"events": morning})
s, day = call("GET", f"/api/day?day={DAY}", laura)
check("Agente", "reenviar los mismos eventos no duplica tiempo", s == 200 and day["totals"]["tracked"] <= 110 * 60,
      f"total {day["totals"]["tracked"] // 60 if s == 200 else '?'} min")
names = {b.get("client_name") for b in day["blocks"]}
check("Clasificador", "Excel en la carpeta del cliente → Planeta Verde (nivel 1)", "Planeta Verde" in names)
check("Clasificador", "correo que menciona al cliente → Ferretera del Norte (nivel 3)", "Ferretera del Norte" in names)
tools = json.dumps(day["blocks"], ensure_ascii=False)
check("Agente", "Calculadora aparece con su nombre real", "Calculadora" in tools and "ApplicationFrameHost" not in tools)
check("Agente", "procesos de Windows (svchost) no ensucian el día", "svchost" not in tools.lower())
check("Mi día", "hay tiempo sin cliente por revisar", day["totals"].get("unclassified", day.get("unclassified", 0)) > 0)
check("Mi día", "no se puede cerrar el día con pendientes", day["can_close"] is False, "; ".join(day.get("blocking_reasons", [])[:2]))

# ---------------------------------------------------------------- 4. corregir bloques
sin = block_of(day, lambda b: b["client_id"] is None)
target = sin[0]
s, _ = call("PATCH", f"/api/blocks/{target['id']}", laura, {"client_id": cid["BS Ecológico"], "process": "Contabilidad e Impuestos"})
check("Corrección", "asignar cliente a un bloque sin cliente", s == 200, f"status {s}")
s, rules = call("GET", "/api/learned-rules", admin)
check("Aprendizaje", "la corrección crea una regla aprendida", s == 200 and len(rules) >= 1, f"{len(rules) if s == 200 else '?'} reglas")
s, day = call("GET", f"/api/day?day={DAY}", laura)
pv = block_of(day, lambda b: b.get("client_name") == "Planeta Verde")[0]
s, _ = call("POST", f"/api/blocks/{pv['id']}/split", laura, {"seconds": 600, "client_id": cid["Renacido Construcciones"], "process": "Nóminas y Seguridad Social"})
check("Corrección", "dividir 10 min de un bloque a otro cliente", s == 200, f"status {s}")
s, day = call("GET", f"/api/day?day={DAY}", laura)
check("Corrección", "el bloque dividido aparece con su cliente", any(b.get("client_name") == "Renacido Construcciones" for b in day["blocks"]))
s, man = call("POST", "/api/blocks/manual", laura, {"day": DAY, "client_id": cid["Planeta Verde"], "process": "Llamadas y Reuniones",
                                                    "seconds": 900, "notes": "Llamada con el cliente", "phone": True})
check("Corrección", "agregar actividad manual (llamada)", s == 200, f"status {s}")
s, _ = call("POST", "/api/blocks/manual", laura, {"day": DAY, "client_id": None, "process": "x", "seconds": -5})
check("Validación", "actividad manual con datos inválidos rechazada", s in (400, 422), f"status {s}")

# ---------------------------------------------------------------- 5. reunión
s, _ = call("POST", "/api/meetings/start", laura, {"client_id": cid["Ferretera del Norte"], "process": "Llamadas y Reuniones", "notes": "Revisión mensual"})
check("Reunión", "iniciar reunión", s == 200, f"status {s}")
s, cur = call("GET", "/api/meetings/current", laura)
check("Reunión", "la reunión en curso se ve", s == 200 and cur, f"{str(cur)[:60]}")
s, _ = call("POST", "/api/meetings/stop", laura, {"notes": "Listo"})
check("Reunión", "terminar reunión", s == 200, f"status {s}")

# ---------------------------------------------------------------- 6. inactividad
s, _ = call("POST", "/api/agent/idle", laura, {"id": "e2e-idle-1", "start": f"{DAY}T06:50:00-06:00", "end": f"{DAY}T07:05:00-06:00"})
check("Inactividad", "el agente reporta 15 min fuera de la computadora", s == 200, f"status {s}")
s, day = call("GET", f"/api/day?day={DAY}", laura)
idle = [d for d in day.get("idle", []) if d.get("status") == "pending"]
if idle:
    s, _ = call("POST", f"/api/idle/{idle[0]['id']}/resolve", laura, {"action": "reassign", "client_id": cid["BS Ecológico"],
                                                                     "process": "Llamadas y Reuniones", "notes": "Llamada"})
    check("Inactividad", "reasignar el tiempo fuera a una llamada", s == 200, f"status {s}")
else:
    check("Inactividad", "el tiempo fuera aparece para decidir", False, json.dumps(day.get("idle"))[:120])

# ---------------------------------------------------------------- 7. páginas y apps
s, sites = call("GET", f"/api/sites?date_from={DAY}&date_to={DAY}", laura)
txt = json.dumps(sites, ensure_ascii=False)
check("Páginas y apps", "lista apps y sitios con minutos", s == 200 and "Excel" in txt and "Portal SAT" in txt, f"status {s}")

# ---------------------------------------------------------------- 8. privacidad y corte de día
s, _ = call("GET", f"/api/team/users/{laura_id}/day?day={DAY}", coord)
s2, team = call("GET", f"/api/team/day?day={DAY}", coord)
laura_row = [t for t in (team if isinstance(team, list) else team.get("users", [])) if t.get("user_id") == laura_id or t.get("id") == laura_id] if s2 == 200 else []
check("Privacidad", "el coordinador no ve el detalle del día abierto", s in (403, 404) or (isinstance(_, dict) and not _.get("blocks")), f"status {s}")
s, day = call("GET", f"/api/day?day={DAY}", laura)
pend = [b["id"] for b in day["blocks"] if b["client_id"] is None]
if pend:
    call("POST", "/api/blocks/discard", laura, {"ids": pend})
s, day = call("GET", f"/api/day?day={DAY}", laura)
check("Corte de Día", "ya sin pendientes se puede cerrar", day["can_close"], "; ".join(day.get("blocking_reasons", [])))
s, _ = call("POST", f"/api/day/{DAY}/close", laura, {"notes": "Prueba E2E"})
check("Corte de Día", "cerrar el día", s == 200, f"status {s}")
s, _ = call("PATCH", f"/api/blocks/{day['blocks'][0]['id']}", laura, {"process": "Facturación"})
check("Corte de Día", "un día cerrado ya no se edita", s in (403, 409, 422), f"status {s}")
s, d = call("GET", f"/api/team/users/{laura_id}/day?day={DAY}", coord)
check("Equipo", "el coordinador ve el día ya cerrado", s == 200 and d.get("closed"), f"status {s}")

# ---------------------------------------------------------------- 9. reportes y rentabilidad
s, rep = call("GET", f"/api/reports/profitability?date_from={DAY}&date_to={DAY}&everyone=true", admin)
check("Rentabilidad", "el admin ve rentabilidad por cliente", s == 200, f"status {s}")
s, _ = call("GET", f"/api/reports/profitability?date_from={DAY}&date_to={DAY}", laura)
check("Rentabilidad", "la contadora NO ve rentabilidad", s == 403, f"status {s}")
s, _ = call("GET", f"/api/reports/summary?date_from={DAY}&date_to={DAY}", admin)
s2, _ = call("GET", f"/api/reports/summary?date_from={DAY}&date_to={DAY}", laura)
check("Reportes", "resumen del periodo: admin sí, contadora no", s == 200 and s2 == 403, f"{s}/{s2}")

# ---------------------------------------------------------------- 10. clientes y ajustes (admin)
s, c = call("POST", "/api/clients", admin, {"name": "Cliente E2E", "rfc": "EEE010101AAA", "keywords": ["E2E"], "hourly_rate": 600})
check("Clientes", "alta de cliente", s == 200, f"status {s}")
s, _ = call("POST", "/api/clients", laura, {"name": "No debe"})
check("Clientes", "la contadora NO da de alta clientes", s == 403, f"status {s}")
s, st = call("GET", "/api/settings", admin)
s2, _ = call("PUT", "/api/settings", admin, st)
check("Ajustes", "el admin lee y guarda los parámetros del motor", s == 200 and s2 == 200, f"{s}/{s2}")
s, _ = call("PUT", "/api/settings", laura, st)
check("Ajustes", "la contadora NO cambia parámetros", s == 403, f"status {s}")

# ---------------------------------------------------------------- 11. cuenta, recorrido y baja
s, _ = call("PUT", "/api/me/tour", laura, {"done": "contador:1"})
s2, me = call("GET", "/api/me", laura)
check("Recorrido", "el recorrido queda marcado como visto", s == 200 and me.get("tour_done") == "contador:1")
s, _ = call("PUT", "/api/me/password", laura, {"current_password": "Laura2026!", "new_password": "Laura2026!b"})
s2, _ = call("GET", "/api/me", laura)
check("Cuenta", "cambiar contraseña con la actual cierra la sesión", s == 200 and s2 == 401, f"{s}/{s2}")
laura = login("laura.e2e@despacho.mx", "Laura2026!b")
check("Cuenta", "entra con la contraseña nueva", laura)
s, _ = call("PATCH", f"/api/users/{laura_id}", admin, {"role": "coordinador"})
s2, me = call("GET", "/api/me", laura)
check("Equipo", "cambiar el rol de una persona", s == 200 and me.get("role") == "coordinador", f"status {s}")
s, _ = call("DELETE", f"/api/users/{laura_id}", admin)
s2, _ = call("GET", "/api/me", laura)
check("Equipo", "dar de baja cierra su sesión", s == 200 and s2 == 401, f"baja {s}, sesión {s2}")
s, me = call("GET", "/api/me", admin)
s, _ = call("DELETE", f"/api/users/{me['id']}", admin)
check("Equipo", "el admin no puede darse de baja a sí mismo", s in (403, 409, 422), f"status {s}")

ok = sum(1 for r in results if r[2])
print(f"\n{ok}/{len(results)} pruebas funcionales pasan")
json.dump([{"area": a, "prueba": n, "ok": o, "detalle": d} for a, n, o, d in results], open("resultados-funcional.json", "w"), ensure_ascii=False, indent=1)
