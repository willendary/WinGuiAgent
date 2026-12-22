# Guia Completo de Uso — WinGuiAgent

Este guia cobre todos os fluxos de uso do **WinGuiAgent**: CLI interativa, Servidor MCP para agentes de IA, Cenários JSON automatizados, Gravador de sessões, Sandboxes plugáveis e Troubleshooting.

---

## 1. Instalação e Comandos Globais

Requer **Windows 10/11** e **Python 3.11+**.

```powershell
cd D:\Dados\Projetos\WinGuiAgent
python -m pip install -e . --no-build-isolation --no-deps
```

Após a instalação, três comandos ficam disponíveis globalmente no `PATH`:
- `win-gui-agent` (ou alias curto `wga`) — CLI completa
- `win-gui-agent-mcp` — Servidor MCP JSON-RPC 2.0 via stdio
- `python -m win_gui_agent` — Execução direta como módulo Python

---

## 2. Modo 1 — Integração MCP (Antigravity, OpenCode, Claude, Cursor)

O modo MCP permite que a IA chame ferramentas diretamente e receba os screenshots anotados (Set-of-Mark, Diff ou Lint) **embutidos como imagem PNG** na própria resposta, com redimensionamento automático (`max_image_width=1280`) e modo `lean=true` + `delta=true` para economizar tokens.

### Configuração
- **Antigravity (`%USERPROFILE%\.gemini\config\mcp_config.json`):**
  ```json
  {
    "mcpServers": {
      "win-gui-agent": {
        "command": "C:\\Users\\<usuario>\\AppData\\Local\\Programs\\Python\\Python312\\Scripts\\win-gui-agent-mcp.exe",
        "args": []
      }
    }
  }
  ```
- **OpenCode (`%USERPROFILE%\.config\opencode\opencode.jsonc`):**
  ```jsonc
  "mcp": {
    "win-gui-agent": {
      "type": "local",
      "command": [
        "C:\\Users\\<usuario>\\AppData\\Local\\Programs\\Python\\Python312\\Scripts\\win-gui-agent-mcp.exe"
      ],
      "enabled": true
    }
  }
  ```

> **Diretório de saída do MCP:** por padrão salva em `%TEMP%\win_gui_agent\mcp_sessions\<timestamp>`. Para fixar outro diretório, defina a variável de ambiente `WINGUI_OUT_DIR`.

### Catálogo das 37 Ferramentas MCP

Todas as ferramentas de sessão aceitam o parâmetro opcional `session` (padrão `"default"`), permitindo controlar múltiplas instâncias concorrentes.

