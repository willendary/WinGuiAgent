# Auditoria Completa do Projeto — WinGuiAgent (Fase Zero)

> **Data da Auditoria:** 2026-12-22  
> **Versão Auditada:** `1.0.0` (`win_gui_agent/__init__.py`)  
> **Escopo:** Todos os 36 módulos em `win_gui_agent/`, 21 arquivos de teste em `tests/`, workflows CI/CD (`.github/workflows/ci.yml`, `release.yml`), configurações (`pyproject.toml`), exemplos (`examples/`) e documentação (`docs/`).

---

## 1. Resumo Executivo

O **WinGuiAgent v1.0.0** já é uma base sólida e madura para **automação determinística, testes visuais, auditoria de layout/acessibilidade e integração MCP** no Windows. Possui 37 ferramentas MCP, servidor HTTP endurecido com autenticação Bearer e anti-CSRF, 6 sandboxes (incluindo SQLite, TempDir, ConfigBackup, Firebird/Sky e Windows Sandbox), captura WGC Direct3D11 ocluída, OCR WinRT persistente, worker STA COM dedicado (`_UiWorkerThread`), linter visual sem baseline, auditoria responsiva/a11y e comparador A/B de builds.

Contudo, para evoluir para uma **plataforma profissional de automação autônoma orientada por IA**, faltam todas as camadas cognitivas e de governança autônoma: núcleo desacoplado de eventos/cancelamento, abstração multi-provedor de IA, engenharia de contexto, motor de raciocínio/planejamento estruturado, verificação independente baseada em evidências, recuperação controlada anti-loop, agentes especializados, memória persistente contextual com privacidade, sistema de plugins extensível com isolamento e interface Web Studio completa (Dashboard, Chat de Automação, Monitor Visual, Gerenciador de Tarefas e Configurações).

---

## 2. Inventário Detalhado por Estado

### 2.1 O que já funciona (evidenciado em código e testes)

