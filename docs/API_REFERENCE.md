# Referência de API HTTP & Protocolo MCP — WinGuiAgent (v0.3.0)

## 1. Daemon HTTP Local (`win-gui-agent serve`)

Por padrão escuta em `http://127.0.0.1:18765` (configurável via `--port`).
Todas as rotas `POST` aceitam e retornam JSON (`application/json; charset=utf-8`). Erros retornam HTTP `500` com `{"error": "...", "error_type": "..."}`.

### Endpoints `GET`

| Rota | Query Params | Retorno |
| :--- | :--- | :--- |
| `GET /` ou `/index.html` | — | Interface web do **Monitor Visual Ao Vivo** (XSS-safe, toggle SoM, coordenadas no hover). |
| `GET /health` | — | Estado da sessão: `ok`, `active_pid`, `mode`, `input_mode`, `sandbox`, `desktop`, `recorded_steps`, `out_dir`, `tmp_dir`. |
| `GET /windows` | `all=0\|1` | Lista de janelas visíveis da sessão ou de todo o desktop. |
| `GET /events` | — | Snapshot de `health`, `crash_detected`, `mad_except_detected`, `last_click` e array `events`. |
| `GET /live.jpg` | `max_w=1080`, `som=0\|1` | Frame JPEG composto de todas as janelas visíveis da sessão (com marcador do último clique e caixas SoM opcionais). |
| `GET /shots/<arquivo>` | — | Serve screenshots PNG/JPG armazenados em `out_dir`. |

### Endpoints `POST`

Seletores comuns de janela aceitos na maioria das rotas: `hwnd`, `window_cls` (ou `cls`), `window_title` (ou `title`).
Seletores comuns de controle: `ref`, `name`, `automation_id`, `control_type`, `child_hwnd`, `child_idx`.