| Categoria | Ferramenta | Descrição |
| :--- | :--- | :--- |
| **Ciclo & Multi-Sessão** | `gui_start` | Inicia qualquer `.exe` (`sandbox`, `isolated_desktop`, `auto_wait_s`, `ocr_enrich`, `prefer_gpu`, `record_video`). |
| | `gui_attach` | Conecta a processo/janela já aberto (sem fechar no `gui_stop`) com checagem UIPI. |
| | `gui_windows` | Lista janelas visíveis da sessão ou de todo o desktop (`all=true`). |
| | `gui_sessions` | Lista todas as sessões ativas no `SessionManager`. |
| | `gui_diff_sessions` | Compara visualmente duas sessões ativas em paralelo (`session_a` vs `session_b`) com SSIM e 3-painéis. |
| | `gui_compare_builds` | Roda um cenário JSON contra `old_exe` vs `new_exe` e gera relatório HTML/JSON/JUnit A/B. |
| | `gui_stop` | Encerra/desconecta sessão, limpa sandbox/desktop, finaliza `session.gif` e gera `replay.html`. |
| | `gui_prune` | Remove pastas temporárias/sandboxes órfãs antigas em `%TEMP%`. |
| **Visão & Inspeção** | `gui_inspect` | Captura SoM (`*_som.png`), refs `[1..N]`, delta de mudanças, fusão OCR, `uipi` e `perf`. |
| | `gui_screenshot` | Captura PNG limpo (com WGC Direct3D11 ocluída quando `prefer_gpu=true`). |
| | `gui_crop` | Recorta e amplia (`zoom`) uma área `[x1,y1,x2,y2]` ou controle `ref`, com OCR opcional. |
| | `gui_ocr` | Extrai texto e bounding boxes via WinRT OCR persistente (~50ms). |
| | `gui_find_image` | Localiza ícone/template por FFT NCC (`multi_scale` e alpha mask RGBA). |
| **Interação (Auto-Wait)** | `gui_click` | Clique Auto-Wait (`timeout_s`) + self-healing por `ref`, `name`, `automation_id`, `ocr_text`, `image` ou `(x, y)`. |
| | `gui_hover` | Move cursor sobre `ref`/`name`/`(x, y)`. |
| | `gui_type` | Digita texto com Auto-Wait (`auto`/`char`/`settext`/`uia`/`sendinput`), `secret=true` mascarado. |
| | `gui_key` | Envia tecla ou acorde (`ENTER`, `CTRL+S`, `CTRL+SHIFT+S`, `ALT+F4`, `SHIFT+TAB`). |
| | `gui_scroll` | Roda do mouse vertical ou horizontal. |
| | `gui_drag` | Arrasta entre `(x1,y1)->(x2,y2)` ou `from_ref->to_ref`. |
| | `gui_menu` | Lista ou aciona itens de `MainMenu`, popup `#32768` ou UIA `MenuBar`. |
| | `gui_window` | `resize`, `move`, `bounds`, `maximize`, `minimize`, `restore`, `focus`, `close`. |
| **Semântica** | `gui_select_option` | Seleciona item em ComboBox/ListBox com Auto-Wait. |
| | `gui_set_checkbox` | Marca/desmarca CheckBox de forma idempotente com Auto-Wait. |
| | `gui_read_table` | Extrai cabeçalhos e linhas de grids/tabelas (UIA + fallback OCR). |
| | `gui_file_dialog` | Preenche e confirma diálogos padrão `#32770` (Abrir/Salvar arquivo). |
| | `gui_clipboard` | Lê (`get`) ou escreve (`set`) texto Unicode na área de transferência. |
| **QA, Auditorias & Perf** | `gui_wait` | Espera janela abrir/fechar (`gone`), controle/texto aparecer, ou tela estabilizar (`stable`)/mudar (`change`). |
| | `gui_diff` | Compara visualmente vs baseline (SSIM, `max_shift_px`, `auto_mask_dynamic`, 3-painéis PNG). |
| | `gui_approve_baseline` | Promove o screenshot atual da sessão como baseline oficial aprovado. |
| | `gui_lint` | Linter visual de layout (sobreposição, corte, truncamento, contraste WCAG, alinhamento). |
| | `gui_responsive_audit` | Testa layout em múltiplos viewports (`1024x768`, `1280x720`, ...) e restaura geometria original. |
| | `gui_a11y_audit` | Audita acessibilidade (nomes ausentes, `AutomationId` duplicados, alvos pequenos e *focus traps* via `TAB`). |
| | `gui_perf` | Telemetria de RAM, Private MB, GDI/USER handles, CPU, latência e alertas de vazamento. |
| | `gui_assert` | Avalia 13 tipos de asserções (incluindo `layout_clean`, `responsive_clean`, `a11y_clean` e `perf_budget`). |
| | `gui_crash_check` | Detecta crashes, `WerFault.exe`, diálogos de erro e Delphi `madExcept`. |
| **Banco & Export** | `gui_query` | Executa SQL no sandbox (`sqlite` ou `firebird_sky`). |
| | `gui_export_scenario` | Exporta passos gravados da sessão atual para JSON executável. |

---

## 3. Modo 2 — CLI Interativa + Monitor Ao Vivo

Suba o daemon em um terminal (ou em background):
```powershell
win-gui-agent serve --port 18765 --out-dir .\runs\minha_sessao
```
Abra **`http://127.0.0.1:18765/`** no navegador (ou `msedge --app=http://127.0.0.1:18765 --window-size=900,600`) para acompanhar ao vivo com seletor de sessão, **Caixas SoM**, **Controle Remoto** (clique na imagem, envio de texto e atalhos), botão **Aprovar Baseline**, métricas em tempo real de **RAM/GDI/USER** e alerta de **UIPI**.

### Principais Comandos CLI

