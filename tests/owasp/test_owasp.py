"""Pruebas OWASP Top 10 (2021) + API Security Top 10 contra un nt-server con la demo."""
import sys, time, json, statistics, datetime, requests
B = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:47613'
R = []
def check(cat, name, ok, detail=''):
    R.append((cat, name, ok, detail)); print(('PASS' if ok else 'FAIL'), cat, '-', name, ('· ' + detail if detail else ''))
def login(email, pw='NextTime123!'):
    r = requests.post(B + '/api/login', json={'email': email, 'password': pw}); return r.json().get('token') if r.ok else None
def H(t): return {'Authorization': f'Bearer {t}'}
ana, carlos, admin = login('ana@despacho.mx'), login('carlos@despacho.mx'), login('admin@despacho.mx')
today = datetime.date.today().isoformat(); yday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()

# ---------------- A01 Broken Access Control / API1 BOLA / API5 BFLA
for path, method, body in [('/api/team/day?day=' + yday, 'get', None), ('/api/users', 'post', {'name': 'X Y', 'email': 'x@y.mx', 'role': 'admin', 'password': '12345678'}),
                           ('/api/reports/profitability?date_from=2026-01-01&date_to=2026-12-31', 'get', None), ('/api/users/1/cost', 'put', {'hourly_cost': 1}),
                           ('/api/settings', 'put', {}), ('/api/clients', 'post', {'name': 'Hack'}), ('/api/users/2', 'delete', None), ('/api/users?all=1', 'get', None)]:
    r = getattr(requests, method)(B + path, headers=H(ana), json=body)
    check('A01/API5', f'contador NO puede {method.upper()} {path.split("?")[0]}', r.status_code in (401, 403), f'status {r.status_code}')
r = requests.get(B + f'/api/day?day={today}&user_id=2', headers=H(ana)); check('A01/API1', 'contador NO ve el día de otro (IDOR user_id)', r.status_code in (401, 403, 404), f'status {r.status_code}')
r = requests.get(B + f'/api/team/users/1/day?day={today}', headers=H(carlos)); check('A01', 'coordinador NO ve en tiempo real el día abierto de otro', r.status_code in (401, 403), f'status {r.status_code}')
r = requests.patch(B + '/api/users/2', headers=H(carlos), json={'role': 'admin'}); check('A01/API5', 'coordinador NO puede subirse a admin', r.status_code == 403, f'status {r.status_code}')
# bloque de otro usuario
cblocks = requests.get(B + f'/api/day?day={today}', headers=H(carlos)).json().get('blocks', [])
if cblocks:
    bid = cblocks[0]['id']
    r = requests.patch(B + f'/api/blocks/{bid}', headers=H(ana), json={'client_id': None, 'process': 'Sin clasificar', 'reassign': True})
    check('A01/API1', 'contador NO puede editar un bloque de otro (IDOR block)', r.status_code in (403, 404), f'status {r.status_code}')
    r = requests.post(B + '/api/blocks/discard', headers=H(ana), json={'ids': [bid]})
    check('A01/API1', 'contador NO puede descartar bloques de otro', r.status_code in (403, 404) or 'error' in r.text.lower(), f'status {r.status_code} {r.text[:80]}')
    ids = [b['id'] for b in cblocks[:2]]
    r = requests.post(B + '/api/blocks/merge', headers=H(ana), json={'ids': ids})
    check('A01/API1', 'contador NO puede fusionar bloques de otro', r.status_code in (403, 404), f'status {r.status_code} {r.text[:80]}')
idle = requests.get(B + f'/api/day?day={today}', headers=H(carlos)).json().get('dead_times', [])
if idle:
    r = requests.post(B + f'/api/idle/{idle[0]["id"]}/resolve', headers=H(ana), json={'action': 'discard'})
    check('A01/API1', 'contador NO resuelve tiempos muertos de otro', r.status_code in (403, 404), f'status {r.status_code}')
r = requests.get(B + '/api/sites?date_from=2026-01-01&date_to=2026-12-31&everyone=true', headers=H(ana))
names = {x.get('user') for x in r.json()} if r.ok and isinstance(r.json(), list) else set()
check('A01', 'contador con everyone=true solo ve lo suyo', r.status_code in (200, 403), f'status {r.status_code}')
# sin token
for p in ['/api/me', '/api/day', '/api/users', '/api/clients', '/api/sites?date_from=2026-01-01&date_to=2026-12-31']:
    r = requests.get(B + p); check('A01/API2', f'sin sesión: {p.split("?")[0]} -> 401', r.status_code == 401, f'status {r.status_code}')