| Subsistema | Evidência no Código | Cobertura de Testes |
| :--- | :--- | :--- |
| **Contratos de Erro Tipados** | `win_gui_agent/errors.py`: `ErrorCode`, `WinGuiError`, 15 subclasses, `serialize_error()` | `tests/test_errors_and_contracts.py` |
| **Contratos de Dados Base** | `win_gui_agent/models.py`: `SCHEMA_VERSION = "1.1"`, `WindowInfo`, `ElementInfo`, `PerfSample`, `AuditResult`, `HealthStatus` | `tests/test_errors_and_contracts.py` |
| **Configuração Hierárquica** | `win_gui_agent/config.py`: `AppProfile`, `WinGuiSettings.load()` (CLI > env `WINGUI_*` > TOML/JSON > defaults) | `tests/test_logging_and_config.py` (executado e aprovado em Linux) |
| **Logging Estruturado & Redação** | `win_gui_agent/logging_config.py`: `JsonLogFormatter`, `log_context()`, `scrub_secrets()`, `scrub_text()`, saída estrita em `stderr`/arquivo (nunca `stdout`) | `tests/test_logging_and_config.py` (executado e aprovado em Linux) |
| **Modelo STA & Multi-Sessão** | `win_gui_agent/daemon.py`: `_UiWorkerThread` (fila FIFO sob `auto.UIAutomationInitializerInThread()`), `GuiSessionController`, `SessionManager` | `tests/test_lifecycle_resources.py`, `tests/test_daemon_viewer_mcp.py` |
| **Captura Cascata & WGC D3D11** | `win_gui_agent/win32_backend.py` (`capture_window_image`), `win_gui_agent/capture_wgc.py` (`_WGC_WORKER_PS` + `TrueWgcCapture`) | `tests/test_capture_cascade.py`, `tests/test_grounding_and_win32.py` |
| **Grounding Win32 + UIA + OCR** | `win_gui_agent/grounding.py`: `collect_elements()`, `enrich_elements_with_ocr()`, `resolve_element()`, `click_grounded_self_healing()`, `_propagate_password_masks()` | `tests/test_grounding_and_win32.py` |
| **OCR WinRT Persistente** | `win_gui_agent/vision_ocr.py`: `_PersistentWinRtOcrWorker`, `_readline_with_timeout()`, cache LRU SHA-256 (32 entradas), `find_text_in_ocr()` | `tests/test_vision.py` |
| **Motor Visual & Diff Perceptual** | `win_gui_agent/vision.py`: `render_annotated_image()`, `compute_ssim()`, `_min_shifted_diff()`, `detect_dynamic_rects()`, FFT 2D multi-escala, `compute_state_delta()` | `tests/test_vision.py`, `tests/test_upgrades_v03.py` |
| **Linter Visual & Auditorias** | `win_gui_agent/linter.py` (`lint_window_layout` — 6 regras), `win_gui_agent/audits.py` (`run_responsive_audit`, `run_a11y_audit`) | `tests/test_v10_features.py` |
| **Asserções Declarativas (14 tipos)** | `win_gui_agent/assertions.py`: `evaluate_assertion()` (`no_crash`, `no_hang`, `perf_budget`, `window_exists`, `window_gone`, `control_*`, `text_visible`, `visual_match`, `template_match`, `layout_clean`, `responsive_clean`, `a11y_clean`) | `tests/test_v10_features.py`, `tests/test_upgrades_v03.py` |
| **Detecção de Crash, Hang & NTSTATUS** | `win_gui_agent/crash.py`: `decode_exit_code()`, `detect_hung_windows()`, `detect_crashes_in_windows()`, `register_crash_detector()`, `inspect_madexcept()` | `tests/test_crash_and_hang.py` |
| **Diagnósticos UIPI & PerfTracker** | `win_gui_agent/diagnostics.py`: `check_uipi_mismatch()`, `sample_process_metrics()`, `PerfTracker` (RAM, Private, GDI/USER handles, CPU, latência, leak warnings) | `tests/test_v10_features.py` |
| **Desktop Isolado & Job Objects** | `win_gui_agent/desktop.py`: `IsolatedDesktop` (`CreateDesktopW`/`SetThreadDesktop`/`CreateProcessW`), `WindowsJobObject` (`KILL_ON_JOB_CLOSE`) | `tests/test_virtual_and_sandbox.py`, `tests/test_lifecycle_resources.py` |
| **6 Sandboxes Plugáveis** | `win_gui_agent/sandboxes/`: `NoneSandbox`, `TempDirSandbox`, `SqliteSandbox`, `ConfigBackupSandbox`, `FirebirdSkySandbox`, `WindowsSandboxProvider`, `prune_orphans()` | `tests/test_sandboxes.py`, `tests/test_virtual_and_sandbox.py` |
| **Servidor HTTP Endurecido** | `win_gui_agent/http_server.py`: `create_http_server()`, Bearer auth (`hmac.compare_digest`), anti-CSRF (`Origin` + `Content-Type`), anti-DNS rebinding (`Host`), `max_body_bytes`, path containment | `tests/test_security_http.py` |
| **Política de Segurança Base** | `win_gui_agent/security.py`: `SecurityMode` (`read_only`, `test_sandbox`, `interactive`, `admin`), `SecurityPolicy.check_action()`, `validate_write_path()`, `redact_password_regions()`, `redact_command()` | `tests/test_security_policy.py` |
| **Servidor MCP (37 ferramentas)** | `win_gui_agent/mcp_server.py`: `TOOLS` (37), `MCP_PROMPTS` (4), Resources (`wga://sessions`, `wga://policy`, `wga://viewer`, `wga://session/{name}/{kind}`), `validate_tool_arguments()` | `tests/test_mcp_contracts.py`, `tests/test_daemon_viewer_mcp.py` |
| **Runner, Compare Builds, Recorder, PiP, Pytest** | `runner.py`, `compare_builds.py`, `recorder.py`, `live_pip.py`, `video.py`, `reporting.py`, `pytest_plugin.py`, `remote_session.py`, `doctor.py`, `client.py` | `tests/test_cli_client.py`, `tests/test_recorder.py`, `tests/test_doctor.py` |

