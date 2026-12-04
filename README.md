# Next Time — Time Tracker para despachos contables (Rust + Tauri)

> **Rama `tauri`**: el motor, la base de datos, la API y el agente están reescritos en **Rust**,
> y el frontend React de la rama `panel` corre dentro de una app de escritorio **Tauri**.
> El código Python (`core/`, `server/`, `agent/`) se conserva como referencia; los resultados del
> clasificador en Rust se comparan contra Python en las pruebas.

## Qué hay

| Carpeta | Qué es |
| :--- | :--- |
| `crates/nt-core` | Motor: SQLite **o** PostgreSQL/Supabase con el mismo SQL, clasificador (niveles 1-5), englobe, tiempos muertos, Corte de Día, 3 roles, login, reuniones, páginas/apps, rentabilidad y la API HTTP (axum). |
| `crates/nt-agent` | Agente: ventana activa, proceso, URL del navegador (UI Automation), ruta de Excel/Word (COM), carpeta del Explorador (Shell.Application), ruta de visores PDF por línea de comandos, colector de macOS, inactividad, RDP desconectado/bloqueado, cola **cifrada AES-256-GCM** con llave protegida por **DPAPI**, sincronización directa o por HTTP. |
| `crates/nt-server` | Servidor opcional del despacho (`nt-server.exe`): API + panel web para todo el equipo. |
| `frontend/` | React (diseño de `panel`) + `frontend/src-tauri` (app de escritorio). |

## La app de escritorio

* Se instala por usuario de Windows (`Next Time_x.y.z_x64-setup.exe`) y arranca con Windows junto al reloj.
* **Login con correo y contraseña**; al entrar, el agente empieza a registrar a ese usuario.
* **Icono junto al reloj**: clic = panel compacto (hoy, por cliente, reunión, actividad manual); menú = panel o ventana completa.
* **El registro no se puede detener**: no hay pausa ni opción de salir; cerrar ventanas solo las esconde; cerrar sesión no apaga el agente; siempre arranca con Windows; un proceso vigilante la vuelve a abrir en segundos si alguien termina el proceso, y una tarea programada de Windows la revisa cada minuto. El tiempo que haya estado apagada aparece como tiempo muerto en el Corte de Día.
* **Aviso de inactividad** al regresar (Especificación 5.1): *Descartar tiempo*, *Mantener en la actividad anterior* o *Reasignar a llamada o reunión* (Cliente + Proceso). No se puede cerrar sin elegir.
* **Windows y macOS**: en macOS lee app, título, documento (AXDocument), URL de Chrome/Safari/Edge/Brave e inactividad (`ioreg`); pide permisos de Accesibilidad y Automatización.
* **Corte de Día** pendiente: abre la ventana completa al día siguiente.
* En servidores RDP cada sesión usa su propia API local (puerto aleatorio) y su propia cola cifrada.
* **Escritorio remoto**: si la sesión solo se desconecta, la app sigue corriendo y detiene el reloj (< 2 min se ignora; más tiempo dentro del mismo día, dure lo que dure, es tiempo muerto y se pregunta qué hiciste; el cambio de día termina la jornada). Si el usuario **cierra sesión o apaga**, el agente guarda un *último latido* cada 2 s: al volver a entrar recupera lo que faltaba guardar y aplica las mismas reglas al tiempo fuera.
* **Cierre automático a las 23:59**: si nadie hizo el Corte de Día, el día se cierra solo con fecha de las 23:59 (se confirma lo que ya tiene cliente). Al día siguiente la app pide llenar los tiempos muertos y bloques sin cliente de ese día; al terminar, *Completar corte* lo deja bloqueado. Si el equipo estaba apagado a esa hora, el cierre se aplica al volver a abrir.
* Muestreo cada 2 s (configurable). Ruta y URL se leen al cambiar de ventana o de título; en navegadores la URL se vuelve a leer cada 10 s.

Configuración en `%APPDATA%\mx.nexttime.app\config.json`:

```json
{ "database_url": null, "server_url": null }
```

* Vacío: base SQLite local en esa carpeta (funciona sin internet).
* `database_url`: `postgresql://…` de Supabase (lo que decidió el equipo).
* `server_url`: `https://servidor-del-despacho` con `nt-server` → **la contraseña de la base no viaja en el .exe**.

Usuarios demo (contraseña `NextTime123!`): `ana@despacho.mx` (contador), `carlos@despacho.mx` (coordinador), `admin@despacho.mx` (admin).

## Compilar

