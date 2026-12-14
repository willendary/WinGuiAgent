# Referência de API HTTP & Protocolo MCP — WinGuiAgent (v1.0.0)

## 1. Daemon HTTP Local (`win-gui-agent serve`)

Escuta por padrão em `http://127.0.0.1:18765` (`--host`, `--port`).
Proteções ativas: anti-CSRF (`Content-Type: application/json` + `Origin`), anti-DNS rebinding (`Host`), autenticação Bearer (`--auth-token` / `WINGUI_AUTH_TOKEN`, obrigatória fora de loopback), limite de payload (`413`), contenção de escrita (`403`) e modos de segurança (`--security-mode`).
Todas as rotas suportam **múltiplas sessões concorrentes** passando `"session": "<nome>"` no body JSON (ou `?session=<nome>` nas rotas `GET`). Apenas `/start` e `/attach` criam novas sessões nomeadas; `GET` em sessão inexistente retorna HTTP `404` (`SESSION_NOT_FOUND`).
Erros retornam status HTTP semântico (`400`/`401`/`403`/`404`/`408`/`409`/`413`/`415`/`429`/`500`) com `{"error": "...", "error_type": "...", "error_code": "...", "http_status": ..., "retryable": bool}`.

### Endpoints `GET`

| Rota | Query Params | Retorno |
| :--- | :--- | :--- |
| `GET /`, `/index.html` ou `/viewer` | `session`, `compact=0\|1`, `stream=0\|1`, `fps=4`, `token` | **Monitor Visual Ao Vivo Interativo** (streaming MJPEG contínuo ou snapshots, layout compacto PiP, toggle SoM, controle remoto clique/texto/tecla, botão **Aprovar Baseline**, badge `VIRTUAL`/`SANDBOX REMOTO` e métricas RAM/GDI/USER). |
| `GET /health` | `session` | Estado da sessão: `ok`, `active_pid`, `mode`, `input_mode`, `no_steal`, `isolated_desktop`, `sandbox`, `desktop`, `remote_url`, `uipi`, `perf`, `video_active`, `recorded_steps`, `out_dir`, `tmp_dir`. |
| `GET /sessions` | — | Lista todas as sessões ativas no `SessionManager` com seus respectivos `health`. |
| `GET /windows` | `session`, `all=0\|1` | Lista de janelas visíveis da sessão ou de todo o desktop. |
| `GET /events` | `session` | Snapshot de `health`, `crash_detected`, `mad_except_detected`, `last_click`, `uipi`, `perf` e array `events`. |
| `GET /perf` | `session` | Resumo de telemetria de recursos (`ram_mb`, `private_mb`, `gdi_handles`, `user_handles`, `cpu_s`, latência e `warnings`). |
| `GET /live.jpg` | `session`, `max_w=1080`, `som=0\|1`, `token` | Frame JPEG composto de todas as janelas da sessão (com último clique e caixas SoM opcionais). |
| `GET /stream.mjpeg` | `session`, `fps=4`, `max_w=1080`, `som=0\|1`, `max_frames`, `token` | Stream MJPEG contínuo (`multipart/x-mixed-replace; boundary=wgaframe`) para acompanhamento ao vivo de Desktop Isolado ou Windows Sandbox. |
| `GET /shots/<arquivo>` | `session` | Serve screenshots PNG/JPG armazenados no `out_dir` da sessão. |
| `GET /video/<arquivo>` | `session` | Serve `session.gif` / `session.mp4` gravados no `out_dir` da sessão. |

### Endpoints `POST`

Seletores comuns de janela: `hwnd`, `window_cls` (`cls`), `window_title` (`title`).
Seletores comuns de controle: `ref`, `name`, `automation_id`, `control_type`, `child_hwnd`, `child_idx`.
Auto-Wait: `timeout_s` (sobrescreve `auto_wait_s` da sessão).