### 2.2 O que funciona parcialmente

1. **Interface Gráfica Web (`win_gui_agent/viewer.py`):**
   - Possui apenas um visualizador ao vivo (`LIVE_HTML`, 645 linhas misturadas em string Python) com stream MJPEG, controle remoto básico (clique/texto), seletor de sessão e log de eventos.
   - **Lacunas:** Não possui Dashboard com métricas/estatísticas, Chat de Automação com planos estruturados e aprovação humana, inspetor de árvore de acessibilidade/confiança no Monitor Visual, Gerenciador de Tarefas com evidências/tentativas nem tela real de Configurações.
2. **Sistema de Plugins (`docs/PLUGINS.md`, `win_gui_agent/crash.py`, `win_gui_agent/sandboxes/__init__.py`):**
   - Extensibilidade limitada a funções manuais (`register_crash_detector`, herança manual de `SandboxProvider`).
   - **Lacunas:** Sem `PluginManager`, sem manifesto/versão/permissões/ciclo de vida, sem descoberta via `entry_points`, sem isolamento de plugins não confiáveis.
3. **Self-Healing (`win_gui_agent/grounding.py:click_grounded_self_healing`):**
   - Existe fallback de método de clique (UIA Pattern -> Win32 `PostMessageW` -> `BM_CLICK`) baseado em `visual_diff_ratio <= 0.0004`.
   - **Lacunas:** Não possui localização adaptativa multi-sinal com escore de confiança (UIA + nome aproximado + tipo + posição relativa + OCR + CV), nem verificação de evidências para ações além do clique, nem proteção contra modificação silenciosa de ações críticas.
4. **Portabilidade para Testes Cross-Platform / CI Linux:**
   - Em `.github/workflows/ci.yml`, `static-quality` roda em `ubuntu-latest`, mas testes unitários só rodam em `windows-latest`.
   - **Evidência real nesta auditoria:** Ao executar `python3 -m unittest` neste ambiente Linux (Python 3.11.2 stdlib), apenas 2 testes em `tests/test_logging_and_config.py` passaram; os demais falharam na importação por imports incondicionais no topo dos módulos (`import uiautomation as auto` em `daemon.py:17` e `grounding.py:8`, `from PIL import Image` em `security.py:11` e `mcp_server.py:15`, `ctypes.windll` em `win32_backend.py:18`, `diagnostics.py:11`, `desktop.py:13`, `import winreg` em `sandboxes/extra.py:11`).

### 2.3 O que está implementado, mas não integrado completamente

1. **Contratos `win_gui_agent/models.py`:** `WindowInfo`, `ElementInfo`, `ActionResult`, `AuditResult` estão definidos como `TypedDict`, porém `daemon.py`, `grounding.py` e `mcp_server.py` retornam `dict[str, Any]` não validados contra os contratos.
2. **`win_gui_agent/remote_session.py` (`RemoteSessionController`):** Implementado e integrado em `SessionManager`, porém não possui timeout configurável por ação nem propagação de tokens de cancelamento.
3. **MCP `validate_tool_arguments` (`mcp_server.py:721`):** Valida campos obrigatórios, tipos primitivos e `enum`, mas não valida itens de arrays/objetos aninhados, não possui filtragem contextual de ferramentas por tarefa e não aplica timeout/cancelamento explícito nem registro de auditoria estruturado por chamada.

### 2.4 Problemas Arquiteturais Identificados

