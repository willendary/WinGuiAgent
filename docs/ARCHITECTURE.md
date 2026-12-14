# Arquitetura Técnica — WinGuiAgent (v1.0.0)

Este documento descreve a arquitetura interna, decisões de engenharia, algoritmos de visão computacional, diagnósticos de sistema e pontos de extensão do **WinGuiAgent**.

---

## 1. Visão Geral das Camadas

```
┌────────────────────────────────────────────────────────────────────────────┐
│                           Camada de Entrada                                │
│  client.py (CLI)  mcp_server.py (37 MCP)  runner.py  compare_builds.py     │
│  recorder.py (v2) pytest_plugin.py (pytest11 / unittest)                   │
└───────────────────┬──────────────────────────┬─────────────────────────────┘
                    │ HTTP localhost (opcional) │ chamadas diretas in-process
                    ▼                          ▼
┌────────────────────────────────────────────────────────────────────────────┐
│           daemon.py — SessionManager -> GuiSessionController               │
│  • Múltiplas sessões nomeadas isoladas ("default", "v1", "v2", ...)        │
│  • Serializa toda chamada COM/UIA/Win32 em _UiWorkerThread (STA único)     │
│  • Auto-Wait, cache SoM, delta, PerfTracker, SessionVideoRecorder, eventos │
└─────┬─────────────┬─────────────┬──────────────┬─────────────┬─────────────┘
      │             │             │              │             │
      ▼             ▼             ▼              ▼             ▼
win32_backend  grounding.py   vision.py      linter.py     sandboxes/
capture_wgc    semantic.py    assertions.py  audits.py     diagnostics.py
desktop.py     crash.py       video.py       reporting.py  viewer.py
```

---

## 2. Modelo de Threads (STA COM), Multi-Sessão e Desktop Isolado

### Multi-Sessão (`SessionManager`)
`SessionManager` mantém um mapa thread-safe `session_name -> GuiSessionController`, cada um com diretório de saída próprio (`out_dir` para `"default"`, `out_dir/sessions/<nome>` para sessões adicionais), `_UiWorkerThread` dedicado e sandbox independente. Isso permite abrir duas versões de um aplicativo lado a lado e rodar `diff_sessions` em tempo real.

### Single-Thread Apartment (STA) COM (`_UiWorkerThread`)
A API **Windows UI Automation (`uiautomation` / COM)** exige inicialização STA consistente. Todas as requisições HTTP/MCP/Runner de uma sessão são enfileiradas em `queue.Queue` e executadas dentro de `_UiWorkerThread` sob `auto.UIAutomationInitializerInThread()`, eliminando travamentos COM e condições de corrida com o streaming `live_frame`.

### Desktop Windows Isolado (`desktop.py`)
Quando `isolated_desktop=True`:
1. `CreateDesktopW("WinGuiAgent_<id>", ..., GENERIC_ALL)` cria um desktop Win32 sob `WinSta0`.
2. `IsolatedDesktop.attach_current_thread()` vincula `_UiWorkerThread` via `SetThreadDesktop(hdesk)`.
3. `CreateProcessW` lança o `.exe` alvo com `STARTUPINFOW.lpDesktop = "WinSta0\\WinGuiAgent_<id>"`.
4. No `stop`, o processo é encerrado, a thread retorna ao desktop anterior e `CloseDesktop(hdesk)` libera o recurso.

### Rastreamento Seguro de Processos (`win32_backend.py`)
`get_process_tree_pids(root_pid)` via `CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS)` coleta todos os descendentes vivos (essencial para Electron/WebView2/launchers). `terminate_process_tree(pids)` encerra **apenas** os PIDs rastreados (nunca por imagem/nome) e em modo `attach` apenas desconecta (`detached: true`).

---

## 3. Pipeline de Captura GPU/WGC Real e DPI