| Rota | Payload Principal | Retorno / Observações |
| :--- | :--- | :--- |
| `POST /start` | `exe_path`, `args`, `cwd`, `env`, `profile`, `sandbox`, `source_fdb`, `isolated_desktop`, `input_mode`, `ocr_enrich`, `prefer_gpu`, `wait_s`, `capture`, `annotate`, `grid` | Inicia o executável (opcionalmente em sandbox ou desktop isolado) e retorna snapshot inicial. |
| `POST /attach` | `pid` \| `process_name` \| `window_cls` \| `window_title`, `input_mode`, `capture`, `annotate`, `grid` | Conecta a um app já aberto sem fechá-lo no `/stop`. |
| `POST /windows` | `all`, `include_minimized` | Lista janelas visíveis. |
| `POST /inspect` | `window_cls`, `window_title`, `capture`, `annotate`, `grid`, `grid_step`, `ocr_enrich`, `add_unmatched_ocr`, `delta`, `compact_only`, `include_raw_trees`, `prefer_gpu`, `allow_screen_fallback` | Retorna janelas, `elements`, `elements_compact`, `delta`, `screenshot`, `annotated_screenshot` e `crashes`. |
| `POST /screenshot` | seletores de janela, `filename`, `annotate`, `grid`, `crop_dwm`, `prefer_gpu`, `allow_screen_fallback` | Captura PNG da janela alvo. |
| `POST /crop` | seletores de janela, `rect` (`[x1,y1,x2,y2]`) \| `x1/y1/x2/y2` \| `ref` \| `name`, `pad`, `zoom`, `run_ocr`, `lang` | Recorta e amplia a região, com OCR opcional. |
| `POST /lint` | seletores de janela, `use_ocr`, `check_contrast`, `check_alignment` | Retorna `passed`, `error_count`, `warning_count`, `info_count`, `issues` e `lint_png`. |
| `POST /click` | seletores de janela + controle \| `x/y` \| `ocr_text` \| `image`, `double`, `right`, `middle`, `input_mode`, `self_heal`, `wait_after`, `capture` | Retorna `detail` contendo `visual_changed`, `visual_diff_ratio`, `healed`, `attempts` e estado pós-clique. |
| `POST /hover` | seletores de janela + controle \| `x/y`, `input_mode`, `wait_after` | Envia `WM_MOUSEMOVE` ou movimento `SendInput`. |
| `POST /drag` | seletores de janela, `from_ref`/`to_ref` \| `x1/y1/x2/y2`, `steps`, `duration_s`, `right`, `input_mode` | Executa arrasto interpolado entre dois pontos. |
| `POST /scroll` | seletores de janela, `delta`, `horizontal`, `ref`/`name`/`x/y`, `input_mode` | Envia `WM_MOUSEWHEEL` / `WM_MOUSEHWHEEL`. |
| `POST /type` | seletores de janela + controle \| `x/y`, `text`, `secret`, `clear`, `mode` (`auto`/`char`/`settext`/`uia`/`sendinput`), `press_enter` | Digita texto mascarando `text_preview: "***"` quando `secret=true`. |
| `POST /key` | seletores de janela, `ref`/`child_hwnd`, `key` (ex.: `CTRL+SHIFT+S`, `ALT+F4`), `input_mode` | Envia tecla ou acorde de modificadores. |
| `POST /menu` | seletores de janela, `menu_action` (`list` \| `invoke`), `path` (ex.: `"Arquivo > Salvar"`) | Lista ou invoca item de `HMENU`, popup `#32768` ou UIA `MenuBar`. |
| `POST /window` | seletores de janela, `window_action` (`move`/`resize`/`bounds`/`maximize`/`minimize`/`restore`/`focus`/`close`), `x`, `y`, `w`, `h` | Gerencia geometria e estado da janela. |
| `POST /select` | seletores de janela + controle, `option` | Seleciona opção em ComboBox/ListBox. |
| `POST /checkbox` | seletores de janela + controle, `checked` (`true`/`false`) | Define estado do CheckBox de forma idempotente. |
| `POST /table` | seletores de janela + controle opcional, `use_ocr_fallback`, `max_rows` | Retorna `source` (`uia`/`ocr`), `headers`, `rows`, `row_count`. |
| `POST /file-dialog` | `file_path`, `confirm_button` | Preenche e confirma diálogo `#32770` Abrir/Salvar. |
| `POST /clipboard` | `clipboard_action` (`get` \| `set`), `text` | Lê ou escreve texto Unicode no clipboard do Windows. |
| `POST /ocr` | seletores de janela \| `image`, `query`, `lang` | Executa WinRT OCR persistente e retorna `text`, `lines`, `words` e `matches`. |
| `POST /find-image` | seletores de janela, `template`, `threshold`, `max_matches`, `multi_scale`, `scales` | Executa FFT NCC retornando `found`, `best_score`, `alpha_masked`, `matches` (com `scale` e `center_rel`). |
| `POST /diff` | seletores de janela \| `current`, `baseline`, `max_diff_ratio`, `channel_tolerance`, `max_shift_px`, `min_ssim`, `auto_mask_dynamic`, `ignore_rects`, `out_path` | Retorna `passed`, `diff_ratio`, `ssim`, `changed_regions`, `auto_masked_rects` e `diff_png`. |
| `POST /wait` | seletores de janela, `gone`, `stable`, `change`, `control_name`, `text`, `threshold`, `stable_duration_s`, `timeout_s`, `poll_s` | Aguarda condição e retorna snapshot. |
| `POST /assert` | `kind` (`window_exists`, `window_gone`, `control_exists`, `control_text`, `control_enabled`, `text_visible`, `visual_match`, `template_match`, `layout_clean`, `no_crash`) + parâmetros específicos | Retorna `{"passed": bool, "kind": str, "message": str, "details": {...}}`. |
| `POST /crash` | `{}` | Verifica crashes (`madExcept`, `WerFault.exe`, diálogos de exceção). |
| `POST /madexcept` | `{}` | Retrocompatível: captura abas `general` e `call stacks` do `madExcept`. |
| `POST /query` | `sql` | Executa SQL via sandbox com suporte a banco (ex.: `firebird_sky`). |
| `POST /export-scenario` | `name`, `out_path`, `append_no_crash` | Exporta `recorded_steps` para arquivo JSON executável. |
| `POST /stop` | `kill_attached`, `shutdown_daemon` | Limpa processo/sandbox/desktop isolado, gera `replay.html` e encerra daemon se `shutdown_daemon=true`. |

---

## 2. Protocolo MCP (`win-gui-agent-mcp`)

- **Transporte:** JSON-RPC 2.0 delimitado por quebra de linha (`\n`) sobre `stdin`/`stdout` em **UTF-8**.
- **Versão do protocolo:** `2024-11-05`.
- **Métodos suportados:**
  - `initialize` → retorna `serverInfo: {"name": "win-gui-agent", "version": "0.3.0"}` e `capabilities: {"tools": {}}`.
  - `notifications/initialized` → notificação sem resposta.
  - `ping` → `{}`.
  - `tools/list` → lista das **29 ferramentas `gui_*`** com seus respectivos `inputSchema`.
  - `resources/list` → `{"resources": []}`.
  - `prompts/list` → `{"prompts": []}`.
  - `tools/call` → executa a ferramenta e retorna `content`:
    - Bloco 1 (`type: "text"`): payload JSON da resposta (em modo `lean=true`, remove listas verbosas mantendo `elements_compact` e `delta`).
    - Bloco 2 (`type: "image"`, `mimeType: "image/png"`): imagem PNG em base64 (prioridade: `lint_png` → `diff_png` → `annotated_screenshot` → `screenshot`), redimensionada para `max_image_width=1280` quando necessário (informando `mcp_image_scale` no JSON).