```bash
cargo test -p nt-core -p nt-agent          # 40 pruebas (incluye paridad con Python)
NT_TEST_PG=postgresql://... cargo test -p nt-core --test engine -- --test-threads=1   # mismas pruebas en PostgreSQL
cd frontend && npm ci && npx tauri build   # instalador (Windows)
cargo run -p nt-server -- --db timetracker.db --web frontend/dist --demo   # servidor + panel web con día de ejemplo
```

Cada push a la rama `tauri` compila en Windows con GitHub Actions y publica el instalador en la
release **`tauri-latest`** (`.github/workflows/windows.yml`).

---

# Time Tracker — Agente Compilado Windows RDP + Supabase + Conciliación Diaria

Módulo **Time Tracker** autónomo para despachos contables en entornos **Windows Server / Escritorio Remoto (RDP)** multiusuario:

- **100% Escritorio Compilado (`.exe` vía PyInstaller)**: corre silenciosamente en segundo plano en cada sesión RDP de usuario, con ícono en bandeja del sistema (*System Tray*), popup nativo de inactividad y ventana nativa de **Corte de Día** (`tkinter`/`ttk`, sin depender de un navegador web).
- **Sincronización Directa a Supabase (PostgreSQL) + Resiliencia Offline**: escribe directo a Supabase (`SUPABASE_DB_URL` vía `psycopg` v3 compatible con *Transaction Pooler* / PgBouncer) y conserva una cola local SQLite cifrada con Fernet (`EncryptedQueue`) por usuario cuando no hay internet, sincronizando automáticamente al recuperar conexión.
- **Privacidad Estricta**: cero capturas de pantalla, cero keylogger y **cero monitoreo en tiempo real** (los supervisores solo consultan jornadas una vez finalizado/cerrado el día).

---

## Estructura del Proyecto

```text
core/                  Motor central portable (PostgreSQL/Supabase y SQLite)
  db.py                Capa dual psycopg v3 / sqlite3, reglas aprendidas y cierres de día
  classifier.py        Cascada de clasificación (Niveles 1, 2, 2.5 Etapa 2 y 3)
  consolidation.py     Englobe diario, Nivel 4 (contexto temporal) y detección de tiempos muertos
  service.py           Casos de uso, aprendizaje Etapa 2, Corte de Día y control de 3 roles
agent/                 Aplicación de escritorio Windows RDP por sesión de usuario
  agent.py             Demonio de muestreo, manejo de desconexiones RDP y disparo de Corte de Día
  ui_app.py            Interfaz nativa (Mi Track/Corte de Día, Auditoría al Cierre y Catálogo)
  idle_popup.py        Ventana emergente de retorno tras inactividad (3 opciones)
  tray.py              Ícono de bandeja del sistema (System Tray)
  sync_client.py       Cliente de sincronización directa a Supabase o API HTTP con cola offline
  paths.py             Aislamiento de datos por sesión/usuario (%LOCALAPPDATA%\TimeTracker\<usuario>)
  single_instance.py   Candado de instancia única por sesión RDP
  collectors/          Sensores Win32, UI Automation, COM de Office y estado de sesión WTS/RDP
supabase/
  schema.sql           Esquema PostgreSQL idempotente listo para Supabase SQL Editor
server/                API REST opcional (FastAPI) + re-exportación compatible con versiones previas
tests/                 Suite completa de pruebas automatizadas (pytest)
TimeTracker.spec       Especificación de compilación PyInstaller (--noconsole)
build_exe.bat          Script de empaquetado a ejecutable Windows (.exe)
```

---

## Configuración con Supabase

1. Abre el **SQL Editor** de tu proyecto en Supabase y ejecuta `supabase/schema.sql`.
2. Copia `.env.example` a `.env` y configura la cadena de conexión PostgreSQL:
   ```env
   SUPABASE_DB_URL=postgresql://postgres.[project-ref]:[password]@aws-0-us-east-1.pooler.supabase.com:6543/postgres
   ```
3. Copia `agent/config.example.json` a `agent/config.json` (o despliega en `%LOCALAPPDATA%\TimeTracker\<usuario>\config.json`) indicando el `token` del usuario y `SUPABASE_DB_URL` (o `database_url`).

> **Si Supabase se cae:** la app **no cambia de base en silencio**. Sigue registrando en la cola cifrada (SQLite + AES-256-GCM, llave protegida con DPAPI) en `%LOCALAPPDATA%`, muestra el aviso *"Sin conexión"* y se reconecta sola (un intento cada 3 s como máximo). El aviso de inactividad también funciona sin conexión: la respuesta se guarda en la cola y se sube al volver la red.
>
> **Modo local / pruebas:** sin `database_url` se usa una base SQLite local con el mismo esquema.