1. **Monólito em `win_gui_agent/daemon.py` (2.203 linhas):** Concentra gerenciamento de threads STA, controle de processos, captura, cache de elementos, auto-wait, execução de todas as 30+ ações, auditoria, gravação e `SessionManager` em um único arquivo.
2. **Acoplamento forte a dependências Windows/Pillow no tempo de importação:** `security.py` exige `PIL` no import apenas para `redact_password_regions()`; `mcp_server.py` exige `PIL` e `daemon.py` no import, impedindo reutilização das definições de schema e políticas em ambientes headless/cross-platform.
3. **Ausência de cancelamento cooperativo em `_UiWorkerThread` (`daemon.py:100-150`):** `submit()` usa timeout fixo de 200s (`fut.result(timeout=200)`) sem suporte a cancelamento de tarefas longas ou orçamento de execução.
4. **Ausência de barramento de eventos (`EventBus`) e correlação de tarefas ponta a ponta:** `log_context` existe para HTTP/MCP, mas não existe conceito de `task_id` / `correlation_id` persistindo plano, agentes, tokens, custos, tentativas e evidências.

### 2.5 Riscos de Segurança Identificados

1. **Proteção insuficiente contra Prompt Injection de conteúdo da interface:** Textos capturados de janelas/OCR/tabelas vão diretamente para payloads retornados à IA sem marcação estrutural de dados não confiáveis nem sanitização/detecção de instruções maliciosas embarcadas na tela.
2. **Classificação de risco superficial (`security.py:48-61`):** `DEFAULT_DESTRUCTIVE_PATTERNS` faz busca simples por substring em `click`/`menu` e não classifica operações nas 6 classes obrigatórias (Leitura, Interação Reversível, Escrita, Destrutiva, Administrativa, Comunicação Externa), nem detecta comandos shell, edição de Registro Windows, envio de dados externos ou alterações de configuração do sistema.
3. **Aprovação humana via flag booleana simples (`confirm=True`):** Em `security.py:140`, qualquer chamador (inclusive um modelo de IA) pode simplesmente passar `confirm=True` na próxima chamada, violando o requisito de aprovação humana explícita e verificável.
4. **Falta de isolamento de plugins:** Sem execução em subProcesso para plugins não confiáveis, qualquer extensão carregada teria acesso total ao processo principal e tokens em memória.
5. **Exposição de segredos em UI/Logs:** Embora `logging_config.py` mascare chaves conhecidas, `viewer.py:186` persiste o token em `sessionStorage` e aceita token em querystring (`?token=`) para streams; é necessário garantir que chaves de API de provedores de IA nunca trafeguem nem fiquem expostas em respostas `GET` ou logs.

### 2.6 O que precisa ser otimizado

1. **Capturas redundantes:** Operações em sequência frequentemente re-capturam a tela e re-percorrem UIA mesmo sem mudanças visuais; o motor de percepção deve suportar cache TTL curto com invalidação explícita após ações mutáveis.
2. **Consumo de contexto em MCP e LLMs:** Enviar todas as 37+ ferramentas MCP e listas longas de elementos consome milhares de tokens desnecessariamente; é essencial enviar apenas ferramentas relevantes para a tarefa e observações sumarizadas.
3. **Telemetria de recursos do próprio agente:** `diagnostics.py` monitora apenas os PIDs do aplicativo alvo; falta monitoramento de CPU/RAM/threads do próprio WinGuiAgent para operação contínua estável.

### 2.7 O que está faltando para a visão completa (v2.0)

