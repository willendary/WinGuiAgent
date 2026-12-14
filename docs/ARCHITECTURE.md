# Arquitetura e Evolução — WinGuiAgent

## Origem e Desacoplamento

O projeto evoluiu a partir do `SkyGuiAgent` (antes acoplado a executáveis Delphi/VCL da Sky e banco Firebird). Para atender testes visuais genéricos em **qualquer aplicativo Windows**, a arquitetura foi dividida em camadas ortogonais:

```
CLI (client.py) / MCP Server (mcp_server.py) / Scenario Runner (runner.py)
                                │
                                ▼
             Session Controller & HTTP Daemon (daemon.py)
          ┌───────────┬───────────────┬──────────────┬───────────┐
          ▼           ▼               ▼              ▼           ▼
   win32_backend  grounding.py    vision.py     assertions.py  sandboxes/
  (DPI, ProcTree,  (Win32+UIA    (SoM, Grid,   (Window, Text, (None, TempDir,
   Multi-Capture,   Ref Merge,    Visual Diff,  Visual Diff,   FirebirdSky)
   Input Modes)     Dispatch)     FFT, WinRT    Template,
                                  OCR)          No-Crash)
                                │
                                ▼
                   viewer.py (Live UI + Replay HTML)
```

## Melhorias Chave Implementadas

1. **Desacoplamento Total + Sandboxes Plugáveis (`sandboxes/`):**
   - `start` não exige mais `--fdb` nem injeta `SERVER=...` em apps genéricos.
   - Adicionado `attach` (PID, nome de processo, classe ou título) com desconexão segura no `stop`.
   - Adicionado `TempDirSandbox` (arquivos seed + isolamento opcional de `APPDATA`/`LOCALAPPDATA`) além do `FirebirdSkySandbox` preservado.
2. **Set-of-Mark (SoM) Grounding + Grade Visual (`grounding.py`, `vision.py`):**
   - Mescla e deduplica elementos Win32 + UIA, atribui `ref` 1..N e desenha caixas coloridas anti-sobreposição em `*_som.png`, reduzindo drasticamente erros de clique de modelos multimodais.
3. **Motor de Regressão Visual, FFT Template Matching e WinRT OCR (`vision.py`):**
   - `compare_images`: diff vetorizado em `numpy` com tolerância de canal, `ignore_rects`, bounding boxes de regiões alteradas e imagem 3-painéis.
   - `find_template_in_image`: NCC exata em $O(N \log N)$ via FFT 2D + tabela de soma de áreas.
   - `run_windows_ocr`: OCR nativo do Windows 10/11 com coordenadas por palavra/frase, sem instalar Tesseract.
4. **Confiabilidade Win32/DPI/Captura/Input (`win32_backend.py`):**
   - `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)` alinha Win32 e UIA em telas HiDPI.
   - Recorte via `DwmGetWindowAttribute(DWMWA_EXTENDED_FRAME_BOUNDS)` remove bordas invisíveis do DWM.
   - Cascata de captura (`PrintWindow(2)` -> `PrintWindow(0)` -> `WM_PRINT` -> `BitBlt` opt-in).
   - Leitura cross-process via `WM_GETTEXT` com guarda `ES_PASSWORD`/`EM_GETPASSWORDCHAR`.
   - Rastreamento completo da árvore de processos (`CreateToolhelp32Snapshot`).
   - Novos primitivos: `hover`, `drag`, `scroll`, `window` (resize/move/maximize/minimize/restore/close), acordes de teclado (`CTRL+SHIFT+S`, `ALT+F4`), e modos `auto`/`background`/`uia`/`foreground`.
5. **Detector Genérico de Crashes (`crash.py`):**
   - Detecta saída de processo, `WerFault.exe`, diálogos de exceção/erro e `madExcept`.
6. **Asserções, Cenários Declarativos e MCP Nativo (`assertions.py`, `runner.py`, `mcp_server.py`):**
   - Suíte executável por JSON (`win-gui-agent run`) gerando `report.json` + `replay.html`.
   - Servidor MCP stdio nativo devolvendo screenshots anotados diretamente como conteúdo `image/png`.
7. **Viewer & Replay HTML Seguros (`viewer.py`):**
   - Corrigidas vulnerabilidades XSS (`textContent` em vez de `innerHTML`).
   - Live Monitor com toggle de caixas SoM e leitura de coordenadas `(x, y)` no cursor; Replay com alternância Original/SoM/Diff, filtros e atalhos de teclado.