---

## Compilación y Ejecución en Windows Server (RDP)

### Desarrollo
```bash
pip install -r requirements.txt

# Iniciar agente en segundo plano + bandeja del sistema
python -m agent.agent --config agent/config.json

# Abrir directamente la ventana nativa de Mi Track / Corte de Día
python -m agent.agent --day-cut
```

### Compilar ejecutable `.exe` (sin consola ni navegador)
En Windows:
```bat
build_exe.bat
```
Genera `dist\TimeTracker\TimeTracker.exe` listo para instalarse en `C:\Program Files\TimeTracker\` y registrarse en el inicio de sesión de cada usuario RDP (`HKLM\Software\Microsoft\Windows\CurrentVersion\Run`).

### Servicio central en el servidor RDP (recomendado)
Instala la app con el **.msi** (para todo el equipo) y, una sola vez, como administrador:
```bat
nt-server.exe install --db "postgresql://postgres.[ref]:[password]@aws-0-us-east-1.pooler.supabase.com:6543/postgres"
```
- Crea el servicio de Windows **NextTime** (arranque automático, se reinicia solo si falla). Un usuario sin permisos de administrador no lo puede detener.
- Es la **única conexión a Supabase** para todas las sesiones (no se agotan las conexiones con muchos usuarios). Las credenciales quedan en `%ProgramData%\NextTime\servicio.json`, que solo leen SYSTEM y Administradores.
- La app de cada sesión lee `%ProgramData%\NextTime\cliente.json` (solo la dirección `http://127.0.0.1:47600`), usa el servicio y **borra la contraseña de la base de su perfil**.
- Cada 10 s revisa las sesiones activas: si en alguna no corre Next Time, lo vuelve a abrir ahí (se deja 1 min al iniciar sesión).
- Si la app no está en `Program Files\Next Time`, indica la ruta con `--app "...\Next Time.exe"`. Para quitarlo: `nt-server.exe uninstall`. Registro: `%ProgramData%\NextTime\servicio.log`.

### Modo ligero en escritorio remoto
En sesiones RDP/RemoteApp la interfaz quita desenfoques, animaciones y transiciones (por RDP se mandan como imagen y la hacen lenta). Es automático; se puede forzar con `localStorage["nt-rdp-lite"] = "on" | "off"`.

### Comportamiento ante Sesiones RDP (`WTS`) e Inactividad
- **Aislamiento por usuario**: cada sesión remota guarda su cola cifrada, latido y catálogo en `%LOCALAPPDATA%` (disco local; no viaja con perfiles móviles). Se copia lo que hubiera en `%APPDATA%` de versiones anteriores.
- **Prioridad baja**: el proceso corre en *BELOW_NORMAL* con EcoQoS para no competir con Aspel ni con otros usuarios del servidor.
- **Observación pasiva**: solo lee título de ventana y ruta del proceso; nunca automatiza ni toca ventanas de Aspel (COI, NOI, SAE, Banco, Prod, Caja, Fact). Las lecturas COM/UIA van en un hilo aparte con límite de 300 ms y se saltan ventanas que no responden.
- **Microcorte RDP (`< 2 min`)**: reanuda sin interrumpir al contador.
- **Sesión bloqueada o desconectada**: se pausa el muestreo; al volver aparece el aviso de inactividad con 3 acciones.
- **Cierre de sesión / apagado**: el "último latido" permite recuperar lo pendiente y preguntar por el tiempo fuera.
- **Corte de Día olvidado**: el día se cierra solo a las 23:59 (sin confirmar bloques) y al día siguiente se pide completar los tiempos muertos.

---

## Motor de Clasificación (Cascada + Etapa 2)

**Proceso por tipo de programa** (cuando el título no lo decide): NOI y SUA → Nóminas; COI, Banco, DIOT y DeclaraSAT → Contabilidad e Impuestos; SAE, FACTURe y Caja → Facturación; Teams, Zoom, Meet y Webex → Llamadas y Reuniones; WhatsApp y correo → Envío. Las siglas de Aspel solo cuentan como nombre exacto del ejecutable (`NOI.exe`, `NOI10.exe`, `AspelNOI.exe`), no dentro de otro nombre.

**Tiempo real**: el agente corta los eventos cada minuto y sube cada 10 s; *Mi Track* (día de hoy) se refresca solo cada 10 s sin pantalla de carga y se detiene mientras editas.

