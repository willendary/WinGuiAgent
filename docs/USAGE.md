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

### Catálogo das 29 Ferramentas MCP

| Categoria | Ferramenta | Descrição |
| :--- | :--- | :--- |
| **Ciclo de Sessão** | `gui_start` | Inicia qualquer `.exe` (suporta `sandbox`, `isolated_desktop`, `ocr_enrich`, `prefer_gpu`). |
| | `gui_attach` | Conecta a processo/janela já aberto (sem fechar ao chamar `gui_stop`). |
| | `gui_windows` | Lista janelas visíveis da sessão ou de todo o desktop (`all=true`). |
| | `gui_stop` | Encerra/desconecta sessão, limpa sandbox/desktop e gera `replay.html`. |
| **Visão & Inspeção** | `gui_inspect` | Captura SoM (`*_som.png`), lista compacta de refs `[1..N]`, delta de mudanças e fusão OCR opcional. |
| | `gui_screenshot` | Captura PNG limpo (ou com `annotate`, `grid`, `prefer_gpu`). |
| | `gui_crop` | Recorta e amplia (`zoom`) uma área `[x1,y1,x2,y2]` ou controle `ref`, com OCR opcional. |
| | `gui_ocr` | Extrai texto e bounding boxes via WinRT OCR persistente (~50ms). |
| | `gui_find_image` | Localiza ícone/template por FFT NCC (suporta `multi_scale` e alpha mask RGBA). |
| **Interação** | `gui_click` | Clique self-healing por `ref`, `name`, `automation_id`, `ocr_text`, `image` ou `(x, y)`. |
| | `gui_hover` | Move cursor sobre `ref`/`name`/`(x, y)`. |
| | `gui_type` | Digita texto (`auto`/`char`/`settext`/`uia`/`sendinput`), com `secret=true` mascarado. |
| | `gui_key` | Envia tecla ou acorde (`ENTER`, `CTRL+S`, `CTRL+SHIFT+S`, `ALT+F4`, `SHIFT+TAB`). |
| | `gui_scroll` | Roda do mouse vertical ou horizontal (`delta` positivo = cima/direita, negativo = baixo/esquerda). |
| | `gui_drag` | Arrasta entre `(x1,y1)->(x2,y2)` ou `from_ref->to_ref`. |
| | `gui_menu` | Lista ou aciona itens de `MainMenu`, popup `#32768` ou UIA `MenuBar`. |
| | `gui_window` | `resize`, `move`, `bounds`, `maximize`, `minimize`, `restore`, `focus`, `close`. |
| **Semântica** | `gui_select_option` | Seleciona item em ComboBox ou ListBox por texto. |
| | `gui_set_checkbox` | Marca/desmarca CheckBox de forma idempotente. |
| | `gui_read_table` | Extrai cabeçalhos e linhas de grids/tabelas (UIA + fallback OCR). |
| | `gui_file_dialog` | Preenche e confirma diálogos padrão `#32770` (Abrir/Salvar arquivo). |
| | `gui_clipboard` | Lê (`get`) ou escreve (`set`) texto Unicode na área de transferência. |
| **QA & Validação** | `gui_wait` | Espera janela abrir/fechar (`gone`), controle/texto aparecer, ou tela estabilizar (`stable`)/mudar (`change`). |
| | `gui_diff` | Compara visualmente vs baseline (SSIM, `max_shift_px`, `auto_mask_dynamic`, 3-painéis PNG). |
| | `gui_lint` | Linter visual de layout (sobreposição, corte, truncamento, contraste, alinhamento). |
| | `gui_assert` | Avalia 10 tipos de asserções funcionais, de layout e visuais. |
| | `gui_crash_check` | Detecta crashes, `WerFault.exe`, diálogos de erro e Delphi `madExcept`. |
| **Banco & Export** | `gui_query` | Executa SQL na cópia descartável (quando usando sandbox `firebird_sky`). |
| | `gui_export_scenario` | Exporta passos gravados da sessão atual para JSON executável. |

---

## 3. Modo 2 — CLI Interativa + Monitor Ao Vivo

Suba o daemon em um terminal (ou em background):
```powershell
win-gui-agent serve --port 18765 --out-dir .\runs\minha_sessao
```
Abra **`http://127.0.0.1:18765/`** no navegador (ou `msedge --app=http://127.0.0.1:18765 --window-size=800,520`) para acompanhar ao vivo com botão **Caixas SoM** e leitura de coordenadas `(x, y)` no cursor.

### Principais Comandos CLI

