# WinGuiAgent

**Motor genérico de testes visuais, auditoria de layout/acessibilidade, performance e automação GUI para IA em qualquer executável Windows** (Win32, Delphi/VCL, WPF, WinForms, WinUI 3, Qt, Electron/Chromium, Tkinter, jogos/canvas).

[![Version](https://img.shields.io/badge/version-1.0.0-brightgreen)](#)
[![Python](https://img.shields.io/badge/python-3.11%2B-green)](#)
[![MCP Tools](https://img.shields.io/badge/MCP%20tools-37-blue)](#)
[![License](https://img.shields.io/badge/license-MIT-lightgrey)](LICENSE)

---

## Documentação Completa

- **[Guia Completo de Uso (`docs/USAGE.md`)](docs/USAGE.md)** — CLI interativa, `wga doctor`, multi-sessões, comparador A/B de builds, cenários JSON, gravador v2, `pytest` plugin, integração MCP, sandboxes e troubleshooting.
- **[Arquitetura Técnica (`docs/ARCHITECTURE.md`)](docs/ARCHITECTURE.md)** — internals Win32/UIA, Auto-Wait, captura Direct3D11 WGC ocluída, Job Objects, Desktop Isolado, diagnósticos UIPI/RAM/GDI/NTSTATUS, OCR persistente, SSIM/anti-shift, FFT e contratos tipados.
- **[Referência de API HTTP & MCP (`docs/API_REFERENCE.md`)](docs/API_REFERENCE.md)** — endpoints REST endurecidos (Bearer auth, anti-CSRF, `DELETE /sessions/<nome>`) e protocolo MCP (37 tools, Resources e Prompts).
- **[Segurança e Hardening (`docs/SECURITY.md`)](docs/SECURITY.md)** & **[Política (`SECURITY.md`)](SECURITY.md)** — modos de segurança (`read_only`, `test_sandbox`, `interactive`, `admin`), proteção anti-CSRF/DNS rebinding, contenção de escrita e redação de segredos.
- **[Guia de Integração com IA (`docs/AI_INTEGRATION.md`)](docs/AI_INTEGRATION.md)** — padrões econômicos de tokens, MCP Resources/Prompts e tratamento de erros estruturados.
- **[Extensibilidade e Plugins (`docs/PLUGINS.md`)](docs/PLUGINS.md)** · **[Contribuição (`CONTRIBUTING.md`)](CONTRIBUTING.md)** · **[Changelog (`CHANGELOG.md`)](CHANGELOG.md)**

---

## Principais Capacidades (v1.0.0)

- **Playwright-style Auto-Wait (`--auto-wait` / `--timeout`):** `click`, `type`, `select` e `checkbox` aguardam automaticamente janelas, controles (incluindo `ocr_text` e `image`) e estado habilitado (`enabled=True`) sem precisar de `sleep` manual.
- **Captura GPU/WGC Real Ocluída (Direct3D11):** captura janelas DirectX/OpenGL/Vulkan/Electron/WebView2 **mesmo atrás de outras janelas** via `IGraphicsCaptureItemInterop::CreateForWindow` + `Direct3D11CaptureFramePool`, com fallback automático `PrintWindow` / `WM_PRINT` / `mss` / `BitBlt` e DPI Per-Monitor V2.
- **Universal + Execução Virtual sem Roubo de Foco (`no_steal` + Desktop Isolado + PiP + Windows Sandbox):** `no_steal=True` ativo por padrão (bloqueia `SetForegroundWindow`/`SendInput`/`SetFocus` na tela principal), `CreateDesktopW` (`--isolated-desktop`), **Live Stream MJPEG (`/stream.mjpeg`) + janela flutuante Picture-in-Picture (`wga preview` / `open_preview="pip"` com `WS_EX_NOACTIVATE`)** auto-iniciado também no MCP, e isolamento total via **`sandbox="windows_sandbox"` (`.wsb`) + Remote Daemon Bridge (`--url` / `remote_url`)**, além de multi-sessão (`--session v1` vs `--session v2`) e comparador **A/B (`compare-builds`)**.
- **Telemetria de Recursos & Diagnóstico UAC/UIPI:** monitora **RAM (Working Set / Private MB)**, **GDI handles**, **USER handles**, CPU e latência por passo, dispara alertas de vazamento e asserção `perf_budget`, além de detectar automaticamente incompatibilidade de elevação UAC/UIPI (`TokenElevation`).
- **Set-of-Mark (SoM) + Fusão OCR + Self-Healing Clicks:** unifica Win32 + UIA + OCR nativo WinRT persistente (~50ms quente), envia delta + imagens redimensionadas no MCP e verifica visualmente antes/depois cada clique com fallbacks automáticos.
- **Auditoria Completa sem Baseline:**
  - **Visual Layout Linter (`lint` / `layout_clean`):** sobreposição, corte fora da janela, truncamento de texto, contraste WCAG, alvos pequenos e desalinhamento.
  - **Auditoria Responsiva Multi-Resolução (`responsive-audit` / `responsive_clean`):** redimensiona por vários viewports (`1024x768`, `1280x720`, `1920x1080`), roda o linter em cada um e restaura o tamanho original.
  - **Auditoria de Acessibilidade & Tab-Order (`a11y-audit` / `a11y_clean`):** detecta controles sem `Name`, `AutomationId` duplicados, alvos pequenos e **focus traps** navegando via `TAB`.
- **Regressão Visual Perceptual & Template Matching:** `SSIM`, `--max-shift`, `--auto-mask-dynamic`, 3-painéis (`Baseline | Atual | Heatmap`), `approve-baseline` (CLI/MCP/Monitor Ao Vivo), Lupa `crop` e FFT 2D multi-escala com alpha mask RGBA.
- **Gravador v2 + Monitor Ao Vivo Interativo + Vídeo GIF/MP4:** grava cliques + teclado com mascaramento automático de senhas (`ES_PASSWORD`/`IsPassword`) e checkpoint de baseline em `F9`; Monitor Ao Vivo com **controle remoto** (clique/digitação/atalhos), botão **Aprovar Baseline**, painel de RAM/GDI/USER e vídeo animado `session.gif` (ou `.mp4` com `ffmpeg`).
- **CI/CD & `pytest` Plugin:** exporta **JUnit XML** (`--junit`), registra plugin nativo `pytest11` (`gui_agent` fixture + `GuiTestClient` + `GuiTestCase`).
- **5 Sandboxes Plugáveis + Faxina de Órfãos (`prune`):** `none`, `tempdir`, `sqlite` (clona DB + WAL/SHM + `query` SQL), `config_backup` (backup/restore atômico de `.ini`/`.json`/chaves HKCU) e `firebird_sky`.
- **37 Ferramentas MCP Nativas (`win-gui-agent-mcp`):** pronto para Antigravity, OpenCode, Claude Code e Cursor.

---

## Instalação Rápida

```powershell
git clone https://github.com/willendary/WinGuiAgent.git
cd WinGuiAgent
python -m pip install -e ".[gpu]" --no-build-isolation --no-deps
win-gui-agent --version
wga doctor
```

---

## Início Rápido

### 1. Modo Interativo + Monitor Ao Vivo (`http://127.0.0.1:18765/`)
```powershell
win-gui-agent serve --port 18765 --out-dir .\runs\demo
win-gui-agent start --exe notepad.exe --auto-wait 5 --record-video
win-gui-agent inspect --compact --delta --grid
win-gui-agent lint --ocr
win-gui-agent responsive-audit --viewports 1024x768,1280x720
win-gui-agent a11y-audit --max-tabs 30
win-gui-agent perf
win-gui-agent stop --shutdown
```

### 2. Comparação A/B entre Duas Versões de um `.exe` (CI/CD)
```powershell
win-gui-agent compare-builds --old .\builds\v1\MeuApp.exe --new .\builds\v2\MeuApp.exe --scenario .\tests\smoke.json --out-dir .\runs\ab_v1_v2 --junit .\runs\ab_v1_v2\junit.xml
```

### 3. Cenários, Gravação v2 e `pytest`
```powershell
# Executar cenário gerando JUnit XML + GIF animado
win-gui-agent run .\examples\notepad_smoke.json --out-dir .\runs\ci --junit .\runs\ci\junit.xml --gif

# Gravar mouse + teclado (senhas mascaradas, F9 cria baseline)
win-gui-agent record --exe .\MeuApp.exe --out .\gravado.json

# Limpar processos/pastas temporárias órfãs
win-gui-agent prune --max-age-hours 24
```

### 4. MCP (Antigravity & OpenCode)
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
