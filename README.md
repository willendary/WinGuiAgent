# WinGuiAgent

**Motor genérico de testes visuais, auditoria de layout e automação GUI para IA em qualquer executável Windows** (Win32, Delphi/VCL, WPF, WinForms, WinUI 3, Qt, Electron/Chromium, Tkinter, jogos/canvas).

[![Version](https://img.shields.io/badge/version-0.3.0-blue)](#)
[![Python](https://img.shields.io/badge/python-3.11%2B-green)](#)
[![License](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

---

## Documentação Completa

- **[Guia Completo de Uso (`docs/USAGE.md`)](docs/USAGE.md)** — todos os comandos CLI, cenários JSON, gravador de sessões, integração MCP (Antigravity/OpenCode/Cursor), sandboxes, matriz por tecnologia e troubleshooting.
- **[Arquitetura Técnica (`docs/ARCHITECTURE.md`)](docs/ARCHITECTURE.md)** — internals do backend Win32/UIA, Desktop Isolado (`CreateDesktopW`), captura WGC/GPU, OCR persistente, SSIM/anti-shift, FFT multi-escala/alpha, Visual Linter e guia de extensibilidade.
- **[Referência de API HTTP & MCP (`docs/API_REFERENCE.md`)](docs/API_REFERENCE.md)** — contrato completo dos endpoints REST do daemon e das 29 ferramentas MCP JSON-RPC 2.0.

---

## Principais Capacidades (v0.3.0)

- **Universal para Qualquer `.exe`:** `start`, `attach` (desconecta sem fechar o app do usuário), árvore completa de processos e **Desktop Windows Isolado** (`--isolated-desktop` via `CreateDesktopW`).
- **Set-of-Mark (SoM) + Fusão OCR + Modo Delta Econômico:** unifica controles Win32 + UIA com rótulos de OCR nativo para botões owner-drawn, gera `*_som.png` + `--grid`, e envia delta + imagens redimensionadas no MCP para economizar tokens.
- **Cliques Auto-Adaptativos (*Self-Healing*):** verifica visualmente antes/depois cada ação; se nada mudar, aciona fallbacks automáticos (UIA Pattern ↔ Win32 `PostMessageW` ↔ `BM_CLICK`) e reporta `visual_changed` + `healed`.
- **OCR Nativo Persistente (10× mais rápido):** worker WinRT em pipe (`pt-BR`/`en-US`) com cache SHA-1 (~50ms quente), sem instalar Tesseract.
- **Captura Multi-Estratégia + GPU/WGC:** `PW_RENDERFULLCONTENT` → `PrintWindow(0)` → `WM_PRINT` → `mss`/WGC GPU → `BitBlt`, com DPI Per-Monitor V2 e recorte automático de sombra DWM.
- **Regressão Visual Perceptual:** `SSIM`, tolerância a micro-shift (`--max-shift`), máscara automática de áreas dinâmicas (`--auto-mask-dynamic`, ex.: relógio/cursor piscando), `--ignore-rect` e imagem 3-painéis (`Baseline | Atual | Heatmap`).
- **Template Matching Multi-Escala com Alpha Mask:** NCC exata via FFT 2D (`--multi-scale` 0.75×–1.5×) invariante a DPI e com suporte a transparência RGBA.
- **Visual Layout Linter (`lint` / `layout_clean`):** QA visual automático sem baseline — detecta **sobreposição de controles**, **elementos cortados fora da janela**, **truncamento de texto**, **baixo contraste WCAG**, **alvos pequenos** e **desalinhamento**.
- **Lupa / Zoom (`crop` / `gui_crop`):** recorta e amplia sub-regiões ou controles específicos com OCR opcional.
- **Controles Semânticos & Diálogos Padrão:** `select` (ComboBox/ListBox), `checkbox` (idempotente), `table` (UIA + fallback de agrupamento OCR para grids owner-drawn), `file-dialog` (`#32770` Abrir/Salvar) e `clipboard`.
- **Gravador & Exportador de Cenários (`record` / `export-scenario` / `run`):** grava sessões reais ou interativas em cenários JSON repetíveis com `report.json` e `replay.html`.
- **Sandboxes Plugáveis:** `none` (padrão), `tempdir` (arquivos seed + `APPDATA` isolado) e `firebird_sky` (cópia descartável `.fdb` + HKCU temporário + `isql` + `gfix`).
- **29 Ferramentas MCP Nativas (`win-gui-agent-mcp`):** pronto para Antigravity, OpenCode, Claude Code e Cursor.

---

## Instalação Rápida

```powershell
git clone https://github.com/willendary/WinGuiAgent.git
cd WinGuiAgent
python -m pip install -e . --no-build-isolation --no-deps
win-gui-agent --version
```

---

## Início Rápido

### 1. Modo Interativo (CLI + Monitor Ao Vivo em `http://127.0.0.1:18765/`)
```powershell
win-gui-agent serve --port 18765 --out-dir .\runs\demo
win-gui-agent start --exe notepad.exe --ocr-enrich
win-gui-agent inspect --compact --delta --grid
win-gui-agent lint --ocr
win-gui-agent crop --ref 2 --zoom 2.0 --ocr
win-gui-agent diff --baseline .\baselines\home.png --max-shift 1 --min-ssim 0.98 --auto-mask-dynamic
win-gui-agent export-scenario --name meu_fluxo --out .\meu_fluxo.json
win-gui-agent stop --shutdown
```

### 2. Cenários Declarativos & Gravação
```powershell
# Executar cenário automatizado
win-gui-agent run .\examples\notepad_smoke.json --out-dir .\runs\notepad_smoke

# Gravar cliques reais e gerar JSON automaticamente
win-gui-agent record --exe notepad.exe --out .\gravado.json
```

### 3. MCP (Antigravity & OpenCode)
- **Antigravity (`~/.gemini/config/mcp_config.json`):**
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
- **OpenCode (`~/.config/opencode/opencode.jsonc`):**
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

---

## Testes

```powershell
python -m unittest discover -s tests -v
```