| Rota | Payload Principal | Retorno / Observações |
| :--- | :--- | :--- |
| `POST /start` | `session`, `exe_path`, `args`, `cwd`, `env`, `profile`, `sandbox` (`none`/`tempdir`/`sqlite`/`config_backup`/`firebird_sky`/`windows_sandbox`), `sqlite_db`, `config_files`, `config_reg_keys`, `source_fdb`, `isolated_desktop`, `no_steal`, `remote_url`, `auth_token`, `input_mode`, `auto_wait_s`, `ocr_enrich`, `prefer_gpu`, `record_video`, `video_fps`, `wait_s` | Inicia o executável (local, em Desktop Isolado ou em Windows Sandbox/daemon remoto) com checagem de UIPI, proteção `no_steal` e snapshot. |
| `POST /attach` | `session`, `pid` \| `process_name` \| `window_cls` \| `window_title`, `input_mode`, `auto_wait_s`, `record_video` | Conecta a app aberto (sem fechá-lo no `/stop`), inclui diagnóstico UIPI. |
| `POST /sessions` | `{}` | Lista todas as sessões nomeadas. |
| `POST /diff-sessions` | `session_a`, `session_b`, `max_diff_ratio`, `max_shift_px`, `min_ssim`, `out_path` | Compara visualmente duas sessões ativas em paralelo com SSIM e 3-painéis PNG. |
| `POST /compare-builds` | `old_exe`, `new_exe`, `scenario`, `out_dir`, `vars`, `max_diff_ratio`, `min_ssim`, `max_shift_px`, `junit_path` | Executa o mesmo cenário nas duas versões e gera `compare_report.html` + `compare_report.json`. |
| `POST /windows` | `session`, `all`, `include_minimized` | Lista janelas visíveis. |
| `POST /inspect` | `session`, seletores, `capture`, `annotate`, `grid`, `grid_step`, `ocr_enrich`, `add_unmatched_ocr`, `delta`, `compact_only`, `include_raw_trees`, `prefer_gpu`, `allow_screen_fallback` | Retorna janelas, `elements`, `elements_compact`, `delta`, `uipi`, `perf`, `screenshot`, `annotated_screenshot` e `crashes`. |
| `POST /screenshot` | `session`, seletores, `filename`, `annotate`, `grid`, `crop_dwm`, `prefer_gpu`, `allow_screen_fallback` | Captura PNG (com WGC D3D11 real quando `prefer_gpu=true`). |
| `POST /crop` | `session`, seletores, `rect` \| `x1/y1/x2/y2` \| `ref` \| `name`, `pad`, `zoom`, `run_ocr`, `lang` | Recorta e amplia sub-região com OCR opcional. |
| `POST /lint` | `session`, seletores, `use_ocr`, `check_contrast`, `check_alignment` | Auditoria visual sem baseline (`passed`, `issues`, `lint_png`). |
| `POST /responsive-audit` | `session`, seletores, `viewports` (ex.: `[[1024,768],[1280,720]]`), `use_ocr`, `strict`, `settle_s` | Testa layout em múltiplos viewports e restaura geometria original. |
| `POST /a11y-audit` | `session`, seletores, `check_tab_order`, `max_tabs` | Audita nomes acessíveis, `AutomationId` duplicados, alvos pequenos e *focus traps* via `TAB`. |
| `POST /perf` | `session` | Amostra e retorna resumo completo de RAM, Private MB, GDI/USER handles, CPU, latência e alertas de vazamento. |
| `POST /approve-baseline` | `session`, `baseline` (destino), `source` (opcional, padrão última captura) | Promove screenshot atual para baseline aprovado (criando backup/diretório automaticamente). |
| `POST /click` | `session`, seletores + controle \| `x/y` \| `ocr_text` \| `image`, `double`, `right`, `middle`, `input_mode`, `self_heal`, `timeout_s`, `wait_after`, `capture` | Clique Auto-Wait + self-healing (`visual_changed`, `healed`, `auto_waited_s`). |
| `POST /hover` | `session`, seletores + controle \| `x/y`, `input_mode`, `wait_after` | Move o cursor sobre o alvo. |
| `POST /drag` | `session`, `from_ref`/`to_ref` \| `x1/y1/x2/y2`, `steps`, `duration_s`, `right`, `input_mode` | Arrasto interpolado entre dois pontos. |
| `POST /scroll` | `session`, `delta`, `horizontal`, `ref`/`name`/`x/y`, `input_mode` | Roda do mouse vertical ou horizontal. |
| `POST /type` | `session`, seletores + controle \| `x/y`, `text`, `secret`, `clear`, `mode`, `press_enter`, `timeout_s` | Digitação com Auto-Wait e máscara `***` quando `secret=true`. |
| `POST /key` | `session`, `ref`/`child_hwnd`, `key`, `input_mode` | Tecla ou acorde (`CTRL+SHIFT+S`, `ALT+F4`). |
| `POST /menu` | `session`, `menu_action` (`list` \| `invoke`), `path` | Lista ou aciona menu Win32/UIA. |
| `POST /window` | `session`, `window_action` (`move`/`resize`/`bounds`/`maximize`/`minimize`/`restore`/`focus`/`close`), `x`, `y`, `w`, `h` | Gerencia geometria e estado da janela. |
| `POST /select` | `session`, seletores + controle, `option`, `timeout_s` | Seleciona opção em ComboBox/ListBox com Auto-Wait. |
| `POST /checkbox` | `session`, seletores + controle, `checked`, `timeout_s` | Marca/desmarca CheckBox idempotente com Auto-Wait. |
| `POST /table` | `session`, seletores, `use_ocr_fallback`, `max_rows` | Extrai cabeçalhos e linhas (UIA + fallback OCR). |
| `POST /file-dialog` | `session`, `file_path`, `confirm_button` | Preenche e confirma diálogo `#32770`. |
| `POST /clipboard` | `session`, `clipboard_action` (`get` \| `set`), `text` | Lê/escreve clipboard Unicode. |
| `POST /ocr` | `session`, seletores \| `image`, `query`, `lang` | WinRT OCR persistente (~50ms). |
| `POST /find-image` | `session`, `template`, `threshold`, `max_matches`, `multi_scale`, `scales` | FFT NCC multi-escala com alpha mask RGBA. |
| `POST /diff` | `session`, `baseline`, `max_diff_ratio`, `channel_tolerance`, `max_shift_px`, `min_ssim`, `auto_mask_dynamic`, `ignore_rects`, `out_path` | Diff perceptual SSIM + anti-shift + 3-painéis PNG. |
| `POST /wait` | `session`, seletores, `gone`, `stable`, `change`, `control_name`, `text`, `threshold`, `stable_duration_s`, `timeout_s`, `poll_s` | Espera inteligente por estado ou estabilidade visual. |
| `POST /assert` | `session`, `kind` (`window_exists`, `window_gone`, `control_exists`, `control_text`, `control_enabled`, `text_visible`, `visual_match`, `template_match`, `layout_clean`, `responsive_clean`, `a11y_clean`, `perf_budget`, `no_crash`, `no_hang`) | Avalia 14 tipos de asserções. |
| `POST /crash` | `session` | Detecta crashes (`madExcept`, `WerFault.exe`, diálogos de exceção). |
| `POST /madexcept` | `session` | Retrocompatível: captura abas do `madExcept`. |
| `POST /query` | `session`, `sql` | Executa SQL via sandbox (`sqlite` ou `firebird_sky`). |
| `POST /export-scenario` | `session`, `name`, `out_path`, `append_no_crash` | Exporta passos gravados para JSON executável. |
| `POST /prune` | `max_age_hours`, `dry_run` | Remove pastas temporárias/sandboxes órfãs antigas no `%TEMP%`. |
| `DELETE /sessions/<nome>` | — | Encerra a sessão nomeada, fecha a thread STA e limpa recursos/sandbox. |
| `POST /stop` | `session`, `kill_attached`, `shutdown_daemon` | Limpa processo/sandbox/desktop, finaliza `session.gif`, gera `replay.html` e encerra daemon se solicitado. |