1. **DPI Awareness (`ensure_dpi_awareness`):** ativa `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` (`-4`) para alinhar `GetWindowRect`, `PrintWindow`, WGC e `UIA.BoundingRectangle` no mesmo espaço de **pixels físicos**.
2. **Recorte de Sombra DWM (`get_visual_rect`):** consulta `DwmGetWindowAttribute(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS=9)` removendo a borda invisível de sombra do Windows 10/11.
3. **Captura Direct3D11 WGC Ocluída (`capture_wgc.py`):**
   - Mantém um worker persistente que compila em memória (`Microsoft.CSharp.CSharpCodeProvider` com `/r:Windows.Graphics.winmd` + `/r:Windows.Foundation.winmd`) a classe `TrueWgcCapture`.
   - Cria um `ID3D11Device` (`D3D11_CREATE_DEVICE_BGRA_SUPPORT`, fallback WARP), converte para `IDirect3DDevice` via `CreateDirect3D11DeviceFromDXGIDevice` e instancia o alvo via `RoGetActivationFactory` + `IGraphicsCaptureItemInterop::CreateForWindow(hwnd)`.
   - Captura um frame com `Direct3D11CaptureFramePool.CreateFreeThreaded`, copia a textura GPU para uma `D3D11_USAGE_STAGING` (`CopyResource` → `Map` → `Bitmap`), salvando PNG **mesmo com a janela coberta por outras janelas**.
   - Se WGC não estiver disponível, faz fallback automático para `dwm_screen` (`CopyFromScreen`) e `mss_gpu`.
4. **Cascata Multi-Estratégia (`capture_window_image`):**
   - `prefer_gpu=True` → `capture_window_gpu` (`wgc_d3d11` → `dwm_screen` → `mss_gpu`) primeiro.
   - Padrão: `PrintWindow(PW_RENDERFULLCONTENT=2)` → `PrintWindow(0)` → `SendMessageTimeoutW(WM_PRINT)` → `capture_window_gpu` → `BitBlt(GetDC(0))`.

---

## 4. Playwright-style Auto-Wait, Grounding e Clique Self-Healing

### Auto-Wait (`_resolve_window_and_element` / `_select_target_window_with_wait`)
Quando `timeout_s` ou `AppProfile.auto_wait_s` (`--auto-wait`) > 0:
- `click`, `type`, `select` e `checkbox` fazem polling a cada ~200ms até que a janela alvo exista, o controle (`ref`, `name`, `automation_id`, `ocr_text` ou `image`) esteja presente e (quando aplicável) `enabled=True`.
- Elimina flakiness causada por telas lentas, diálogos assíncronos e carregamento de rede sem depender de `sleep` fixo.

### Fusão Win32 + UIA + OCR (`grounding.py`)
1. Percorre UIA filtrando tipos interativos (pulando `IsPassword`) e enumera filhos Win32 via `EnumChildWindows` + `WM_GETTEXT` (mascarando `ES_PASSWORD`/`EM_GETPASSWORDCHAR`).
2. Deduplica por `hwnd` e sobreposição ($\text{IoU} > 0.85$), removendo containers $>72\%$ da janela.
3. **Fusão OCR (`enrich_elements_with_ocr`):** atribui rótulos OCR a botões owner-drawn sem texto (`name_source="ocr"`), e opcionalmente cria refs clicáveis para textos livres (`add_unmatched_ocr=True`).

### Clique Auto-Adaptativo (`click_grounded_self_healing`)
Captura frame e `hwnd`s antes/depois; se `visual_diff_ratio <= 0.0004` e `self_heal=True`, alterna automaticamente entre **UIA Pattern**, **Win32 `PostMessageW`** (`WM_MOUSEMOVE` + `LBUTTONDOWN/UP`) e **`SendMessageTimeoutW(BM_CLICK, 500ms)`**.

---

## 5. Diagnósticos de Recursos & UAC/UIPI (`diagnostics.py`)

- **Detecção UIPI/Elevação (`check_uipi_mismatch`):** abre os tokens do processo agente e do processo alvo (`OpenProcessToken` + `GetTokenInformation(TokenElevation=20)`). Se `target_elevated=True` e `agent_elevated=False`, emite alerta explícito explicando que o Windows bloqueia mensagens/UIA via UIPI.
- **Telemetria Contínua (`PerfTracker`):** a cada passo coleta da árvore de PIDs:
  - `ram_mb` (WorkingSetSize via `GetProcessMemoryInfo` / `PROCESS_MEMORY_COUNTERS_EX`)
  - `private_mb` (PrivateUsage)
  - `gdi_handles` (`GetGuiResources(hProc, GR_GDIOBJECTS=0)`)
  - `user_handles` (`GetGuiResources(hProc, GR_USEROBJECTS=1)`)
  - `kernel_handles` (`GetProcessHandleCount`)
  - `cpu_s` (`GetProcessTimes`) e `latency_ms` por ação.
