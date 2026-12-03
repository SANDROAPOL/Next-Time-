# Time Tracker: Agente Local y Consolidación Inteligente de Actividades

Implementación de la **Etapa 1** de la especificación funcional del módulo Time Tracker:
agente de escritorio (Windows/macOS), motor de clasificación de 4 niveles, consolidación
("englobe"), control de inactividad, registro manual y bandeja de conciliación diaria.

```
agent/     Agente local: lectura de foco cada 2 s, inactividad, cola SQLite cifrada, sincronización
server/    API FastAPI: clasificador, englobe, conciliación, catálogo, reporte
web/       Bandeja de conciliación ("Resumen de Actividades del Día"), catálogo y reporte
demo/      Simulador de una jornada real (Caso A, Caso B, niveles 1-4, inactividad)
tests/     19 pruebas (clasificador, casos A/B, nivel 4, bandeja, inactividad, agente end-to-end)
```

## Demo en 1 minuto

```bash
pip install -r requirements.txt
./run_demo.sh            # Windows: run_demo.bat
```

Abre http://localhost:8000. El usuario **Ana López** tiene el día de hoy por revisar.
**Administrador** ve el catálogo de clientes y el reporte confirmado.

Guion sugerido para la presentación:
1. **Caso A**: BS Ecológico · Nóminas = 1 h 11 min, aunque Planeta Verde la interrumpió 20 min para facturar.
2. **Caso B**: BS Ecológico aparece dos veces: Nóminas e Impuestos.
3. Expande ▸ en un bloque: archivos, rutas y nivel de detección (ruta, Aspel/SAT, alias, herencia).
4. Bloques en ámbar **Sin clasificar**: reasigna el Excel "Conciliación bancaria" a Renacido y se une solo a su bloque.
5. Barra amarilla de inactividad: *Mantener* (lectura de papeles) y *Descartar* (comida).
6. Clic en el tiempo de un bloque: súbelo de 1:11 a 1:31 con "llamada de 20 min" y queda como **Ajustado** con 📞.
7. **+ Agregar Actividad Manual**, **Dividir**, **Fusionar**, **Descartar** el YouTube y **Confirmar Todo el Día**.
8. Como Administrador: **Reporte confirmado** (tiempo y costo por cliente y proceso) y **Catálogo**
   (cambiar rutas o alias reclasifica lo pendiente al instante).

## Agente local (instalación real)

```bash
# Windows
pip install -r agent/requirements-windows.txt
# macOS
pip install -r agent/requirements-macos.txt

cp agent/config.example.json agent/config.json   # server_url + token del usuario
python -m agent.agent --config agent/config.json
```

En Windows, instala las dependencias con `pip install -r agent/requirements-windows.txt`.
Para iniciar el agente sin consola, ejecuta `run_agent.bat`; aparecerá un icono en la bandeja.
Desde el icono puedes abrir el **panel de escritorio** integrado (WebView2), pausar/reanudar el seguimiento o
salir. El panel se abre como una ventana compacta en la esquina inferior derecha e inicia el servidor
local automáticamente si aún no está activo; usa la base de datos existente, sin borrar datos. Si hay un
periodo de inactividad pendiente, **Abrir panel** muestra primero sus acciones para descartarlo, conservarlo
o reasignarlo; si no hay pendientes, abre el panel habitual.
Windows debe tener instalado Microsoft Edge WebView2 Runtime.
Cerrar el panel no detiene el agente; para detenerlo usa **Salir** en la bandeja. Para iniciar
automáticamente al iniciar sesión, ejecuta
`agent\install_startup.ps1`; para quitarlo ejecuta `agent\uninstall_startup.ps1`. El agente necesita
una sesión de usuario iniciada; no se instala como servicio de Windows porque debe leer la ventana activa.

| Metadato | Windows | macOS |
|---|---|---|
| Proceso | `GetForegroundWindow` + `psutil` | System Events (AppleScript) |
| Título | `GetWindowTextW` | `name of front window` |
| Ruta del archivo | COM de Excel/Word, `Shell.Application` (Explorador), handles abiertos, línea de comandos | atributo `AXDocument` |
| URL | puente con la extensión de Chrome existente → UI Automation | AppleScript (Chrome, Edge, Safari, Brave) |
| Inactividad | `GetLastInputInfo` | `HIDIdleTime` (ioreg) |