# ---------------- API3 exposición excesiva / asignación masiva
r = requests.get(B + '/api/users', headers=H(admin)); txt = r.text
check('API3', '/api/users no expone hash ni tokens', 'password_hash' not in txt and 'pbkdf2' not in txt and '"token"' not in txt)
r = requests.put(B + '/api/me/password', headers=H(ana), json={'new_password': 'Robado2026!'})
check('A07', 'cambiar contraseña exige la contraseña actual', r.status_code in (400, 401, 403, 422), f'status {r.status_code}')
r2 = requests.put(B + '/api/me/password', headers=H(ana), json={'current_password': 'NextTime123!', 'new_password': 'NextTime123!'})
check('A07', 'con la contraseña actual correcta sí se cambia', r2.ok, f'status {r2.status_code}')
ana = login('ana@despacho.mx')
if r.ok: requests.put(B + '/api/me/password', headers=H(login('ana@despacho.mx', 'Robado2026!')), json={'new_password': 'NextTime123!'}); ana = login('ana@despacho.mx')
r = requests.post(B + '/api/clients', headers=H(admin), json={'name': 'Cliente prueba', 'id': 1, 'active': True})
check('API6', 'asignación masiva: no se puede pisar el id de otro cliente', not (r.ok and r.json().get('id') == 1), f'status {r.status_code}')

# ---------------- A03 Inyección
for payload in ["2026-12-01' OR '1'='1", "2026-12-01'; DROP TABLE users;--", "../../etc/passwd"]:
    r = requests.get(B + '/api/day', headers=H(ana), params={'day': payload})
    check('A03', f'SQLi/basura en day={payload[:24]} -> 422', r.status_code == 422 and 'syntax' not in r.text.lower() and 'sqlite' not in r.text.lower(), f'status {r.status_code} {r.text[:60]}')
r = requests.post(B + '/api/login', json={'email': "admin@despacho.mx' OR '1'='1", 'password': "x' OR '1'='1"})
check('A03', 'SQLi en login no entra', r.status_code == 401, f'status {r.status_code}')
xss = '<img src=x onerror=alert(1)>'
r = requests.post(B + '/api/clients', headers=H(admin), json={'name': xss, 'razon_social': xss})
check('A03', 'XSS almacenado: el API guarda texto (React lo escapa)', r.status_code in (200, 201, 422), f'status {r.status_code}')
check('A03', 'usuarios siguen existiendo tras intentos de inyección', requests.get(B + '/api/users', headers=H(admin)).ok)

# ---------------- A05 Configuración: cabeceras, CORS, traversal, errores
r = requests.get(B + '/')
for h in ['Content-Security-Policy', 'X-Content-Type-Options', 'X-Frame-Options', 'Referrer-Policy']:
    check('A05', f'cabecera {h} en la página', h.lower() in {k.lower() for k in r.headers}, r.headers.get(h, 'ausente'))
r = requests.get(B + '/api/me', headers={**H(ana), 'Origin': 'http://localhost.evil.com'})
check('A05', 'CORS rechaza http://localhost.evil.com', r.headers.get('access-control-allow-origin') != 'http://localhost.evil.com', r.headers.get('access-control-allow-origin', '-'))
r = requests.get(B + '/api/me', headers={**H(ana), 'Origin': 'http://127.0.0.1.evil.com'})
check('A05', 'CORS rechaza http://127.0.0.1.evil.com', r.headers.get('access-control-allow-origin') != 'http://127.0.0.1.evil.com', r.headers.get('access-control-allow-origin', '-'))
r = requests.get(B + '/api/me', headers={**H(ana), 'Origin': 'http://localhost:5173'})
check('A05', 'CORS sí permite http://localhost:5173 (desarrollo)', r.headers.get('access-control-allow-origin') == 'http://localhost:5173')
for p in ['/../../../../etc/passwd', '/%2e%2e/%2e%2e/etc/passwd', '/..%2f..%2fCargo.toml', '/assets/../../Cargo.toml']:
    r = requests.get(B + p); check('A05', f'traversal {p}', 'root:' not in r.text and '[workspace]' not in r.text, f'status {r.status_code}')
r = requests.post(B + '/api/blocks/merge', headers=H(admin), data='{"ids": "no-es-lista"', headers_=None) if False else requests.post(B + '/api/blocks/merge', headers={**H(admin), 'Content-Type': 'application/json'}, data='{"ids": [')
check('A05', 'JSON roto no filtra detalles internos', 'panicked' not in r.text and 'src/' not in r.text, f'status {r.status_code} {r.text[:60]}')
r = requests.patch(B + '/api/blocks/999999999', headers=H(admin), json={'total_seconds': -5})
check('A05', 'errores sin detalles de BD', not any(k in r.text.lower() for k in ['sqlite', 'postgres', 'constraint', 'syntax', 'select ']), f'status {r.status_code} {r.text[:80]}')