---

## 2. Protocolo MCP (`win-gui-agent-mcp`)

- **Transporte:** JSON-RPC 2.0 delimitado por `\n` sobre `stdin`/`stdout` em **UTF-8**.
- **Versão do protocolo:** `2024-11-05`.
- **Métodos suportados:**
  - `initialize` → `serverInfo: {"name": "win-gui-agent", "version": "1.0.0"}` e `capabilities: {"tools": {}, "resources": {}, "prompts": {}}`.
  - `notifications/initialized`, `ping`.
  - `tools/list` → **37 ferramentas `gui_*`** com validação automática contra `inputSchema` (retornando `error_code: "INVALID_ARGUMENT"`).
  - `resources/list`, `resources/templates/list`, `resources/read` → `wga://sessions`, `wga://policy`, `wga://session/{name}/health|events|perf`.
  - `prompts/list`, `prompts/get` → `audit-screen`, `investigate-failure`, `compare-builds`, `exploratory-qa`.
  - `tools/call` → retorna:
    - Bloco 1 (`type: "text"`): JSON da resposta (em `lean=true`, mantém `elements_compact` e `delta`).
    - Bloco 2 (`type: "image"`, `mimeType: "image/png"` ou `"image/jpeg"` adaptativo se exceder teto de bytes): imagem em base64 redimensionada para `max_image_width=1280` com `mcp_image_scale`.