- **Sin capturas ni keylogger**: sólo se leen metadatos de ventana. Los procesos listados en
  `private_processes` se registran sin título, ruta ni URL.
- **Offline**: los eventos van a `~/.timetracker/queue.db`, cifrados con Fernet (AES-128-CBC + HMAC).
  La llave se protege con DPAPI en Windows. Sólo se borran cuando el servidor confirma la recepción.
  La sincronización es idempotente.
- **Inactividad**: a los N minutos (3-10, configurable por el administrador) el reloj se detiene en
  el último momento con actividad. Al volver aparece una ventana discreta con las 3 opciones.
  Si se ignora, queda pendiente y puede volver a abrirse desde el icono de bandeja.
- **Reaprovechar la extensión de Chrome**: deja de ser el tracker y sólo reporta la pestaña activa a
  `http://127.0.0.1:47600/tab`. El fragmento está en `agent/browser_bridge.py` (`EXTENSION_SNIPPET`).
- Para distribuirlo: `pyinstaller --noconsole -n TimeTrackerAgent agent/agent.py`, registrado como tarea
  de inicio de sesión (Windows) o LaunchAgent (macOS). macOS pedirá permisos de Accesibilidad y Automatización.

## Reglas implementadas

**Cliente**, en orden estricto:
1. **Ruta de carpeta**: prefijo de la ruta raíz del cliente. Gana la ruta más específica; no distingue mayúsculas ni el tipo de diagonal.
2. **Encabezado de sistema/portal**: en Aspel COI/NOI/SAE o portales SAT/IMSS/IDSE/SUA/INFONAVIT se busca
   `Empresa 04 - RAZÓN SOCIAL` o el RFC del título. Primero razón social, luego RFC, luego número.
3. **Alias**: palabras completas en título, nombre de archivo o URL ("BS" no coincide con "Obsoletos").
   Incluye nombre, razón social sin régimen y RFC. Si hay empate entre dos clientes se deja sin clasificar.
4. **Herencia temporal**: una racha de WhatsApp, Outlook, Gmail o Teams de 5 min o menos, junto a trabajo de un cliente
   (antes o después, ≤ 5 min), hereda el cliente más cercano. Se reevalúa si los eventos llegan en otro lote.

**Proceso**: NOI → Nóminas, COI → Impuestos, SAE → Facturación. Después se usan palabras clave en título, ruta
y URL (nómina, finiquito, cuotas, CFDI, carta porte, DIOT, declaración, papel de trabajo…) y luego el dominio
del portal. Un archivo sin pistas, o la mensajería, hereda el proceso del flujo que se estaba trabajando con
ese cliente (sección 4.1: el WhatsApp con el que se envían los recibos cuenta como Nóminas).

**Englobe**: llave `[Usuario]+[Fecha]+[Cliente]+[Proceso]`. Los bloques que el usuario ya editó no se
reconstruyen. Si están pendientes, siguen recibiendo eventos nuevos de su llave. Lo no clasificado se
sub-agrupa por herramienta para que sea fácil reasignarlo o descartarlo. No se puede confirmar un bloque
sin cliente, para no contaminar la rentabilidad.

## Siguiente paso: Etapa 2

Cada reasignación se guarda en `audit_log` junto con muestras de archivo, título y URL del bloque. Es la base para
aprender reglas como "este archivo o chat pertenece a este cliente" y crear alias o rutas automáticamente.

## Integración con el sistema principal

Las tablas `users` y `clients` (en `server/db.py`) simulan el sistema existente. Para integrarlo hay que
sustituir `load_clients()` y la autenticación de `current_user()` en `server/main.py`. Las demás piezas
sólo necesitan id, nombre, rutas, alias, RFC y número de empresa Aspel por cliente.

## Pruebas

```bash
python -m pytest -q
```
