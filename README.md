# MailBrain — demo local (Fase 9)

MailBrain es una aplicación **local y privacy-first** de Genabyte para organizar y analizar correo con un modelo de IA. Todo se ejecuta en tu equipo: la interfaz se sirve en `http://127.0.0.1:8000`, los datos viven en SQLite y no hay servicios cloud obligatorios.

> Estado: **Fases 1 a 9 completadas y validadas**. La Fase 9 añade análisis en bloque con progreso y cancelación, una CLI local para programar sync + análisis con el Programador de tareas de Windows, y mejoras de Ollama (`keep_alive` y precarga del modelo).

---

## 1. Requisitos

| Elemento | Necesario | Comentario |
|---|---|---|
| Windows 10/11 | Sí | Los scripts `.bat` están preparados para Windows |
| Python 3.13 | Sí | `install.bat` usa `py -3.13` si está disponible; si no, `python` |
| Ollama | Opcional | Solo si quieres IA local real; la demo arranca en modo simulado |
| Microsoft 365 | Opcional | Requiere un registro de aplicación **Public Client multi-tenant** |
| OpenAI | Opcional | Solo con API key propia y **consentimiento explícito** |

No se necesita Node.js, Laravel, React ni ningún frontend separado: HTMX, CSS y JS se sirven desde `app/static/`.

---

## 2. Instalación en 5 pasos

1. Copia la carpeta del proyecto a una ruta local, por ejemplo `C:\MailBrain`.
2. Ejecuta **`install.bat`** con doble clic.
   - Crea `.venv`.
   - Copia `.env.example` a `.env` **solo si no existe**.
   - Instala `requirements.txt` y, si puede, el Chromium de Playwright para la revisión visual (su fallo no bloquea la instalación).
3. Revisa `.env` si quieres cambiar algo. Los valores por defecto ya funcionan:
   ```ini
   MAILBRAIN_DATABASE_URL=sqlite:///./mailbrain.db
   MAILBRAIN_ALLOWED_HOSTS=127.0.0.1,localhost,testserver,::1
   MAILBRAIN_RUN_MIGRATIONS=1
   ```
4. Ejecuta **`run.bat`**. La primera vez aplica Alembic, crea las tablas FTS y siembra los datos ficticios.
5. Abre <http://127.0.0.1:8000/dashboard> y visita **Preflight** en el menú lateral.

Para detener el servidor, pulsa `Ctrl+C` en la ventana de `run.bat`.

### Arranque manual (equivalente)

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

---

## 3. Página de Preflight

`Preflight` muestra el estado **local** de la demo: Python, SQLite, número de tablas, revisión de Alembic, clave de cifrado, Ollama, modelo previsto, Microsoft 365, OpenAI y cabeceras de seguridad.

- No prueba conexiones cloud.
- No envía correos.
- No muestra claves: solo el origen (`env`, `file` o `none`).
- Un elemento en rojo significa que falta algo; ámbar es opcional; verde es correcto.

La demo funciona aunque Ollama, Graph y OpenAI aparezcan como opcionales: el proveedor simulado está activo por defecto.

---

## 4. Uso básico

| Página | Qué hacer |
|---|---|
| **Dashboard** | KPIs ficticios y distribución por categorías |
| **Bandeja de entrada** | Filtrar por cuenta (una cuenta IMAP/Graph real queda preseleccionada), buscar, seleccionar y analizar un correo desde su vista, o lanzar un **lote** sobre la selección o los pendientes |
| **Categorías / Actividad** | Taxonomía inicial e historial de eventos (sin contenido de correo) |
| **Configuración → Correo** | Conectar IMAP con contraseña o contraseña de aplicación; sincronización por lotes con pausa y reanudo; **Reparar correos** reimporta los mensajes mal parseados |
| **Configuración → Microsoft 365** | Iniciar sesión con Public Client + PKCE, sincronizar Delta Query y desconectar |
| **Configuración → IA** | Elegir proveedor (`mock`, `ollama`, `openai`), modelo y temperatura; revocar consentimiento cloud |
| **Configuración → Cuota/Privacidad** | Ver el contador compartido (100 análisis/mes por defecto) y las garantías de privacidad |

### 4.1 Ollama (recomendado)

```powershell
ollama pull qwen2.5:7b-instruct
```