- Detecta automaticamente crescimento suspeito de RAM/GDI/USER (possíveis *leaks* clássicos de Win32/Delphi/WPF) e avalia budgets via asserção `perf_budget`.

---

## 6. Motor Visual (`vision.py`), Linter (`linter.py`) e Auditorias (`audits.py`)

- **OCR WinRT Persistente:** worker PowerShell único em pipe UTF-8 + cache LRU SHA-1 de 32 entradas (~50ms quente, <1ms em cache).
- **Diff Perceptual:** **SSIM** via tabelas de soma de áreas $8 \times 8$ em $O(N)$, tolerância **Anti-Shift** (`max_shift_px`) e **Auto-Máscara Dinâmica** (`detect_dynamic_rects`) para isolar cursores piscantes/relógios.
- **Template Matching Multi-Escala com Alpha Mask:** FFT 2D (`rfft2`/`irfft2`) com variância local mascarada para NCC exata independente do tema + NMS entre escalas `0.75x..1.5x`.
- **Visual Layout Linter (`linter.py`):** 6 regras sem baseline (`overlap`, `out_of_bounds`, `text_truncation`, `low_contrast` WCAG, `tiny_target`, `misalignment`).
- **Auditoria Responsiva (`run_responsive_audit`):** redimensiona a janela por uma lista de viewports (`1024x768`, `1280x720`, `1920x1080`), executa `lint_window` em cada resolução, gera screenshots anotados e restaura as dimensões originais em `finally`.
- **Auditoria de Acessibilidade (`run_a11y_audit`):** verifica controles interativos sem `Name` acessível, `AutomationId` duplicados, alvos `<16px` e realiza caminhada ativa de teclado (`TAB`) checando se o foco fica preso em *focus trap* ou ignora controles interativos.

---

## 7. Comparador A/B (`compare_builds.py`), Vídeo (`video.py`), Relatórios (`reporting.py`) e `pytest` (`pytest_plugin.py`)

- **Comparador A/B (`compare_builds`):** executa o mesmo cenário JSON contra `--old <v1.exe>` e `--new <v2.exe>` em diretórios isolados, pareia os screenshots passo a passo com `diff_images` (SSIM + anti-shift + 3-painéis), calcula deltas de RAM/GDI/USER/tempo, e gera `compare_report.html`, `compare_report.json` e JUnit XML opcional.
- **Vídeo da Sessão (`SessionVideoRecorder`):** captura frames deduplicados em background (pulando frames com diff `< 0.002`) e grava `session.gif` via Pillow (com transcodificação opcional para `.mp4` se `ffmpeg` estiver no `PATH`).
- **JUnit XML (`write_junit_xml`):** compatível com GitHub Actions, Azure DevOps, GitLab CI e Jenkins.
- **`pytest` Plugin (`pytest11`):** expõe a fixture `gui_agent` (`GuiTestClient`) e `GuiTestCase` (para `unittest`), com limpeza automática em `teardown`.

---

## 8. Sandboxes Plugáveis & Extensibilidade (`sandboxes/`)

| Sandbox | Uso | Comportamento |
| :--- | :--- | :--- |
| `none` | Padrão | Nenhum isolamento de arquivo/banco. |
| `tempdir` | Apps com arquivos de dados/config | Copia `seed_files` para pasta temporária e opcionalmente isola `APPDATA`/`LOCALAPPDATA`. |
| `sqlite` | Apps com banco SQLite | Clona `.db`/`.sqlite` (+ `-wal`/`-shm`), expõe `WINGUI_SQLITE_DB` e habilita `query` SQL nativo via `sqlite3`. |
| `config_backup` | Apps com `.ini`/`.json` ou HKCU fixos | Faz backup dos arquivos e chaves de registro HKCU antes do `start` e restaura atomicamente no `stop`. |
| `firebird_sky` | Legado Delphi/Firebird (Sky) | Clona `.fdb`, usa chave HKCU temporária (`-R`), libera `isql`/`gfix` e limpa tudo no `stop`. |

Para adicionar um novo sandbox, crie uma subclasse de `SandboxProvider` em `win_gui_agent/sandboxes/` e registre em `create_sandbox()` em [sandboxes/__init__.py](file:///D:/Dados/Projetos/WinGuiAgent/win_gui_agent/sandboxes/__init__.py).
Para adicionar uma nova asserção, estenda `evaluate_assertion()` em [assertions.py](file:///D:/Dados/Projetos/WinGuiAgent/win_gui_agent/assertions.py).