```powershell
# Descobrir janelas abertas no desktop
wga windows --all

# Iniciar executável com Auto-Wait (5s), vídeo GIF contínuo ou desktop Win32 isolado
wga start --exe "C:\App\MeuSistema.exe" --auto-wait 5 --record-video --ocr-enrich
wga start --exe "C:\App\MeuSistema.exe" --isolated-desktop

# Sandboxes plugáveis (tempdir, sqlite com SQL nativo, config_backup atômico)
wga start --exe "C:\App\MeuSistema.exe" --sandbox tempdir --seed-file ".\config.ini" --isolate-appdata
wga start --exe "C:\App\MeuSistema.exe" --sandbox sqlite --sqlite-db ".\dados.db"
wga query --sql "SELECT COUNT(*) FROM clientes"
wga start --exe "C:\App\MeuSistema.exe" --sandbox config_backup --config-file ".\app.ini" --config-reg-key "Software\MeuApp"

# Multi-sessão paralela (duas versões abertas ao mesmo tempo + diff ao vivo)
wga --session v1 start --exe ".\v1\App.exe"
wga --session v2 start --exe ".\v2\App.exe"
wga sessions
wga diff-sessions --a v1 --b v2 --min-ssim 0.98

# Comparador A/B completo (roda o mesmo cenário nas duas builds e gera HTML + JUnit)
wga compare-builds --old ".\v1\App.exe" --new ".\v2\App.exe" --scenario ".\smoke.json" --out-dir ".\runs\ab" --junit ".\runs\ab\junit.xml"

# Conectar em aplicativo já aberto
wga attach --process notepad.exe
wga attach --title "Meu Sistema"

# Inspecionar com Set-of-Mark, grade, fusão OCR e delta
wga inspect --compact --grid --ocr-enrich --delta

# Lupa / zoom em um controle específico + OCR local
wga crop --ref 6 --zoom 2.0 --ocr

# Auditorias sem baseline: Layout Linter, Responsivo Multi-Viewport, Acessibilidade/Tab-Order e Performance
wga lint --ocr
wga responsive-audit --viewports 1024x768,1280x720,1600x900
wga a11y-audit --max-tabs 30
wga perf

# Cliques (Auto-Wait + self-healing ativado por padrão)
wga click --ref 4 --timeout 5
wga click --name "Salvar" --timeout 5
wga click --automation-id "btnConfirmar"
wga click --ocr-text "Confirmar" --timeout 5
wga click --image ".\icons\save.png" --threshold 0.85
wga click --x 240 --y 120 --double
wga click --ref 8 --right

# Digitação e atalhos
wga type --ref 2 --text "Cliente Exemplo" --timeout 5
wga type --ref 3 --text "MinhaSenha" --secret --enter
wga key --key "CTRL+SHIFT+S"
wga key --key "ALT+F4"

# Controles semânticos e diálogos
wga select --ref 5 --option "Ativo" --timeout 5
wga checkbox --name "Aceitar termos"
wga checkbox --name "Modo debug" --unchecked
wga table --ref 9 --max-rows 50
wga file-dialog --path "D:\arquivos\teste.pdf" --confirm "Abrir"
wga clipboard --set "Texto copiado"
wga clipboard

# Navegação e janela
wga hover --ref 4
wga drag --from-ref 3 --to-ref 7
wga scroll --delta -5
wga menu --list
wga menu --invoke "Arquivo > Salvar Como..."
wga window --action resize --w 1280 --h 720

# Espera inteligente
wga wait --title "Confirmação" --timeout 15
wga wait --cls "#32770" --gone --timeout 10
wga wait --stable --stable-duration 0.6 --timeout 10
wga wait --change --timeout 10

# Visual Diff perceptual, Aprovação de Baseline & Template Matching multi-escala
wga diff --baseline ".\baselines\tela.png" --max-diff 0.01 --max-shift 1 --min-ssim 0.98 --auto-mask-dynamic
wga approve-baseline --baseline ".\baselines\tela.png"
wga find-image --template ".\icons\logo.png" --multi-scale --threshold 0.85

# Asserções (exit code 0 = PASS, 2 = FAIL)
wga assert --kind text_visible --text "Salvo com sucesso"
wga assert --kind layout_clean --use-ocr --strict
wga assert --kind responsive_clean --viewports 1024x768,1280x720
wga assert --kind a11y_clean
wga assert --kind perf_budget --max-ram-mb 400 --max-gdi-handles 500 --max-user-handles 300
wga assert --kind visual_match --baseline ".\baselines\tela.png" --max-shift 1 --min-ssim 0.98
wga assert --kind no_crash

# Exportar sessão atual como cenário JSON, limpar órfãos e encerrar
wga export-scenario --name regressao_cadastro --out ".\tests\regressao_cadastro.json"
wga prune --max-age-hours 24
wga stop --shutdown
```

