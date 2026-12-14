# Arquitetura Técnica — WinGuiAgent (v0.3.0)

Este documento descreve a arquitetura interna, decisões de engenharia, algoritmos de visão computacional e pontos de extensão do **WinGuiAgent**.

---

## 1. Visão Geral das Camadas

```
┌────────────────────────────────────────────────────────────────────────────┐
│                           Camada de Entrada                                │
│  client.py (CLI)     mcp_server.py (MCP stdio)     runner.py / recorder.py │
└───────────────────┬──────────────────────────┬─────────────────────────────┘
                    │ HTTP localhost (opcional) │ chamadas diretas in-process
                    ▼                          ▼
┌────────────────────────────────────────────────────────────────────────────┐
│                  daemon.py — GuiSessionController                          │
│  • Gerencia ciclo de vida (launched vs attached) + árvore de PIDs          │
│  • Serializa toda chamada COM/UIA/Win32 em _UiWorkerThread (STA único)     │
│  • Mantém cache de elementos SoM, estado anterior (delta) e gravação       │
└─────┬─────────────┬─────────────┬──────────────┬─────────────┬─────────────┘
      │             │             │              │             │
      ▼             ▼             ▼              ▼             ▼
win32_backend  grounding.py   vision.py      linter.py     sandboxes/
capture_wgc    semantic.py    assertions.py  crash.py      desktop.py
                                                           viewer.py
```

---

## 2. Modelo de Threads (STA COM) e Isolamento de Desktop

### Single-Thread Apartment (STA) COM (`_UiWorkerThread`)
A API **Windows UI Automation (`uiautomation` / COM)** exige inicialização STA consistente na thread que manipula objetos COM. Por isso:
- Todas as requisições (HTTP concorrentes do `ThreadingHTTPServer`, chamadas MCP ou `runner.py`) são enfileiradas em uma fila (`queue.Queue`) e executadas dentro de `_UiWorkerThread` sob `auto.UIAutomationInitializerInThread()`.
- Isso elimina travamentos de marshaling COM e condições de corrida entre `live_frame` (polling do Monitor Ao Vivo) e comandos de ação (`click`, `inspect`, `type`).

### Desktop Windows Isolado (`desktop.py`)
Quando `isolated_desktop=True` é passado em `start`:
1. `CreateDesktopW("WinGuiAgent_<id>", ..., GENERIC_ALL)` cria um novo desktop Win32 sob a window station `WinSta0`.
2. `IsolatedDesktop.attach_current_thread()` vincula `_UiWorkerThread` a esse desktop via `SetThreadDesktop(hdesk)`.
3. `CreateProcessW` inicia o executável alvo com `STARTUPINFOW.lpDesktop = "WinSta0\\WinGuiAgent_<id>"` e bloco de ambiente UTF-16 (`CREATE_UNICODE_ENVIRONMENT`).
4. No `stop` / `_cleanup_sync`, o processo alvo é encerrado, a thread volta ao desktop original (`SetThreadDesktop(prev)`) e `CloseDesktop(hdesk)` libera o recurso.

### Rastreamento da Árvore de Processos (`win32_backend.py`)
Aplicativos modernos (Electron, CEF, WebView2, UWP, launchers) criam subprocessos filhos que detêm as janelas reais.
- `get_process_tree_pids(root_pid)` utiliza `CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS)` + `Process32FirstW`/`Process32NextW` (em `ctypes` puro) para montar o grafo `ppid -> children` e coletar todos os descendentes vivos.
- `terminate_process_tree(pids)` mata **exclusivamente** os PIDs rastreados (nunca por nome de executável), evitando afetar outras instâncias abertas pelo usuário. Em modo `attach`, o encerramento apenas desconecta (`detached: true`) sem encerrar o processo.

---

## 3. Pipeline de Captura e DPI

1. **DPI Awareness (`ensure_dpi_awareness`):**
   Na inicialização do módulo, chama `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` (`-4`), com fallback para `shcore.SetProcessDpiAwareness(2)` e `SetProcessDPIAware()`. Isso garante que `GetWindowRect`, `PrintWindow` e `UIA.BoundingRectangle` operem todos no mesmo espaço de **pixels físicos**, mesmo em monitores com escala 125%/150%/200%.
