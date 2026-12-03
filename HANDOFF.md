# Entrega para el equipo: estado al 2026-12-03

> Estos cambios **no tienen commit ni push**. Revisen con `git status` / `git diff` y hagan commit cuando estén conformes.

## Pruebas

```bash
pip install -r requirements.txt
python3 -m pytest -q      # 40 pasan, 2 fallan (ambas en tests/test_agent_rdp_offline.py)
```

## ✅ Terminado

| Área | Archivos | Estado |
|---|---|---|
| Base de datos Supabase | `supabase/schema.sql`, `.env.example` | DDL de PostgreSQL listo para el SQL Editor: 3 roles (`admin`, `coordinador`, `contador`), `learned_rules`, `day_closures`, `idle_periods.source` y semillas |
| Capa de datos dual | `core/db.py` (`server/db.py` solo la reexporta) | Usa PostgreSQL si existe `SUPABASE_DB_URL`; si no, SQLite (tests y modo local) |
| Motor | `core/classifier.py`, `core/consolidation.py`, `core/service.py` | Clasificación en 4 niveles, más el nivel 5 de reglas aprendidas (Etapa 2), consolidación (englobe), detección de tiempos muertos y Corte de Día |
| Roles y privacidad | `core/service.py` (`authorize_access`, `get_day_for_viewer`, `list_team_day_status`) | El contador ve solo lo suyo. El coordinador ve a otros en solo lectura y el admin puede ver y editar, pero **los dos solo después del cierre o en días pasados** (nunca en tiempo real) |
| API (opcional) | `server/main.py` | Mantiene el contrato `/api/agent/*` del agente original |
| Tests | `tests/test_core.py`, `tests/test_db_supabase.py`, `tests/test_engine_roles_cut.py` | Todas pasan |

## ⚠️ Incompleto: agente de escritorio (`agent/`)

El trabajador que hacía esta parte se quedó sin cuota a medio camino. **El código existe y compila**, pero no se verificó.

### 1. Corregir 2 tests que fallan (`tests/test_agent_rdp_offline.py`)

- **`test_idle_popup_cli_flag_no_fork_bomb`**: la prueba simula el modo compilado (`sys.frozen`) y termina ejecutando de verdad `C:\Program Files\TimeTracker\TimeTracker.exe` (`FileNotFoundError` en Linux). Hay que hacer *mock* de `subprocess.run` en el test, o separar la construcción del comando de su ejecución en `agent/agent.py`.
- **`test_rdp_microcut_recoverable_and_overnight_cutoff_with_day_cut`** (línea 339): después de un corte de más de 4 h, la cola de `idle` queda en 0 cuando se esperaba 1. Probablemente el corte nocturno descarta también el `idle` recuperable que ya estaba en la cola, o el test no considera una sincronización intermedia. Hay que decidir cuál es el comportamiento correcto y ajustar `agent/agent.py` o el test.

### 2. Validar en Windows real (nada de esto se probó; se desarrolló en Linux)

- [ ] `agent/collectors/windows.py`: `GetTickCount64`, detección de bloqueo o desconexión RDP (`WTSQuerySessionInformationW` y `OpenInputDesktop`) y lectura de URL con UI Automation.
- [ ] `agent/single_instance.py`: el mutex `Local\` por sesión con 2 usuarios RDP al mismo tiempo.
- [ ] `agent/paths.py`: los datos deben quedar en `%LOCALAPPDATA%\TimeTracker\<usuario>`.
- [ ] Reglas de reconexión: menos de 2 min se reanuda en silencio, de 2 min a 4 h aparece el popup, más de 4 h o cambio de día se descarta y se pide el Corte de Día.

### 3. Revisar y probar la interfaz nativa (sin pruebas automatizadas)

- [ ] `agent/ui_app.py` (~1500 líneas, tkinter): pestañas *Mi Track y Corte de Día*, *Auditoría* (coordinador/admin) y *Catálogo* (admin).
- [ ] `agent/tray.py`: icono de bandeja con `pystray` y `Pillow`.
- [ ] `agent/sync_client.py`: modos `direct` (Supabase), `http` y `auto`. Hay que probar que, si se va el internet, todo se acumula en `queue.db` y se sube al volver.

### 4. Compilar

- [ ] Ejecutar `build_exe.bat` con `TimeTracker.spec` (PyInstaller) en Windows y comprobar que el `.exe` arranca sin consola y que el popup **no** lanza un segundo agente.

## Pendientes de decisión (no implementados)

1. **Credenciales de Supabase en el `.exe`**: hoy cada sesión se conecta directo a Supabase, así que la cadena de conexión queda dentro del equipo. Lo seguro es un usuario de Postgres con permisos mínimos y/o RLS, o pasar por la API de `server/main.py`.
2. **Login real**: los usuarios se identifican con tokens de demostración (`demo-ana`, `demo-carlos`, `demo-admin`).
3. **Integración con el sistema principal del despacho** (usuarios y clientes): se acordó dejarla para después.
4. **Instalador** (`.msi`/NSIS), arranque automático por sesión y watchdog opcional en la Sesión 0.
5. `web/index.html` sigue existiendo, pero ya no es la interfaz principal: decidan si lo eliminan o lo conservan como respaldo.
