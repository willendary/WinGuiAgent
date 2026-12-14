# Changelog — WinGuiAgent

Todas as mudanças notáveis deste projeto seguem [Keep a Changelog](https://keepachangelog.com/pt-BR/1.1.0/) e [Semantic Versioning](https://semver.org/lang/pt-BR/).

## [Unreleased] — Fase 1 (Profissionalização do Núcleo)

### Segurança
- **Hardening HTTP (#1):** autenticação Bearer (`--auth-token` / `WINGUI_AUTH_TOKEN`), geração automática de token em bind não-loopback, proteção anti-CSRF (`Content-Type: application/json` + `Origin`), anti-DNS rebinding (`Host`), limite de payload (`413`), validação de JSON (`400`), contenção estrita de caminhos de escrita (`403`), cabeçalhos de segurança (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`) e rotas faltantes `GET /video/<arquivo>`, `POST /compare-builds` e `DELETE /sessions/<nome>`.
- **Modos de Segurança e Redação (#2):** `SecurityPolicy` (`read_only`, `test_sandbox`, `interactive`, `admin`), whitelist opcional de executáveis, confirmação para ações destrutivas, redação visual de controles `is_password` em screenshots (`WINGUI_REDACT_PASSWORDS=1`), mascaramento de argumentos sensíveis (`redact_command`), auditoria de clipboard, correção de detecção cross-process de campos de senha no `recorder.py` (`GetGUIThreadInfo` + UIA `IsPassword`) e passagem de `ISC_PASSWORD` por variável de ambiente no `FirebirdSkySandbox`.

### Arquitetura e Estabilidade
- **Ciclo de Vida de Recursos Windows (#3):** encerramento determinístico de `_UiWorkerThread` (`controller.close()` / context manager), limite e fechamento explícito de sessões no `SessionManager`, `WindowsJobObject` (`KILL_ON_JOB_CLOSE`), `WinDLL(..., use_last_error=True)` em `desktop.py` e timeouts de leitura com auto-recovery nos workers persistentes de OCR e WGC.
- **Modularização, Contratos e Erros (#4):** `win_gui_agent/errors.py` (`WinGuiError` + `ErrorCode` + `serialize_error`), `win_gui_agent/models.py` (contratos `TypedDict`), e extração modular retrocompatível de `http_server.py`, `vision_ocr.py` e `win32_menus.py`.
- **Observabilidade e Configuração (#5):** `win_gui_agent/logging_config.py` (JSON estruturado com `session_id`/`trace_id` e scrubbing de segredos, sempre fora do `stdout`) e `WinGuiSettings` em `config.py` (`CLI > env WINGUI_* > win-gui-agent.toml/json > defaults`).
- **Detector de Crashes e Travamentos (#6):** `WerFault.exe` escopado aos PIDs da sessão, `detect_hung_windows` (`IsHungAppWindow` + `SendMessageTimeoutW`), decodificação de `NTSTATUS` (`decode_exit_code`), consulta opcional ao Event Log (`Application` 1000/1001), registro extensível de detectores e asserção `no_hang`.

### MCP, DevOps, Testes e Documentação
- **Servidor MCP (#11):** validação automática contra `inputSchema`, erros tipados com `error_code`/`hint`, `resources/list` + `resources/read` + `resources/templates/list`, `prompts/list` + `prompts/get` (4 workflows de QA), fallback adaptativo JPEG quando imagem excede limite de bytes e bloqueio de criação implícita de sessões.
- **Diagnóstico e Empacotamento (#9):** comando `wga doctor [--json] [--fast]` e extras opcionais em `pyproject.toml` (`gpu`, `pdf`, `db`, `dev`, `all`).
- **CI/CD (#7):** workflows `.github/workflows/ci.yml` (ruff, mypy, bandit, matriz Python 3.11–3.13 Windows, build + smoke test de wheel, retenção de 7 dias) e `.github/workflows/release.yml`.
- **Testes (#8) e Documentação (#10):** expansão da suíte para mais de 80 testes automatizados + `SECURITY.md`, `CONTRIBUTING.md`, `docs/SECURITY.md`, `docs/AI_INTEGRATION.md`, `docs/PLUGINS.md` e novos exemplos de cenários.

---

## [1.0.0] — 2026-12-14
- Auto-Wait estilo Playwright, captura GPU/WGC Direct3D11 ocluída real, telemetria RAM/GDI/USER/CPU + diagnóstico UAC/UIPI, multi-sessão + comparador A/B de builds (`compare-builds`), auditoria responsiva + acessibilidade/Tab-Order, gravador v2 + Monitor Ao Vivo interativo + aprovação de baseline, vídeo GIF/MP4, JUnit XML, plugin `pytest11`, sandboxes `sqlite` e `config_backup`, `prune` e 37 ferramentas MCP.

## [0.3.0] — 2026-12-14
- Cliques self-healing, OCR WinRT persistente (~50ms) + fusão OCR no SoM, captura GPU/WGC, Desktop Isolado (`CreateDesktopW`), Visual Layout Linter, modo delta/enxuto no MCP + lupa `crop`, Diff perceptual (SSIM/anti-shift/auto-mask), FFT multi-escala com alpha mask, controles semânticos, gravador v1 e 29 ferramentas MCP.

## [0.2.0] — 2026-12-14
- Desacoplamento do legado `SkyGuiAgent` em plataforma genérica `WinGuiAgent` com arquitetura multi-sandbox (`none`, `tempdir`, `firebird_sky`), CLI global, daemon HTTP e servidor MCP inicial.
