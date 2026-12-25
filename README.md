# Ailand — Isla Dinámica para Windows

**Ailand** es una barra flotante interactiva (*Dynamic Island*) nativa para **Windows 10 y Windows 11**, diseñada para centralizar controles de música, letras sincronizadas, clima, portapapeles, estante de archivos, perfiles de pantalla, consultas con Gemini, códigos OTP (2FA) y barra de juego sin depender de navegadores ni runtimes pesados.

### Capturas de pantalla
- Cápsula compacta con música y aura discreta: `docs/screenshots/compact_music.png`
- Letras sincronizadas y redimensionado dinámico: `docs/screenshots/synced_lyrics.gif`
- Hub completo / barra de juego y perfiles de pantalla: `docs/screenshots/hub_and_game_bar.png`
- Asistente de configuración inicial (onboarding): `docs/screenshots/onboarding.png`

---

## Descarga e instalación

### Opción A — Paquete portable recomendado (`--onedir`)
1. Descarga **`Ailand-Windows.zip`** (y opcionalmente **`Ailand-Windows.zip.sha256`**) desde [GitHub Releases](https://github.com/ZermeAbraham/Ailand/releases).
2. Verifica el hash si lo deseas en PowerShell:
   ```powershell
   Get-FileHash .\Ailand-Windows.zip -Algorithm SHA256
   ```
3. Extrae el ZIP en una carpeta de tu elección (por ejemplo `C:\Apps\Ailand`) y ejecuta **`Ailand.exe`**.

> El paquete `--onedir` incluye `LICENSE` y `THIRD_PARTY_NOTICES.md` junto a `Ailand.exe`, y mantiene las librerías de Qt/PySide6 separadas en el directorio de la aplicación para cumplir con la licencia LGPL-3.0 y acelerar el arranque.

### Opción B — Instalador para usuario (Inno Setup 6)
Si compilas el paquete localmente con PyInstaller (`build_scripts\build_release.ps1`) y tienes **Inno Setup 6**, puedes compilar `build_scripts\Ailand.iss` para generar el instalador por usuario (`Ailand-4.7.2-Setup.exe`, sin requerir privilegios de administrador).

### Opción C — Ejecutar desde el código fuente
Requiere **Windows 10/11** y **Python 3.12**:

```powershell
git clone https://github.com/ZermeAbraham/Ailand.git
cd Ailand
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

---

## Requisitos y qué pasa si falta alguno

| Requisito | Necesario para | Qué ocurre si falta o está desactivado |
| --- | --- | --- |
| **Windows 10 / 11 (x64)** | Toda la aplicación (Win32, WinRT SMTC, Notificaciones, DPAPI) | No es compatible con Linux ni macOS. |
| **Clave API de Gemini** (opcional) | Chat IA en pestaña **Gemini** y consultas en **Consulta rápida** | Se muestra una guía en la UI para configurarla; el **conversor inteligente local** (divisas, unidades, zonas horarias) sigue funcionando sin clave. |
| **Permiso de notificaciones de Windows + interruptor opt-in** | Centro de notificaciones y respaldo OTP (ej. Enlace Móvil / navegador) | Desactivado por defecto. Si no lo activas en **Ajustes → Integraciones** o falta el permiso de Windows, Ailand no captura notificaciones ni OTP de Windows y el resto de módulos funciona normal. |
| **Cuenta IMAP con Contraseña de aplicación (opcional)** | Lectura de códigos OTP por correo en segundos sin cliente abierto | Desactivado por defecto (0 conexiones sin cuenta). Gmail exige **Verificación en 2 pasos** y [Contraseña de aplicación](https://myaccount.google.com/apppasswords); cuentas de trabajo/escuela pueden bloquearla. Outlook/Hotmail requiere OAuth (no disponible aún). |
| **Perfiles de pantalla configurados** | Cambio rápido entre combinaciones de monitores (1, 2, 3 o más) | No hay perfiles específicos de un equipo pregrabados; verás un estado vacío con botón directo para capturar tu configuración actual desde **Ajustes → Pantallas**. |
| **Monitor compatible con HDR** | Botón rápido de HDR y atajo `Ctrl+Alt+Shift+H` | Si Windows/pantalla no reportan HDR compatible, los controles HDR permanecen ocultos automáticamente. |
| **Mando XInput / GameSir** | Control con mando sobre la Barra de Juego | Totalmente opcional; la Barra de Juego y el Hub funcionan con ratón y teclado. |
| **Conexión a internet** | Clima (Open-Meteo), letras (LRCLIB), tipos de cambio, Gemini y actualizaciones | Reloj, portapapeles, estante, conversor con tasas en caché, perfiles de pantalla, modo juego y reproductor local siguen operando offline. |

---

## Funciones principales

- **Apariencia base Nectar Wine (sin música)**: Tono obsidian oscuro con resplandor y acentos vino/carmesí inspirados en *Nectar* cuando no hay música; al reproducir una pista, el aura se adapta automáticamente a su carátula y vuelve suavemente al tono base al detenerla.
- **Isla contextual en reposo y avisos discretos**: Detecta la actividad activa (Estudio, Código, Diseño, Notas o En llamada) para mostrar micro-chips discretos o el contador de pendientes en reposo, y sugiere acciones con cooldown anti-spam (iniciar Pomodoro tras estudiar/programar, descanso tras sesiones largas o pausar música en llamadas).
- **Acciones rápidas tras capturas y descargas**: Al tomar una captura (o detectar una nueva en el portapapeles) ofrece abrir el **editor rápido integrado** (lápiz, flecha, rectángulo, difuminar, recorte, deshacer, copiar, guardar, Estante y Paint) con prioridad visual anti-solapamiento sobre la notificación del sistema; tras una descarga sugiere Editar (imágenes), Extraer seguro (ZIP en segundo plano, sin congelar la UI), Abrir o Carpeta; y al completarse una descarga o actualización de **Steam** muestra el aviso contextual **«Listo para jugar»**.
- **Integración local con Discord (RPC bajo demanda)**: Aviso discreto de 10 s al iniciar juegos configurados para unirte al canal de voz, pregunta de **Colgar / Quedarme** al cerrar el juego, y **Voice HUD** invocable con `Ctrl+Alt+D` (mute, ensordecer, colgar) incluso durante Modo Juego con consumo casi nulo en reposo.
- **Modo Gamer automático mejorado**: Detecta juegos en bibliotecas conocidas (Steam, Epic, Riot, Xbox, GOG) con nombres legibles y permite elegir entre **Gamer + Ocultar** (por defecto) o **Gamer OLED** desde **Ajustes → General**.
- **Letras sincronizadas con ancho dinámico**: Cuando hay reproducción activa y letra sincronizada, la cápsula ajusta dinámicamente su anchura según la longitud del verso manteniendo el aura continua durante la transición.
- **Modos de vista**: Cápsula compacta, **Hub completo**, **Hub minimalista** (`Ctrl+Alt+V`) y **Modo Orbe flotante** (`Ctrl+Alt+S`).
- **Perfiles de pantalla genéricos y HDR condicional**: Captura, renombra, sobrescribe, ordena y elimina perfiles de monitores desde **Ajustes → Pantallas** o el asistente inicial, con emparejamiento compatible incluso con varios monitores idénticos.
- **Consulta rápida y Gemini + Conversor local (`Ctrl+Alt+Espacio`)**: Conversión instantánea de divisas (con moneda predeterminada detectada según tu sistema y soporte para `MXN`, `USD`, `EUR`, etc.), unidades y zonas horarias, además de integración opcional con tu clave de Gemini.
- **Portapapeles, capturas y Estante de archivos**: Historial rápido de texto/imágenes con arrastre nativo (*drag & drop*) de imágenes capturadas y botón **Editar** directo, capturas hacia `%USERPROFILE%\Pictures\Ailand_Capturas` y zona de arrastrar y soltar archivos temporales.
- **Barra de juego, biblioteca y rendimiento**: Detección automática de juegos en pantalla completa, acceso rápido a Playnite/Steam, ajuste de brillo OLED, overlay de rendimiento (`Ctrl+Alt+O`) y cierre de launchers **desactivado por defecto** (totalmente opt-in).
- **Lectura de códigos OTP (2FA) por correo (IMAP IDLE) y notificaciones**: Conexión persistente IMAP IDLE nativa sin dependencias externas ni cliente de correo abierto (`Gmail`, `iCloud Mail`, `Yahoo Mail` o servidor IMAP personalizado; sin necesidad de navegador al frente para detectar). Al detectar un código, aparece en la isla con su origen y botón **Pegar**, también operable haciendo clic sobre la isla o con el atajo global configurable (`Ctrl + Alt + Shift + V`), sin robar el foco ni guardar nada en `Win+V`.
- **Mascota y ojos eficientes**: En reposo solo redibuja cuando cambia el cursor o hay una animación activa, e incluye interruptor **"Animación de mascota y ojos"** en **Ajustes → Apariencia** (`0 FPS` al desactivarlo).
- **Asistente inicial omitible**: En el primer arranque permite configurar arranque con Windows, ciudad/moneda, clave de Gemini, perfiles de pantalla, privacidad/notificaciones y correo OTP opcional en 5 pasos (todos omitibles).

---

## Atajos de teclado globales

| Atajo | Acción |
| --- | --- |
| `Ctrl + Alt + Espacio` | Abrir/cerrar **Consulta rápida** (conversor local y Gemini) |
| `Alt + Shift + S` | Captura de pantalla rápida |
| `Ctrl + Alt + V` | Alternar entre Hub completo y modo Minimalista |
| `Ctrl + Alt + S` | Alternar **Modo Orbe** flotante |
| `Ctrl + Alt + O` | Mostrar/ocultar overlay de rendimiento |
| `Ctrl + Alt + D` | Abrir/cerrar **Discord Voice HUD** (mute, ensordecer, colgar o unirte incluso en Modo Juego) |
| `Ctrl + Alt + Shift + 1..5` | Activar perfil de pantalla #1 a #5 (si está configurado) |
| `Ctrl + Alt + Shift + H` | Alternar HDR (cuando hay un monitor HDR compatible) |
| `Ctrl + Alt + Shift + V` *(configurable)* | Pegar el código OTP activo en la ventana actual (excluido de `Win+V`) |

---

## Privacidad y seguridad

- **Datos locales**: La base SQLite (`ailand.db`), cachés, logs y archivos del estante se almacenan localmente en `%LOCALAPPDATA%\Ailand`.
- **Cifrado con Windows DPAPI**: Tanto la clave API de Gemini (`gemini_api_key_dpapi`) como las credenciales IMAP opcionales y las credenciales locales opcionales de Discord RPC (`Client Secret` y tokens OAuth) se cifran localmente por usuario mediante la API **DPAPI** de Windows (`CryptProtectData` / `CryptUnprotectData`). Las claves heredadas en texto plano se migran automáticamente a DPAPI al leerse.
- **Notificaciones y OTP desactivados por defecto**: La escucha de notificaciones de Windows y la lectura OTP están desactivadas de fábrica (`opt-in` en **Ajustes → Integraciones** o en el asistente inicial). Los códigos OTP extraídos se conservan únicamente en memoria temporal (TTL 30 s) y no se persisten en la base de datos ni en el historial de `Win+V`. El panel de diagnóstico en **Ajustes → Integraciones** muestra solo el permiso, app de origen, lista permitida y motivo técnico sin guardar contenido ni códigos.
- **Qué lee el cliente IMAP IDLE de correo**: Cuando configuras una cuenta, Ailand abre **una única conexión IMAP SSL en modo solo lectura (`INBOX`)** con `IDLE` renovado cada 22 minutos (y reconexión tras suspensión). Si no hay cuenta configurada, **no abre ninguna conexión**. Solo consulta `UID` nuevos (sin depender de `UNSEEN`), descarta mensajes de más de 10 minutos por `INTERNALDATE`/`Date`, y lee únicamente cabeceras mínimas y texto truncado (`BODY.PEEK`, máximo 32 KB) **sin marcar los correos como leídos ni descargar adjuntos**. Nunca pega códigos sin clic o atajo del usuario, y en Modo Juego no interrumpe ni pega nada.
- **Cierre de launchers opt-in**: El cierre automático de launchers al detectar juegos está **desactivado por defecto**. Si decides habilitarlo en Ajustes, afecta únicamente a esta lista explícita: `steam.exe`, `steamwebhelper.exe`, `playnite.desktopapp.exe`, `epicgameslauncher.exe` y `epicwebhelper.exe`.
- **Actualizador con verificación SHA-256 fail-closed**: El comprobador de actualizaciones hacia GitHub Releases exige obligatoriamente un archivo `.sha256` o `SHA256SUMS.txt` / `SHA256SUMS` coincidente y valida el digest con `hmac.compare_digest` antes de aceptar la descarga; si falta el hash o no coincide, la descarga se rechaza y el archivo temporal se elimina.

---

## Desarrollo, pruebas y compilación

### Lint (`ruff` con reglas `E9` y `F`)
```powershell
.\.venv\Scripts\python.exe -m pip install ruff
.\.venv\Scripts\python.exe -m ruff check .
```

### Suite de verificación automatizada (modo headless / offscreen)
```powershell
$env:AILAND_NO_AUTO_UPDATE = "1"
$env:QT_QPA_PLATFORM = "offscreen"
.\.venv\Scripts\python.exe tests\verify_app.py
```

### Empaquetado Windows (`--onedir` + smoke test + SHA-256)
```powershell
.\build_scripts\build_release.ps1
```
El flujo CI en [`.github/workflows/ci.yml`](.github/workflows/ci.yml) ejecuta `ruff check .` y `tests/verify_app.py` automáticamente en `windows-latest`, y [`.github/workflows/release.yml`](.github/workflows/release.yml) genera el paquete `--onedir` junto a `LICENSE` y `THIRD_PARTY_NOTICES.md`.

---

## Licencias

- El código fuente de **Ailand** se distribuye bajo la **Licencia MIT** ([`LICENSE`](LICENSE)).
- Todas las dependencias de terceros y sus licencias (`PySide6-Essentials` / `shiboken6` bajo `LGPL-3.0-only`, `tzdata` bajo `Apache-2.0`, `winrt-*` bajo `MIT`, entre otras) están documentadas en [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Todas son compatibles con la licencia MIT de Ailand manteniendo la distribución dinámica `--onedir`.

---

## Limitaciones conocidas

- **Solo Windows**: Muchas funciones dependen directamente de APIs Win32 y WinRT de Windows 10/11.
- **Sin firma Authenticode**: Los ejecutables publicados en Releases no están firmados digitalmente con certificado comercial, por lo que Windows SmartScreen puede mostrar una advertencia la primera vez que se ejecutan.
- **Funciones dependientes de hardware**: El cambio de topología multi-monitor, HDR real, lectura de mando físico XInput y reactividad de audio en tiempo real (WASAPI) requieren probarse en el equipo físico correspondiente (la suite automatizada cubre la lógica y UI en modo `offscreen`).
