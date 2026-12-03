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

> **Modo local / pruebas sin red:** Si `SUPABASE_DB_URL` no está definido, `core.db.connect()` utiliza automáticamente SQLite local (`TT_DB` o archivo local), manteniendo exactamente el mismo motor y esquema lógico.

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

### Comportamiento ante Sesiones RDP (`WTS`) e Inactividad
- **Aislamiento por usuario**: cada sesión remota guarda su cola cifrada y candado en `%LOCALAPPDATA%\TimeTracker\<usuario>\`.
- **Microcorte RDP (`< 2 min`)**: reanuda silenciosamente al reconectar sin interrumpir al contador.
- **Pausa recuperable (`5 min` a `4 horas`, mismo día)**: pausa el reloj en el último instante activo y ofrece 3 acciones (*Descartar*, *Mantener en actividad anterior* o *Reasignar a llamada/reunión*).
- **Fin de jornada / cambio de día (`> 4 horas` o cruce de medianoche)**: descarta automáticamente la noche sin crear bloques ficticios y al iniciar la nueva jornada abre el recordatorio de **Corte de Día** si existen días previos sin cerrar.

---

## Motor de Clasificación (Cascada + Etapa 2)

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