Alternativa: `llama3.1:8b`. Después selecciona **Ollama** en *Configuración → IA* y guarda. El timeout por defecto es **180 s** para cubrir el arranque en frío del modelo; se puede cambiar con `MAILBRAIN_OLLAMA_TIMEOUT_S` en `.env` o con el campo *Timeout de IA* del formulario (30–600 s). Si Ollama no está arrancado o agota el tiempo, la llamada devuelve un error normalizado (`UNAVAILABLE` / `TIMEOUT`) con un mensaje explicativo y **no se descuenta cuota**.

Para evitar el timeout del primer análisis, MailBrain envía `keep_alive` en cada petición (`MAILBRAIN_OLLAMA_KEEP_ALIVE`, por defecto `30m`) y ofrece el botón **Precargar modelo** en *Configuración → IA*. La precarga solo carga los pesos en memoria: no analiza correo ni consume cuota.

### 4.2 OpenAI (opcional)

1. Define `MAILBRAIN_OPENAI_API_KEY` en `.env` o pégala en el formulario (se cifra con Fernet en SQLite).
2. Selecciona **OpenAI** y el modelo `gpt-4o-mini`.
3. Otorga el **consentimiento cloud explícito** desde el panel IA. Sin consentimiento no se crea ninguna petición externa.
4. Puedes revocar el consentimiento cuando quieras; el botón *Analizar* deja de enviar correo a OpenAI.

El indicador de proveedor siempre visible y el sello de cada análisis muestran si se usó un servicio externo. En logs y respuestas solo aparecen recuentos de tokens de entrada/salida: nunca prompts ni respuestas completas.

### 4.3 Microsoft 365 (opcional)

Registra una aplicación como **Public Client multi-tenant** (Authorization Code + PKCE, sin client secret), añade el redirect URI `http://localhost:8000/auth/graph/callback` y los scopes `Mail.Read`, `User.Read`, `offline_access`. Copia el Client ID en `MAILBRAIN_GRAPH_CLIENT_ID` (o en el formulario). La autoridad es `https://login.microsoftonline.com/organizations/v2.0`.

### 4.4 Análisis en bloque y tareas programadas

En la bandeja puedes marcar correos y usar **Analizar seleccionados**, o **Analizar pendientes** para procesar hasta 50 correos sin analizar. El lote:

- se ejecuta **de uno en uno**, con barra de progreso, resumen y botón **Detener lote**;
- consume **1 unidad de cuota por análisis completado** y se detiene limpiamente al agotar la cuota;
- se detiene ante errores de proveedor `UNAVAILABLE` / `TIMEOUT` para no multiplicar la espera;
- si el proveedor activo es cloud, exige una **confirmación explícita** antes de enviar correos a OpenAI.

Para ejecutarlo con la aplicación cerrada, el CLI solo usa el proveedor local:

```powershell
.\.venv\Scripts\python -m app.cli sync --json
.\.venv\Scripts\python -m app.cli analyze --scope pending --limit 10 --json
.\.venv\Scripts\python -m app.cli run --limit 10 --json
```

`run` sincroniza las cuentas reales activas y después analiza los pendientes. El comando **nunca** usa OpenAI ni otro proveedor cloud: si está seleccionado, devuelve `CLOUD_NOT_ALLOWED_IN_CLI` y no envía ningún correo. La salida JSON contiene solo recuentos, estados e identificadores de lote.