2. **Recorte de Sombra DWM (`get_visual_rect`):**
   Windows 10/11 adicionam ~7–8px de margem invisível de drop-shadow ao `GetWindowRect`. Consultamos `dwmapi.DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS=9)` para alinhar capturas e coordenadas relativas exatamente à borda visível.
3. **Cascata Multi-Estratégia (`capture_window_image` + `capture_wgc.py`):**
   - `prefer_gpu=True` → tenta primeiro `mss` (região GPU/DXGI) e worker WinRT/DWM (`capture_wgc.py`).
   - Estratégia 1: `PrintWindow(hwnd, dc, PW_RENDERFULLCONTENT=2)` — funciona offscreen para Win32, Delphi, WPF, WinUI e Electron.
   - Estratégia 2: `PrintWindow(hwnd, dc, 0)` — ativada se Estratégia 1 falhar ou produzir imagem sólida/preta (`_is_solid_image`).
   - Estratégia 3: `SendMessageTimeoutW(hwnd, WM_PRINT, ...)` — fallback para controles GDI legados.
   - Estratégia 4 (`allow_screen_fallback=True`): `capture_window_gpu` (`mss` / WGC) seguido de `BitBlt` do desktop DC (`GetDC(0)`).

---

## 4. Grounding Unificado, Fusão OCR e Clique Self-Healing

### Fusão Win32 + UIA + OCR (`grounding.py`)
1. Percorre a árvore UIA filtrando tipos interativos (`ButtonControl`, `EditControl`, `ComboBoxControl`, `CheckBoxControl`, `TabItemControl`, `MenuItemControl`, `DataItemControl`, etc.) e extraindo `AutomationId`, `Name` e `ValuePattern` (pulando campos `IsPassword`).
2. Enumera filhos Win32 (`EnumChildWindows`), lendo texto cross-process via `SendMessageTimeoutW(WM_GETTEXT)` — protegendo senhas via `ES_PASSWORD` (`0x0020`) e `EM_GETPASSWORDCHAR` (retorna `"***"`).
3. Deduplica controles por `hwnd` e por sobreposição espacial ($\text{IoU} > 0.85$), removendo containers gigantes ($>72\%$ da área da janela).
4. **Fusão OCR (`enrich_elements_with_ocr`):** controles owner-drawn sem `name`/`text` recebem automaticamente o texto OCR cujas palavras têm centro dentro de seu `rel_rect` (`name_source="ocr"`). Com `add_unmatched_ocr=True`, linhas OCR fora de qualquer controle também viram alvos clicáveis `ref`.
5. Ordena visualmente por bandas verticais de 12px (topo→base, esquerda→direita) e atribui `ref = 1..N`.

### Clique Auto-Adaptativo (`click_grounded_self_healing`)
1. Captura frame leve e conjunto de `hwnd`s abertos **antes** do clique.
2. Executa estratégia primária conforme `input_mode` (`auto`: UIA Pattern para controles pure-UIA/tabs/checkboxes/menus; Win32 `WM_MOUSEMOVE` + `WM_LBUTTONDOWN`/`UP` para Win32 clássico).
3. Compara frame pós-clique (`compute_frame_diff_ratio > 0.0004`) e alteração de janelas abertas.
4. Se nada mudou (`visual_changed == False`) e `self_heal=True`:
   - Alterna automaticamente entre **UIA Pattern** (`Invoke`/`Toggle`/`SelectionItem`) e **Win32 `PostMessageW`**.
   - Em botões Win32, tenta ainda `SendMessageTimeoutW(hwnd, BM_CLICK, 500ms)` (assíncrono/seguro contra deadlock modal).
5. Devolve telemetria completa (`visual_changed`, `visual_diff_ratio`, `windows_changed`, `healed`, `attempts`).

---

## 5. Algoritmos do Motor Visual (`vision.py`)

### Worker Persistente de OCR WinRT
Subir um processo `powershell.exe` por frame custava ~700–900ms. O `_PersistentWinRtOcrWorker` mantém **um único processo PowerShell em pipe UTF-8** com os assemblies `Windows.Media.Ocr` e objetos `OcrEngine` cacheados em memória (~50ms por frame), além de um **cache LRU de 32 entradas** indexado por `SHA-1` da miniatura da imagem (<1ms em frames repetidos).