---

## 4. Modo 3 — Cenários Declarativos JSON e Gravação

### Executando um Cenário (`run`)
```powershell
wga run .\examples\notepad_smoke.json --out-dir .\runs\ci_01 --var SAMPLE_TEXT="Valor customizado" --junit .\runs\ci_01\junit.xml --gif
```
- Variáveis `${MINHA_VAR}` são resolvidas a partir de `--var`, da chave `"vars"` no JSON ou de variáveis de ambiente do SO (ideal para nunca salvar senhas no repositório).
- Ao final, gera `report.json` (com telemetria de RAM/GDI/USER e pass/fail por etapa), `replay.html` interativo, `session.gif` (com `--gif`) e `junit.xml` (com `--junit`, pronto para GitHub Actions / Azure DevOps / GitLab CI).
- Código de saída: `0` se todas as etapas/asserções passarem, `2` se houver falha.

### Exemplo Completo de Cenário JSON
```json
{
  "name": "cadastro_regressao_visual",
  "continue_on_error": false,
  "vars": {
    "APP_EXE": "C:\\App\\MeuApp.exe"
  },
  "steps": [
    { "label": "Abrir app", "action": "start", "exe_path": "${APP_EXE}", "sandbox": "tempdir", "wait_s": 2.0 },
    { "label": "Esperar tela estabilizar", "action": "wait", "stable": true, "timeout_s": 10 },
    { "label": "Auditar layout inicial", "action": "assert", "kind": "layout_clean" },
    { "label": "Preencher nome", "action": "type", "control_type": "Edit", "text": "Maria Silva" },
    { "label": "Selecionar status", "action": "select", "name": "Status", "option": "Ativo" },
    { "label": "Clicar Salvar", "action": "click", "name": "Salvar" },
    { "label": "Validar mensagem", "action": "assert", "kind": "text_visible", "text": "Salvo com sucesso" },
    {
      "label": "Comparar regressao visual",
      "action": "assert",
      "kind": "visual_match",
      "baseline": "${SCENARIO_DIR}/baselines/salvo.png",
      "max_diff_ratio": 0.01,
      "max_shift_px": 1,
      "min_ssim": 0.98,
      "auto_mask_dynamic": true
    },
    { "label": "Sem crashes", "action": "assert", "kind": "no_crash" }
  ]
}
```

### Gravando Ações Humanas v2 (`record`)
```powershell
wga record --exe "C:\App\MeuApp.exe" --out ".\meu_cenario.json" --duration 120
```
Interaja normalmente com o aplicativo (mouse **e** teclado) e feche-o quando terminar:
- Detecta automaticamente controles clicados (`automation_id`, `name` ou coordenadas relativas) e texto digitado/atalhos (`CTRL+S`, `ENTER`, `TAB`, etc.).
- **Proteção automática de senhas:** campos com `ES_PASSWORD` ou `IsPassword` nunca gravam o texto real — emitem `${PASSWORD_1}` com `"secret": true`.
- **Checkpoint Visual (`F9`):** pressione `F9` a qualquer momento durante a gravação para salvar um screenshot baseline e injetar automaticamente uma asserção `visual_match` no cenário gerado.

### Integração com `pytest` e `unittest` (`pytest_plugin`)
O pacote registra automaticamente o plugin `pytest11` (`gui_agent` fixture):
```python
def test_login_and_layout(gui_agent):
    gui_agent.start(exe_path=r"C:\App\MeuApp.exe", auto_wait_s=5.0)
    gui_agent.type(text="admin", name="Usuario")
    gui_agent.click(name="Entrar")
    gui_agent.assert_layout()
    gui_agent.assert_perf(max_ram_mb=300, max_gdi_handles=400)
    gui_agent.assert_no_crash()
```
Para suites em `unittest`, herde de `win_gui_agent.pytest_plugin.GuiTestCase` (que disponibiliza `self.gui` com `tearDown` automático).