```powershell
# Descobrir janelas abertas no desktop
wga windows --all

# Iniciar executável genérico (ou com desktop Win32 isolado)
wga start --exe "C:\App\MeuSistema.exe" --wait 2 --ocr-enrich
wga start --exe "C:\App\MeuSistema.exe" --isolated-desktop

# Iniciar com pasta temporária isolada + APPDATA isolado
wga start --exe "C:\App\MeuSistema.exe" --sandbox tempdir --seed-file ".\config.ini" --isolate-appdata

# Conectar em aplicativo já aberto
wga attach --process notepad.exe
wga attach --title "Meu Sistema"

# Inspecionar com Set-of-Mark, grade, fusão OCR e delta
wga inspect --compact --grid --ocr-enrich --delta

# Lupa / zoom em um controle específico + OCR local
wga crop --ref 6 --zoom 2.0 --ocr

# Auditar qualidade visual do layout (sem baseline)
wga lint --ocr

# Cliques (self-healing ativado por padrão)
wga click --ref 4
wga click --name "Salvar"
wga click --automation-id "btnConfirmar"
wga click --ocr-text "Confirmar"
wga click --image ".\icons\save.png" --threshold 0.85
wga click --x 240 --y 120 --double
wga click --ref 8 --right

# Digitação e atalhos
wga type --ref 2 --text "Cliente Exemplo"
wga type --ref 3 --text "MinhaSenha" --secret --enter
wga key --key "CTRL+SHIFT+S"
wga key --key "ALT+F4"

# Controles semânticos e diálogos
wga select --ref 5 --option "Ativo"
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

# Visual Diff perceptual & Template Matching multi-escala
wga diff --baseline ".\baselines\tela.png" --max-diff 0.01 --max-shift 1 --min-ssim 0.98 --auto-mask-dynamic
wga find-image --template ".\icons\logo.png" --multi-scale --threshold 0.85

# Asserções (exit code 0 = PASS, 2 = FAIL)
wga assert --kind text_visible --text "Salvo com sucesso"
wga assert --kind layout_clean --use-ocr --strict
wga assert --kind visual_match --baseline ".\baselines\tela.png" --max-shift 1 --min-ssim 0.98
wga assert --kind no_crash

# Exportar sessão atual como cenário JSON e encerrar
wga export-scenario --name regressao_cadastro --out ".\tests\regressao_cadastro.json"
wga stop --shutdown
```

---

## 4. Modo 3 — Cenários Declarativos JSON e Gravação

### Executando um Cenário (`run`)
```powershell
wga run .\examples\notepad_smoke.json --out-dir .\runs\ci_01 --var SAMPLE_TEXT="Valor customizado"
```
- Variáveis `${MINHA_VAR}` são resolvidas a partir de `--var`, da chave `"vars"` no JSON ou de variáveis de ambiente do SO (ideal para nunca salvar senhas no repositório).
- Ao final, gera `report.json` (resumo completo com tempos e pass/fail por etapa) e `replay.html` interativo.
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

### Gravando Ações Humanas (`record`)
```powershell
wga record --exe "C:\App\MeuApp.exe" --out ".\meu_cenario.json" --duration 120
```
Interaja normalmente com o aplicativo e feche-o quando terminar — o gravador identifica automaticamente os controles clicados (`automation_id`, `name` ou coordenadas relativas) e gera o JSON pronto para rodar com `wga run`.

---

## 5. Matriz de Compatibilidade e Recomendações por Tecnologia

| Tecnologia | `input_mode` recomendado | Captura recomendada | Dicas |
| :--- | :--- | :--- | :--- |
| **Win32, Delphi/VCL, DevExpress, WinForms, MFC** | `auto` ou `background` | Padrão (`PrintWindow`) | Roda 100% em segundo plano sem tocar no mouse. Use `--sandbox firebird_sky` para bancos Firebird. |
| **WPF, WinUI 3, UWP** | `auto` ou `uia` | Padrão (`PrintWindow`) | Prefira `--automation-id` e `--ref`; UIA Patterns funcionam de forma confiável. |
| **Electron / WebView2 / CEF** | `auto` (ou `foreground` se custom) | Padrão ou `--prefer-gpu` | Se possível, inicie Electron com `--arg=--force-renderer-accessibility` para árvore UIA completa. |
| **Qt, Tkinter, Flutter, Java Swing** | `auto` + `--ocr-enrich` (ou `foreground` em desktop isolado) | Padrão ou `--prefer-gpu` | Use `--ocr-enrich` no `inspect` para rotular botões owner-drawn automaticamente. |
| **Jogos / DirectX / OpenGL / Vulkan** | `foreground` | `--prefer-gpu` / `--screen-fallback` | Use `--grid`, `--ocr-text` e `--image --multi-scale`. |

---

## 6. Troubleshooting

- **Screenshot veio totalmente preto (app GPU/DirectX/Electron):**
  Passe `--prefer-gpu` ou `--screen-fallback` (usa `mss` / DWM GPU capture).
- **Clique retornou `visual_changed: false`:**
  Verifique o campo `attempts` no retorno. Se o framework ignorar mensagens em background (ex.: Tkinter/Qt consultando `GetCursorPos`), tente `--input-mode foreground` ou lance com `--isolated-desktop`.
- **Erro `Access Denied` ou janela não responde a mensagens (UIPI / UAC):**
  Se o executável alvo rodar como **Administrador**, o Windows bloqueia automação originada de um processo não elevado. Execute o terminal/daemon com o mesmo nível de privilégio.
- **OCR não reconhece idioma ou acentos:**
  Verifique os pacotes de idioma WinRT instalados no Windows (`pt-BR`, `en-US`) ou informe `--lang pt-BR` / `--lang en-US`.
- **Falso positivo no Visual Diff por cursor piscando ou relógio:**
  Use `--auto-mask-dynamic` (detecta e mascara automaticamente áreas que mudam sozinhas) ou `--ignore-rect x1,y1,x2,y2` + `--max-shift 1 --min-ssim 0.98`.