### Diff Perceptual: SSIM + Anti-Shift + Máscara Dinâmica
- **SSIM (`compute_ssim`):** calcula a luminância Rec.601 e aplica médias locais $8 \times 8$ em $O(N)$ usando tabelas de soma de áreas (*summed-area tables*):
  $$\text{SSIM}(x, y) = \frac{(2\mu_x\mu_y + C_1)(2\sigma_{xy} + C_2)}{(\mu_x^2 + \mu_y^2 + C_1)(\sigma_x^2 + \sigma_y^2 + C_2)}$$
- **Anti-Shift (`max_shift_px`):** avalia $\min_{(\Delta x, \Delta y) \in [-s, s]^2} \|A(x,y) - B(x+\Delta x, y+\Delta y)\|_\infty$, eliminando falsos positivos de deslocamento de 1–2px (antialiasing/subpixel/fontes).
- **Auto-Máscara Dinâmica (`detect_dynamic_rects`):** captura 2+ frames espaçados no tempo e agrupa pixels auto-mutantes (cursores piscantes, relógios, spinners) em bounding boxes injetados em `ignore_rects`.

### Template Matching Multi-Escala com Alpha Mask via FFT 2D
Para localizar um template $T$ (com máscara binária opcional $M$ derivada do canal alpha $\ge 128$) em uma tela $S$:
- Convoluções/correlações são computadas em $O(N \log N)$ via `np.fft.rfft2` / `irfft2`.
- Quando há transparência RGBA, a variância local mascarada $\sum M \cdot S^2 - (\sum M \cdot S)^2 / N_M$ também é calculada por FFT, garantindo **Correlação Cruzada Normalizada (NCC) exata** independente do fundo (tema claro ou escuro).
- Em modo `multi_scale`, testa escalas `0.75x..1.5x` e aplica Supressão Não-Máxima (NMS) entre escalas.

---

## 6. Visual Layout Linter (`linter.py`)

Audita qualquer janela sem necessidade de baseline usando 6 regras:
1. **`overlap` (error):** irmãos com $\text{IoU} \ge 0.08$ excluindo relação container/filho ($\text{containment} > 0.85$).
2. **`out_of_bounds` (error):** controles excedendo a área visual da janela em $> 3\text{px}$.
3. **`text_truncation` (warning):** reticências (`"..."`) ou comprimento do texto OCR visível $< 55\%$ do texto Win32/UIA esperado.
4. **`low_contrast` (warning):** razão de contraste WCAG estimada entre percentis 5% e 95% de luminância $< 2.5:1$ em controles habilitados com texto.
5. **`tiny_target` (warning):** controles clicáveis menores que $12 \times 12\text{px}$.
6. **`misalignment` (info):** desalinhamentos sutis de 2–6px entre controles vizinhos na mesma linha ou coluna.

---

## 7. Como Estender o Projeto (Plugins)

### Criar um Novo `SandboxProvider`
1. Crie uma subclasse de `SandboxProvider` em `win_gui_agent/sandboxes/` implementando `prepare()` e `cleanup()` (e opcionalmente `launch_args()`, `launch_env()`, `launch_cwd()`, `run_query(sql)`).
2. Registre o novo nome em `create_sandbox()` em `win_gui_agent/sandboxes/__init__.py`.
3. Exemplo de casos de uso: sandbox de cópia SQLite, schema PostgreSQL descartável, ou snapshot/restauração de arquivo `.ini`/`.json` do usuário.

### Criar uma Nova Asserção ou Detector de Crash
- **Asserção:** adicione um novo bloco `if kind == "<nome>":` em `evaluate_assertion()` ([assertions.py](file:///D:/Dados/Projetos/WinGuiAgent/win_gui_agent/assertions.py)) retornando `{"passed": bool, "kind": str, "message": str, "details": dict}`.
- **Detector de crash:** estenda `detect_crashes_in_windows()` em [crash.py](file:///D:/Dados/Projetos/WinGuiAgent/win_gui_agent/crash.py) (ex.: janelas BugSplat, Sentry/Crashpad ou diálogos específicos do seu framework).