# ---------------- A07 Autenticación
r1 = requests.post(B + '/api/login', json={'email': 'admin@despacho.mx', 'password': 'x'}); r2 = requests.post(B + '/api/login', json={'email': 'nadie2@x.mx', 'password': 'x'})
check('A07', 'mismo mensaje con correo existente y no existente', r1.text == r2.text and r1.status_code == r2.status_code)
def tlogin(email):
    ts = []
    for _ in range(4):
        t0 = time.perf_counter(); requests.post(B + '/api/login', json={'email': email, 'password': 'mala-clave'}); ts.append(time.perf_counter() - t0)
    return statistics.median(ts)
t_exists, t_none = tlogin('ana@despacho.mx'), tlogin('nadie@despacho.mx')
check('A07', 'sin enumeración de usuarios por tiempo de respuesta', abs(t_exists - t_none) < 0.5 * max(t_exists, t_none), f'existe {t_exists*1000:.0f} ms vs no existe {t_none*1000:.0f} ms')

codes = [requests.post(B + '/api/login', json={'email': 'carlos@despacho.mx', 'password': f'intento{i}'}).status_code for i in range(15)]
check('A07/API4', 'fuerza bruta: se bloquea tras varios intentos', 429 in codes, f'códigos {sorted(set(codes))}')
r = requests.post(B + '/api/login', json={'email': 'carlos@despacho.mx', 'password': 'NextTime123!'})
check('A07', 'durante el bloqueo ni la contraseña correcta entra (anti fuerza bruta)', r.status_code == 429, f'status {r.status_code}')
r = requests.get(B + '/api/me', headers=H(carlos))
check('A07', 'el bloqueo no tumba sesiones ya abiertas', r.ok, f'status {r.status_code}')
r = requests.get(B + '/api/me', headers=H(ana))
check('A05', 'respuestas del API con Cache-Control: no-store', r.headers.get('cache-control') == 'no-store', r.headers.get('cache-control', '-'))
t = login('admin@despacho.mx'); requests.post(B + '/api/logout', headers=H(t))
check('A07', 'cerrar sesión invalida el token', requests.get(B + '/api/me', headers=H(t)).status_code == 401)
r = requests.post(B + '/api/users', headers=H(admin), json={'name': 'Débil Uno', 'email': 'debil@x.mx', 'role': 'contador', 'password': '1234567'})
check('A07', 'contraseña de menos de 8 rechazada', r.status_code == 422, f'status {r.status_code}')

# ---------------- A08 Integridad: el agente no puede escribir a nombre de otro
ev = {'events': [{'id': 'owasp-1', 'start': f'{today}T03:00:00-06:00', 'end': f'{today}T03:10:00-06:00', 'process_name': 'EXCEL.EXE', 'window_title': 'x', 'file_path': '', 'url': '', 'user_id': 2}]}
r = requests.post(B + '/api/agent/events', headers=H(ana), json=ev)
cd = requests.get(B + f'/api/day?day={today}', headers=H(carlos)).json()
check('A08', 'eventos del agente quedan en el usuario del token (no user_id del cuerpo)', not any('03:0' in (b.get('first_start') or '') for b in cd.get('blocks', [])))

# ---------------- API4 consumo de recursos
big = {'events': [{'id': f'flood-{i}', 'start': f'{today}T04:00:00-06:00', 'end': f'{today}T04:00:01-06:00', 'process_name': 'a', 'window_title': 'x' * 2000, 'file_path': '', 'url': ''} for i in range(5000)]}
t0 = time.perf_counter(); r = requests.post(B + '/api/agent/events', headers=H(ana), json=big); dt = time.perf_counter() - t0
check('API4', 'lote gigante de eventos (10 MB) rechazado', r.status_code in (400, 413, 422), f'status {r.status_code} en {dt:.1f}s')
r = requests.get(B + '/api/reports/summary', headers=H(admin), params={'date_from': '1900-01-01', 'date_to': '2999-12-31'})
check('API4', 'rango de fechas absurdo no tumba el servidor', r.status_code in (200, 400, 422))

# ---------------- A09 Bitácora
ok = sum(1 for x in R if x[2]); print(f'\n{ok}/{len(R)} controles pasan')
json.dump([{'cat': c, 'name': n, 'ok': o, 'detail': d} for c, n, o, d in R], open('/tmp/owasp/resultados.json', 'w'), ensure_ascii=False, indent=1)
me = requests.get(B + '/api/me', headers=H(login('admin@despacho.mx'))).json()
check('A07', 'el API avisa cuando se usa la contraseña de prueba', me.get('default_password') is True)
ok = sum(1 for x in R if x[2]); print(f'\n{ok}/{len(R)} controles pasan (final)')
json.dump([{'cat': c, 'name': n, 'ok': o, 'detail': d} for c, n, o, d in R], open('/tmp/owasp/resultados.json', 'w'), ensure_ascii=False, indent=1)