---

## 5. Execução Virtual Sem Roubo de Mouse/Foco + Acompanhamento Ao Vivo

### Modo 1 — Desktop Isolado + Live Stream MJPEG / Picture-in-Picture (instantâneo, sem VM)
- **`no_steal=True` (padrão):** impede que ações de automação chamem `SetForegroundWindow`, `SendInput` ou `AttachThreadInput + SetFocus` no seu desktop principal (`WinSta0\Default`) e inicia processos com `SW_SHOWNOACTIVATE`.
- **`isolated_desktop=True` (`--isolated-desktop`):** abre o `.exe` dentro de um desktop Win32 oculto (`CreateDesktopW`), fora da sua tela e da barra de tarefas.
- **Assistir ao vivo sem perder o foco:**
  - **Via MCP:** `gui_start(exe_path=..., isolated_desktop=True, live_preview=True, open_preview="pip")` sobe automaticamente o Live Viewer local embarcado no MCP, retorna `live_viewer.url` / `live_viewer.stream_url` (também acessível via resource `wga://viewer`) e abre a janela flutuante **Picture-in-Picture** (`WS_EX_NOACTIVATE`) no canto da tela com toggle **SoM** e botão **Controlar**.
  - **Via CLI:**
    ```powershell
    win-gui-agent serve --port 18765 --out-dir .\runs\virtual
    win-gui-agent start --exe "C:\App\MeuApp.exe" --isolated-desktop
    wga preview --port 18765 --fps 5          # Janela flutuante PiP (nao rouba foco)
    wga preview --port 18765 --browser        # Abre /viewer com Stream MJPEG no navegador
    ```
  - **Padrão via ambiente (`win-gui-agent.toml` ou env):** `WINGUI_ISOLATED_DESKTOP=1`, `WINGUI_NO_STEAL=1`, `WINGUI_LIVE_PREVIEW=1`, `WINGUI_LIVE_PREVIEW_OPEN=pip`.

### Modo 2 — Windows Sandbox (`.wsb`) + Remote Daemon Bridge (isolamento 100% de kernel)
Para aplicativos que exigem `SendInput` físico, menus customizados complexos, Electron/GPU ou isolamento total de registro/clipboard/arquivos (Windows 10/11 Pro/Enterprise):
- Verifique disponibilidade: `wga doctor` (check `windows_sandbox`; para habilitar como Admin: `Enable-WindowsOptionalFeature -FeatureName Containers-DisposableClientVM -All -Online`).
- **Via MCP:** `gui_start(exe_path="C:\\App\\MeuApp.exe", sandbox="windows_sandbox", open_preview="pip")` — gera `.wsb` com token Bearer efêmero, mapeia o app (somente leitura), sobe o daemon WinGuiAgent dentro do Windows Sandbox, faz proxy transparente de todas as tools `gui_*` e transmite o vídeo ao vivo no seu host!
- **Via CLI (Windows Sandbox ou VM remota):**
  ```powershell
  wga sandbox-launch --exe "C:\App\MeuApp.exe" --open-preview pip
  # Ou gerar apenas o .wsb sem abrir (dry-run):
  wga sandbox-launch --exe "C:\App\MeuApp.exe" --dry-run
  # Controlar qualquer daemon remoto (Windows Sandbox / Hyper-V / LAN):
  wga inspect --url http://172.25.10.2:18765 --auth-token "<TOKEN>"
  ```

---

## 6. Matriz de Compatibilidade e Recomendações por Tecnologia

