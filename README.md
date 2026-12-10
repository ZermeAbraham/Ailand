# Ailand — Dynamic Island Ligera para Windows

Dynamic Island nativa en Windows 10/11 escrita en Python + PySide6 con renderizado CPU ultraligero (`LiquidGlassRenderer`, animaciones físicas con resorte, Modo Minimalista, Modo Bolita tipo vinilo giratorio e integración con servicios de escritorio).

## Características principales
- **Píldora adaptativa y Modo Bolita:** muestra multimedia (SMTC), letras sincronizadas, clima, estado Pomodoro o un vinilo giratorio con la carátula del álbum.
- **Modo Completo y Minimalista (`Ctrl+Alt+V` / `Ctrl+Alt+B`):** alterna entre el hub completo (`876×480`) y la vista minimalista (`428×162`) con estante de archivos e historial reciente del portapapeles.
- **Estante inteligente y OCR:** arrastra archivos hacia/desde la píldora y extrae texto de imágenes con Windows OCR (`WinRT`).
- **Consulta rápida Spotlight (`Ctrl+Alt+Espacio`):** conversor local instantáneo (divisas, unidades, porcentajes, zonas horarias, cálculos con `=`) y consultas rápidas a Gemini con streaming SSE.
- **Captura de pantalla (`Alt+Shift+S`):** selección de región, copia al portapapeles, envío al Estante u OCR directo.

## Ejecución en desarrollo
```powershell
pip install -r requirements.txt
python main.py
```

## Pruebas y compilación Windows
```powershell
python tests\verify_app.py
powershell -ExecutionPolicy Bypass -File build_scripts\build_release.ps1
```
El instalador y el ZIP portable se generan localmente en `release/` (ignorado por Git). Los datos de usuario se guardan en `%LOCALAPPDATA%\Ailand`.
