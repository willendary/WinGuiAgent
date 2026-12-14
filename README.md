# WinGuiAgent

**Motor genérico de testes visuais e automação GUI para IA em qualquer executável Windows** (Win32, Delphi/VCL, WPF, WinForms, WinUI 3, Qt, Electron/Chromium, tkinter, jogos/canvas).

Evolução desacoplada e genérica do antigo `SkyGuiAgent`: remove o acoplamento obrigatório a Firebird/Delphi, mantendo o isolamento de banco/Registro da Sky como um **plugin de sandbox opcional** (`--sandbox firebird_sky`).

## Principais Capacidades

- **100% Genérico para Qualquer `.exe`:**
  - `start --exe <app.exe>` sem exigir banco de dados nem argumentos específicos.
  - `attach --pid / --process / --title / --cls` para conectar a aplicativos já abertos (ao encerrar com `stop`, apenas desconecta sem matar o app do usuário).
  - Rastreamento completo da **árvore de processos** (suporta apps multi-processo como Electron, WebView2 e launchers).
- **Set-of-Mark (SoM) Visual Grounding para IA:**
  - Unifica e deduplica controles Win32 + UI Automation (UIA) em referências numéricas `[1]`, `[2]`, `[3]`...
  - Gera screenshots anotados (`*_som.png`) com caixas coloridas por categoria e grade opcional de coordenadas (`--grid`), permitindo que a IA clique e digite usando `--ref 5` sem chutar pixels.
- **Motor Visual Completo (sem dependências pesadas):**
  - **Visual Diff & Regressão (`diff`, `assert --kind visual_match`):** compara contra baseline PNG com tolerância perceptual, máscaras de regiões dinâmicas (`--ignore-rect x1,y1,x2,y2`), detecção de regiões alteradas e imagem 3-painéis (`Baseline | Atual | Heatmap`).
  - **OCR Nativo do Windows (`ocr`, `click --ocr-text`, `assert --kind text_visible --use-ocr`):** usa WinRT OCR embutido no Windows 10/11 (`pt-BR`/`en-US`) com bounding boxes por palavra/frase — funciona até em controles custom-drawn/canvas/Direct2D.
  - **Template Matching por FFT (`find-image`, `click --image`, `assert --kind template_match`):** correlação cruzada normalizada exata via `numpy` FFT para localizar ícones/imagens em milissegundos.
  - **Espera Inteligente (`wait --stable`, `wait --change`, `wait --gone`, `wait --control-name`):** elimina `sleep` arbitrário aguardando estabilidade ou mudança visual real.
- **Captura e Input Robustos:**
  - **DPI Per-Monitor V2** ativado automaticamente (coordenadas físicas exatas em escalas 125%/150%+).
  - Recorte automático da sombra invisível do Windows DWM (`DWMWA_EXTENDED_FRAME_BOUNDS`).
  - Cascata multi-estratégia de captura (`PW_RENDERFULLCONTENT` -> `PrintWindow(0)` -> `WM_PRINT` -> fallback opcional `BitBlt`).
  - Leitura segura cross-process via `WM_GETTEXT` com proteção automática de campos de senha (`ES_PASSWORD` / `EM_GETPASSWORDCHAR` mascarados como `***`).
  - Modos de entrada `auto`, `background` (`PostMessageW` sem roubar mouse/foco), `uia` (UIA Patterns) e `foreground` (`SendInput` opt-in).
  - Suporte completo a **chords de teclado** (`CTRL+S`, `CTRL+SHIFT+S`, `ALT+F4`, `SHIFT+TAB`), **hover**, **drag-and-drop**, **scroll** (vertical/horizontal) e **gerenciamento de janela** (resize/move/maximize/minimize/restore/close).
- **Detector Genérico de Crashes (`crash`):** monitora saída inesperada, Windows Error Reporting (`WerFault.exe`), diálogos modais de erro/exceção e Delphi `madExcept`.
- **Sandboxes Plugáveis:**
  - `none` (padrão): executa diretamente.
  - `tempdir`: cria pasta temporária descartável, copia arquivos seed e isola `APPDATA`/`LOCALAPPDATA` se solicitado.
  - `firebird_sky`: preserva integralmente o isolamento de cópia descartável `.fdb` + chave HKCU temporária + `isql` + `gfix`.
- **Cenários Declarativos (`run`) + Servidor MCP Nativo (`mcp`) + Monitor Ao Vivo & Replay HTML:**
  - Execute suítes JSON repetíveis com `win-gui-agent run cenario.json` gerando `report.json` + `replay.html` interativo (com alternância Original / SoM / Diff e filtros de asserção).
  - Conecte diretamente a qualquer cliente IA via MCP stdio (`win-gui-agent mcp` ou `win-gui-agent-mcp`) devolvendo screenshots SoM diretamente no contexto multimodal.

## Instalação

```powershell
cd D:\Dados\Projetos\WinGuiAgent
python -m pip install -e . --no-build-isolation --no-deps
```

## Uso Rápido (CLI)

### 1. Modo Interativo (Daemon + Monitor Ao Vivo)
```powershell
# Subir servidor HTTP + Monitor Ao Vivo (http://127.0.0.1:18765/)
win-gui-agent serve --port 18765 --out-dir .\runs\sessao1

# Abrir qualquer executável
win-gui-agent start --exe notepad.exe

# Ou anexar a um aplicativo já aberto
win-gui-agent attach --title "Sem título"

# Inspecionar com Set-of-Mark + grade de coordenadas
win-gui-agent inspect --grid --compact

# Interagir por ref SoM, nome, AutomationId, OCR ou imagem
win-gui-agent click --ref 3
win-gui-agent type --ref 4 --text "Olá mundo!"
win-gui-agent key --key "CTRL+A"
win-gui-agent click --ocr-text "Arquivo"
win-gui-agent scroll --delta -5
win-gui-agent window --action resize --w 1024 --h 768

# Comparação visual e asserções
win-gui-agent diff --baseline .\baselines\tela_principal.png --max-diff 0.01
win-gui-agent assert --kind text_visible --text "Olá mundo!"
win-gui-agent assert --kind no_crash

# Encerrar, limpar sandbox e gerar replay.html
win-gui-agent stop --shutdown
```

### 2. Cenários Declarativos (CI / Regressão Visual)
```powershell
win-gui-agent run .\examples\notepad_smoke.json --out-dir .\runs\notepad_test
```

### 3. Servidor MCP para Agentes de IA (Antigravity, OpenCode, Claude, Cursor)
```powershell
win-gui-agent-mcp
# ou com diretório explícito de saída:
win-gui-agent mcp --out-dir .\runs\mcp_session
```

Exemplo de configuração MCP (`mcp_config.json` / Antigravity):
```json
{
  "mcpServers": {
    "win-gui-agent": {
      "command": "win-gui-agent-mcp",
      "args": []
    }
  }
}
```

Exemplo de configuração MCP (`opencode.jsonc` / OpenCode):
```jsonc
{
  "mcp": {
    "win-gui-agent": {
      "type": "local",
      "command": ["win-gui-agent-mcp"],
      "enabled": true
    }
  }
}
```

### 4. Uso com Plugin Firebird/Sky (Retrocompatível)
```powershell
win-gui-agent start --exe "C:\App\Sistema.exe" --fdb "C:\Dados\banco.fdb" --wait 4
win-gui-agent query --sql "SELECT FIRST 5 * FROM RECIBOS;"
win-gui-agent stop --shutdown
```

## Testes

```powershell
python -m unittest discover -s tests -v
```