| Tecnologia | `input_mode` recomendado | Captura recomendada | Dicas |
| :--- | :--- | :--- | :--- |
| **Win32, Delphi/VCL, DevExpress, WinForms, MFC** | `auto` ou `background` | Padrão (`PrintWindow`) | Roda 100% em segundo plano sem tocar no mouse. Use `--sandbox firebird_sky` para bancos Firebird. |
| **WPF, WinUI 3, UWP** | `auto` ou `uia` | Padrão (`PrintWindow`) | Prefira `--automation-id` e `--ref`; UIA Patterns funcionam de forma confiável. |
| **Electron / WebView2 / CEF** | `auto` (ou `foreground` se custom) | Padrão ou `--prefer-gpu` | Se possível, inicie Electron com `--arg=--force-renderer-accessibility` para árvore UIA completa. |
| **Qt, Tkinter, Flutter, Java Swing** | `auto` + `--ocr-enrich` (ou `foreground` em desktop isolado) | Padrão ou `--prefer-gpu` | Use `--ocr-enrich` no `inspect` para rotular botões owner-drawn automaticamente. |
| **Jogos / DirectX / OpenGL / Vulkan** | `foreground` | `--prefer-gpu` / `--screen-fallback` | Use `--grid`, `--ocr-text` e `--image --multi-scale`. |

---

## 6. Troubleshooting

- **Screenshot veio totalmente preto (app GPU/DirectX/Electron) ou janela está atrás de outra:**
  Passe `--prefer-gpu` (ativa **WGC Direct3D11 real** via `IGraphicsCaptureItemInterop`, que captura a janela diretamente da GPU mesmo ocluída) ou `--screen-fallback`.
- **Clique retornou `visual_changed: false`:**
  Verifique o campo `attempts` no retorno. Se o framework ignorar mensagens em background (ex.: Tkinter/Qt consultando `GetCursorPos`), tente `--input-mode foreground` ou lance com `--isolated-desktop`.
- **Erro `Access Denied` ou janela não responde a mensagens (UIPI / UAC):**
  O campo `uipi` no retorno de `start`/`attach`/`inspect` sinaliza `uipi_blocked: true` automaticamente quando o executável alvo está elevado como Administrador e o agente não está. Execute o terminal/daemon com o mesmo nível de privilégio.
- **OCR não reconhece idioma ou acentos:**
  Verifique os pacotes de idioma WinRT instalados no Windows (`pt-BR`, `en-US`) ou informe `--lang pt-BR` / `--lang en-US`.
- **Falso positivo no Visual Diff por cursor piscando ou relógio:**
  Use `--auto-mask-dynamic` (detecta e mascara automaticamente áreas que mudam sozinhas) ou `--ignore-rect x1,y1,x2,y2` + `--max-shift 1 --min-ssim 0.98`.

---

## 7. Modo 4 — Plataforma Autônoma v2.0 e Studio Web UI

A evolução v2.0 adiciona a camada autônoma orientada por objetivos em linguagem natural (com suporte multi-provedor de IA e modo tradicional/offline com `provider="none"`), mantendo 100% de compatibilidade com os comandos CLI e as 37 ferramentas MCP legadas.

### Subir a Interface Web Studio (`studio`)
```powershell
wga studio --host 127.0.0.1 --port 18766
```
Abra `http://127.0.0.1:18766/studio` para acessar:
- **Dashboard Operacional**: estado do agente, métricas de processo, sessões/aplicações detectadas e alertas de aprovação humana pendente.
- **Chat de Automação**: envie instruções em linguagem natural, inspecione o plano estruturado validável etapa a etapa e aprove/rejeite operações críticas com token verificável.
- **Monitor Visual**: preview em tempo real com caixas delimitadoras e árvore de elementos detectados.
- **Gerenciador de Tarefas**: histórico completo com evidências de verificação e diagnóstico forense de falhas.
- **Configurações**: provedor de IA, modelos por função, modo de segurança, plugins instalados, memória inteligente e logs de auditoria.

### Executar uma Tarefa Autônoma pela CLI (`agent`)
```powershell
# Gerar apenas o plano estruturado sem executar
wga agent --goal "Abra o Bloco de Notas, escreva 'Resumo Q4' e salve como resumo.txt" --plan-only

# Planejar, executar e validar por evidências
wga agent --goal "Abra o Bloco de Notas, escreva 'Resumo Q4' e salve como resumo.txt" --json

# Demonstração reproduzível completa (Bloco de Notas + Aprovação Humana + Plugins + Memória)
python examples/autonomous_demo.py
```