1. **Nivel 1 — Ruta de carpeta**: coincidencia exacta con las carpetas raíz configuradas para el cliente.
2. **Nivel 2 — Encabezado de sistema / portal**: número de empresa, razón social o RFC en Aspel (`COI`, `NOI`, `SAE`) o portales fiscales (`SAT`, `IMSS/IDSE`, `INFONAVIT`).
3. **Nivel 2.5 (Etapa 2) — Reglas aprendidas del historial (`learned_rules`)**: cuando un contador o administrador reasigna un archivo, URL o documento específico a un cliente, el motor memoriza su firma SHA-256 y clasifica automáticamente futuras apariciones (excluyendo estrictamente ventanas genéricas como `"WhatsApp"`, `"Outlook"` o `"Bandeja de entrada"` para evitar falsos positivos).
4. **Nivel 3 — Alias y palabras clave**: siglas, razón social o RFC con fronteras de palabra en título, archivo o URL.
5. **Nivel 4 — Herencia temporal**: rachas breves (`≤ 5 min`) en mensajería o correo heredan el cliente y proceso trabajados inmediatamente antes o después.

---

## Corte de Día y Tiempos Muertos

Antes de cerrar formalmente una jornada (**Corte de Día**):
1. El motor ejecuta `detect_dead_times` para detectar cualquier hueco entre actividades (`10 min` a `240 min` por defecto) que no haya sido justificado.
2. El usuario debe **resolver todos los tiempos muertos pendientes** (*Descartar*, *Mantener en actividad anterior* o *Reasignar a llamada/reunión*) y **clasificar o descartar todos los bloques sin cliente**.
3. Al pulsar **Cerrar Corte de Día**, todos los bloques válidos quedan confirmados, se registra el cierre en `day_closures` y el día queda bloqueado contra ediciones accidentales del colaborador.

---

## Modelo de 3 Roles y Privacidad No en Tiempo Real

| Rol | Token demo | Permisos |
| :--- | :--- | :--- |
| **`contador`** | `demo-ana` | Consulta, concilia, resuelve tiempos muertos y cierra únicamente **su propio** rastreo diario. No puede ver a otros usuarios (`403`) ni editar un día propio ya cerrado. |
| **`coordinador`** | `demo-carlos` | Gestiona su propio rastreo y audita en **modo solo lectura** el rastreo del equipo **únicamente al cierre/final del día** (días pasados o días ya cerrados). Bloqueado en tiempo real (`403`) y sin permisos de edición sobre terceros (`403`). |
| **`admin`** | `demo-admin` | Administra catálogo de clientes, umbrales globales y reportes de rentabilidad; puede auditar **y corregir/editar** bloques de cualquier colaborador **únicamente al cierre/final del día** (también sujeto a la prohibición de monitoreo en tiempo real durante la jornada activa no cerrada). |

---

## Login, Reuniones, Páginas y Apps y Rentabilidad

- **Login con correo y contraseña** (hash PBKDF2, sesiones en la tabla `sessions`). Si el agente no trae `token` fijo, la ventana nativa pide correo y contraseña. El selector libre de usuarios solo aparece con `"autonomous_mode": true` (demo).

  | Usuario | Correo | Contraseña demo | Rol |
  | :--- | :--- | :--- | :--- |
  | Ana López | `ana@despacho.mx` | `NextTime123!` | contador |
  | Carlos Ruiz | `carlos@despacho.mx` | `NextTime123!` | coordinador |
  | Administrador | `admin@despacho.mx` | `NextTime123!` | admin |

- **Temporizador de reuniones/llamadas**: botón *Iniciar reunión* en el encabezado; al detenerlo se crea un bloque manual "Llamadas y Reuniones" con el cliente elegido (se puede elegir al final si se olvidó al inicio).
- **Páginas y Apps**: pestaña con minutos por página web (Portal SAT, IMSS IDSE, INFONAVIT, etc.) o aplicación (Excel, COI, NOI…) agrupados por cliente, con las ventanas más usadas. Coordinador y admin pueden ver al equipo, pero solo días pasados o cerrados.
- **Rentabilidad por cliente** (admin): horas confirmadas × tarifa del cliente (`clients.hourly_rate`) contra horas × costo del contador (`users.hourly_cost`), con margen y %.
- API: `POST /api/login`, `POST /api/logout`, `PUT /api/me/password`, `/api/meetings/{current,start,stop}`, `GET /api/sites`, `GET /api/reports/profitability`, `GET /api/users`, `PUT /api/users/{id}/cost`.

## Pruebas Automatizadas

```bash
python3 -m pytest -v
```