- **Core Engine:** `CoreEngine`, `EventBus`, `CancellationToken`, `ExecutionBudget`, `AuditLogger`, `TaskTracer`.
- **AI Provider Layer:** Abstração `AIProvider`, provedores reais (`OpenAICompatibleProvider`, `AnthropicProvider`, `GeminiProvider`, `OllamaProvider`, `NullAIProvider`), `ProviderRouter` (modelos independentes para planejamento/visão/execução/validação) e `ContextEngineer`.
- **Engines Especializados:** `PerceptionEngine`, `ReasoningEngine`, `ExecutionEngine`, `VerificationEngine` (`SUCCESS`/`PARTIAL`/`FAILED`/`UNKNOWN`), `RecoveryEngine`.
- **Agentes Especializados:** `OrchestratorAgent`, `VisionAgent`, `PlanningAgent`, `ExecutionAgent`, `ValidationAgent`, `RecoveryAgent`, `SecurityAgent`.
- **Memória Inteligente:** `SmartMemoryStore` (curto prazo + persistente SQLite por aplicação, busca por similaridade, validação de pré-condições, expiração TTL, redação de privacidade e exclusão pelo usuário).
- **Sistema de Plugins:** `PluginManager`, `PluginManifest`, permissões, ciclo de vida, isolamento de subProcesso e plugins nativos.
- **Evolução MCP:** `McpToolRegistry` com metadados de risco/categoria, seleção contextual por tarefa, timeout, cancelamento e auditoria, preservando 100% das 37 ferramentas existentes.
- **Interface Gráfica Profissional (Studio Web UI):** Dashboard, Chat de Automação, Monitor Visual, Gerenciador de Tarefas e Configurações totalmente funcionais.

---

## 3. Auditoria das 37 Ferramentas MCP Existentes

Todas as 37 ferramentas em `win_gui_agent/mcp_server.py` (`TOOLS`, linhas 35–679) foram auditadas:

- **Sessão & Ciclo de Vida (6):** `gui_start`, `gui_attach`, `gui_sessions`, `gui_stop`, `gui_prune`, `gui_export_scenario`
- **Percepção & Visão (7):** `gui_windows`, `gui_inspect`, `gui_screenshot`, `gui_crop`, `gui_ocr`, `gui_find_image`, `gui_read_table`
- **Interação (11):** `gui_click`, `gui_hover`, `gui_type`, `gui_key`, `gui_scroll`, `gui_drag`, `gui_window`, `gui_menu`, `gui_select_option`, `gui_set_checkbox`, `gui_file_dialog`
- **Sistema & Dados (2):** `gui_clipboard`, `gui_query`
- **Auditoria, Diff & Qualidade (9):** `gui_lint`, `gui_responsive_audit`, `gui_a11y_audit`, `gui_perf`, `gui_diff`, `gui_diff_sessions`, `gui_compare_builds`, `gui_approve_baseline`, `gui_crash_check`
- **Sincronização & Asserção (2):** `gui_wait`, `gui_assert`

### Constatações da Auditoria MCP
1. **Compatibilidade obrigatória:** `tests/test_mcp_contracts.py:160` e `.github/workflows/ci.yml:126` exigem exatamente `len(TOOLS) == 37` na listagem padrão. Portanto, todas as 37 ferramentas permanecem preservadas sem quebra.
2. **Parâmetros inconsistentes encontrados:**
   - `gui_click` e `gui_type` aceitam `timeout_s`, enquanto `gui_hover`, `gui_scroll`, `gui_drag` e `gui_menu` não expõem `timeout_s`.
   - `gui_diff` aceita `auto_mask_dynamic` e `ignore_rects`, mas `gui_diff_sessions` não os expõe.
   - `gui_click`, `gui_menu`, `gui_query`, `gui_stop` não declaram explicitamente `approval_token` ou `confirm` no `inputSchema` (mesmo sendo aceitos pela `SecurityPolicy`).
3. **Agrupamento lógico & seleção contextual:** As 37 ferramentas podem ser organizadas em 6 grupos semânticos (`session`, `perception`, `interaction`, `audit`, `data`, `verification`) para que o novo `McpToolRegistry` filtre e envie à IA apenas o subconjunto relevante para cada tarefa (reduzindo tokens e erros de escolha).
4. **Extensão segura:** Ferramentas autônomas (`agent_plan`, `agent_run`, `agent_status`, `agent_approve`, `agent_cancel`, `memory_search`, `plugins_list`) serão registradas no `McpToolRegistry` estendido sem alterar o contrato legado das 37 ferramentas padrão.