Para programarlo todos los días a las 09:00:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\schedule_task.ps1 -Time 09:00 -Limit 25
```

El script registra una tarea diaria que ejecuta `python -m app.cli run` con el directorio del proyecto. Se puede eliminar con `-Remove` y consultar el último resultado con `Get-ScheduledTaskInfo`. La tarea funciona con la app cerrada, pero requiere que la sesión tenga acceso al archivo SQLite y a Ollama si se usa IA local real.

### 4.5 Límite de la versión demo

La demo incluye **100 análisis al mes** por defecto. El contador mide **análisis completados correctamente**, no correos recibidos: recibir, sincronizar o descargar correo no consume cuota, y los análisis fallidos o los timeouts tampoco. La interfaz muestra el consumo actual y los análisis disponibles; por ejemplo:

> **3 / 100 análisis utilizados este mes · 97 análisis disponibles**

El periodo es el mes natural: el contador se reinicia el **día 1** de cada mes, tal como se implementa en la aplicación. Para volúmenes mayores o proyectos empresariales, se puede contactar con **Genabyte** para estudiar una solución personalizada.

---

## 5. Seguridad y privacidad

- **CSRF global:** las rutas que cambian estado exigen la cabecera `X-CSRF-Token`, leída desde el meta de la página por `app/static/js/app.js`. Cookie `HttpOnly` + `SameSite=Strict`.
- **Host allowlist:** `MAILBRAIN_ALLOWED_HOSTS` rechaza peticiones con `Host` desconocido (protección contra DNS rebinding).
- **CSP estricta:** `connect-src 'self'`, sin CDN ni `unsafe-inline`. Todos los estilos dinámicos se refactorizaron a CSS/SVG.
- **Logs redactados:** `Bearer`, `sk-`, JWT, tokens OAuth, códigos de callback, campos de formulario sensibles, prompts y bloques de correo. El filtro también cubre los logs de acceso de Uvicorn.
- **Secretos:** la clave API se cifra con Fernet (`mailbrain.key` o `MAILBRAIN_SECRET_KEY`) y nunca se devuelve en HTML, JSON, logs ni excepciones.
- **Sin scopes amplios:** el correo se lee con `BODY.PEEK[]` (RFC822 completo, sin marcar como leído); la demo no modifica el buzón ni descarga adjuntos. El parseo decodifica cabeceras RFC 2047, base64 y quoted-printable, prioriza `text/plain` y descarta adjuntos binarios.
- **CLI sin cloud:** `python -m app.cli run` solo analiza con el proveedor local y rechaza OpenAI (`CLOUD_NOT_ALLOWED_IN_CLI`). El análisis cloud programado no existe; solo se inicia desde la interfaz con confirmación explícita. El CLI imprime recuentos, estados e identificadores de lote, nunca correo, prompts ni secretos.

Nota de decisión: la cookie de `state` de OAuth usa `SameSite=Lax` (no `Strict`) porque el callback de Microsoft es una navegación cross-site; con `Strict` el navegador no enviaría la cookie y PKCE fallaría.

---

## 6. Arranque y migraciones

Al iniciar se ejecuta una sola vez un criterio explícito (`app/db/migrations.py`):

| Estado de la base | Acción |
|---|---|
| SQLite en memoria (tests) | Se mantiene `create_all`; Alembic no interviene |
| Base nueva | `alembic upgrade head` |
| Base legacy con todas las tablas y sin `alembic_version` | `alembic stamp head` (no se recrea nada) |
| Esquema parcial sin versión | **Error explícito**; nunca se oculta con `create_all` |
| Ya con `alembic_version` | `upgrade head` (fail-fast si falla) |

`MAILBRAIN_RUN_MIGRATIONS=0` desactiva el paso de Alembic. No se usa nunca `migrations/` en raíz: la única fuente es `alembic/`.

Los sync runs que quedaron en `RUNNING` al apagarse se marcan `INTERRUPTED` al arrancar y son reanudables. La antigüedad se ajusta con `sync.stale_run_minutes` (por defecto 30).

---

## 7. Pruebas y revisión visual

Con el entorno virtual instalado:

```powershell
.\.venv\Scripts\python -m pytest -q
.\.venv\Scripts\python -m ruff check app tests scripts alembic
.\.venv\Scripts\python -m pip_audit -r requirements.txt
```

Para las capturas (necesita el servidor arrancado y Chromium instalado por `install.bat`):

```powershell
.\.venv\Scripts\python scripts/visual_review.py
```

Las imágenes se guardan en `docs/screenshots/` a 1440 px y 390 px; el script informa del desbordamiento horizontal y de errores de consola.

Resultado de la validación: **177 pruebas pasadas**, `ruff check` sin incidencias y 14 capturas sin desbordamiento ni errores de consola. El arranque y el preflight no abren conexiones de red. Incluye regresiones de parseo MIME, selección de los UIDs más recientes, reparación IMAP, filtro por cuenta, timeout de Ollama, lote/cuota/cancelación, CLI y guardas de cloud. La Fase 9 se comprobó además con Playwright: selección múltiple, panel de progreso, resumen final, actualización de cuota, «Seleccionar todo» en móvil y cero desbordamientos a 1440 px y 390 px.

### 7.1 Auditoría de la Fase 8

- **Dependencias:** `pip_audit -r requirements.txt` no encuentra vulnerabilidades conocidas. Se actualizó `cryptography` de 48.0.1 a 50.0.2 (corrige PYSEC-2026-3552/3553/3554) y `msal` de 1.34.0 a 1.39.0, porque `msal` exige `cryptography <51`.
- **Accesibilidad:** enlace «Saltar al contenido principal», `aria-current="page"` en la navegación activa, `scope="col"` en las tablas, iconos decorativos ocultos a lectores de pantalla, foco visible unificado, soporte de `prefers-reduced-motion` y corrección del `<summary>` del Preflight (ahora dentro de un `<details>`).
- **Calidad:** sin `TODO`/`FIXME` pendientes en `app/`; suite y `ruff` siguen en verde tras los cambios.

---

## 8. Solución de problemas

| Síntoma | Acción |
|---|---|
| `No se encontró el entorno virtual` | Ejecuta `install.bat` |
| El navegador dice «Invalid host header» | Usa `127.0.0.1` o `localhost`, no la IP de la red; o ajusta `MAILBRAIN_ALLOWED_HOSTS` |
| `Esquema parcial sin alembic_version` | No borres la base a ciegas: revisa qué tablas faltan con un gestor SQLite y restaura la copia o empieza con una base nueva |
| Ollama aparece como «Pendiente» | Instálalo y ejecuta `ollama pull qwen2.5:7b-instruct`; el modo simulado sigue disponible |
| «CLOUD_CONSENT_REQUIRED» | Activa el consentimiento cloud en *Configuración → IA* |
| El CLI devuelve `CLOUD_NOT_ALLOWED_IN_CLI` | Es intencionado: las tareas programadas nunca envían correo a la nube. Cambia a Ollama o analiza desde la interfaz con confirmación |
| El primer análisis local agota el timeout | Usa **Precargar modelo** en *Configuración → IA* o sube `MAILBRAIN_OLLAMA_TIMEOUT_S`; `keep_alive` mantiene el modelo cargado |
| Playwright no descarga Chromium | Vuelve a intentar `.\.venv\Scripts\python -m playwright install chromium`; no afecta a la aplicación |

---

## 9. Estructura

```
app/                  aplicación FastAPI (web, servicios, repositorios, IA, correo, seguridad)
app/cli.py            CLI local: sync, analyze y run para tareas programadas
alembic/              única fuente de migraciones (no existe migrations/)
tests/                suite completa (pytest)
scripts/              revisión visual y registro de la tarea de Windows
docs/screenshots/     capturas generadas
.env.example          plantilla de configuración
install.bat           crea venv, instala dependencias y Chromium
run.bat               arranca Uvicorn en 127.0.0.1:8000
```

Los scripts `install.bat` y `run.bat` están en la **raíz** para que el usuario pueda hacer doble clic sin entrar en `scripts/`. El plan maestro interno los situaba en esa carpeta; es la única desviación de ubicación.

---

## 10. Publicar en GitHub sin secretos

El repositorio no debe incluir estado local: `.env`, `mailbrain.db`, `mailbrain.key` y `docs/screenshots/` están en `.gitignore` porque pueden contener correo, claves o tokens. Antes del primer `push`:

```powershell
git add .
git diff --cached --name-only
git grep --cached -n -I -E "sk-[A-Za-z0-9_-]{20,}|ghp_|github_pat_|AKIA|BEGIN .*PRIVATE KEY|MAILBRAIN_(OPENAI_API_KEY|SECRET_KEY)=.+"
```

- Si el último comando no devuelve nada, no hay credenciales evidentes en lo que vas a subir.
- No uses `git add -f` con archivos ignorados.
- Si subes la carpeta desde la web de GitHub, **excluye manualmente** `.venv/`, `.env`, `mailbrain.db`, `mailbrain.key` y `docs/screenshots/`: `.gitignore` solo protege las subidas hechas con Git.
- La demo funciona con correos ficticios y el proveedor `mock`; no necesitas ninguna clave real para arrancarla. Los únicos `sk-...` del proyecto están en `tests/` y son valores falsos para probar el redactor de secretos.
