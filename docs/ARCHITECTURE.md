# Arquitetura da Plataforma — WinGuiAgent v2.0

Este documento descreve a arquitetura completa do **WinGuiAgent**, preservando integralmente o motor Win32/UIA/WGC/MCP da v1.0 e adicionando as camadas modulares de Inteligência Artificial, Agentes Especializados, Memória Persistente, Segurança Avançada, Plugins Isolados e Studio Web UI.

---

## 1. Visão Geral das Camadas

```
┌──────────────────────────────────────────────────────────────────────────────────┐
│                        Camada de Entrada e Interfaces                            │
│  Studio Web UI (Dashboard, Chat, Monitor, Tarefas, Config)  ·  HTTP API REST     │
│  CLI (`wga` / `win-gui-agent`)  ·  MCP Server (37 tools + Registry Contextual)   │
│  Scenario Runner  ·  A/B Compare Builds  ·  Recorder v2  ·  Pytest Plugin        │
└──────────────────────────┬───────────────────────────────┬───────────────────────┘
                           │                               │
                           ▼                               ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                      Camada de Agentes Especializados                            │
│                        OrchestratorAgent (Coordenador)                           │
│  ┌─────────────┐ ┌──────────────┐ ┌──────────────┐ ┌───────────────┐            │
│  │ VisionAgent │ │ PlanningAgent│ │ SecurityAgent│ │ ExecutionAgent│            │
│  └─────────────┘ └──────────────┘ └──────────────┘ └───────────────┘            │
│  ┌──────────────────┐ ┌───────────────┐                                         │
│  │ ValidationAgent  │ │ RecoveryAgent │                                         │
│  └──────────────────┘ └───────────────┘                                         │
└──────────────────────────┬───────────────────────────────┬───────────────────────┘
                           │                               │
                           ▼                               ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                        Motores Cognitivos e Operacionais                         │
│  PerceptionEngine   ReasoningEngine   ExecutionEngine                            │
│  VerificationEngine (SUCCESS|PARTIAL|FAILED|UNKNOWN)   RecoveryEngine            │
│                                                                                  │
│  ┌──────────────────────────────┐   ┌─────────────────────────────────────────┐ │
│  │ AI Provider Layer & Context  │   │ Smart Memory Store (SQLite + Short-Term)│ │
│  │ OpenAI · Anthropic · Gemini  │   │ Contexto por App · Similaridade · TTL   │ │
│  │ Ollama · OpenAI-Compat · Null│   │ Validação de Pré-condição · Privacidade │ │
│  └──────────────────────────────┘   └─────────────────────────────────────────┘ │
└──────────────────────────┬───────────────────────────────┬───────────────────────┘
                           │                               │
                           ▼                               ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│                 Core Engine, Segurança, Observabilidade & Plugins                │
│  CoreEngine · EventBus · CancellationToken · ExecutionBudget · AuditLogger       │
│  SecurityPolicy (6 classes de risco) · ApprovalManager · PromptInjectionGuard    │
│  PluginManager (Manifesto · Permissões · Ciclo de Vida · Isolamento Subprocesso) │
└──────────────────────────┬───────────────────────────────────────────────────────┘
                           │
                           ▼
┌──────────────────────────────────────────────────────────────────────────────────┐
│           Fundação Windows v1.0 (Preservada 100% + STA COM Worker)               │
│  SessionManager -> GuiSessionController (_UiWorkerThread STA)                    │
│  win32_backend · capture_wgc (D3D11) · desktop (CreateDesktopW / JobObject)      │
│  grounding (UIA+Win32+OCR) · vision (SSIM/FFT) · vision_ocr · semantic           │
│  linter · audits · assertions · crash · diagnostics · sandboxes (6 tipos)        │
└──────────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Módulos da Plataforma v2.0

### 2.1 Core Engine (`win_gui_agent/core/`)
- **`contracts.py`**: Contratos tipados imutáveis/serializáveis (`OperationClass`, `VerificationStatus`, `TaskStatus`, `StepStatus`, `UIElement`, `UIStateSnapshot`, `PlanStep`, `TaskPlan`, `ActionRecord`, `Evidence`, `VerificationResult`, `RecoveryDecision`, `ApprovalRequest`, `ApprovalDecision`, `TaskExecutionRecord`).
- **`events.py`**: `EventBus` thread-safe com histórico limitado, propagação de `correlation_id` e isolamento de falhas entre subscribers.
- **`cancellation.py`**: `CancellationSource` / `CancellationToken` cooperativos + `ExecutionBudget` (limites de passos, retentativas, tempo total, tokens e custo estimado).
- **`observability.py`**: `AuditLogger` e `TaskTracer` com correlação por tarefa, contabilização de tokens/custos, redação automática de credenciais (`scrub_secrets`) e diagnóstico forense (`diagnose_task_failure`).
- **`engine.py`**: `CoreEngine` gerenciando inicialização, registro de componentes, monitor de recursos do processo (CPU, RAM, threads, handles) e encerramento limpo sem conhecer detalhes de provedores específicos de IA.

### 2.2 Segurança Avançada (`win_gui_agent/security.py`)
- **6 Classes de Operação (`OperationClass`)**: `read`, `reversible_interaction`, `write`, `destructive`, `administrative`, `external_communication`.
- **Aprovação Humana Verificável (`ApprovalManager`)**: Gera solicitações com ID único, expiração e assinatura HMAC-SHA256 verificável. Modelos de IA **não** conseguem forjar aprovações nem alterar sua própria política (`SecurityPolicy` imutável durante execução).
- **Proteção contra Prompt Injection (`detect_prompt_injection`, `sanitize_untrusted_observation`)**: Detecta e neutraliza tentativas de escalonamento de privilégios ou instruções embutidas em títulos de janela, OCR, documentos ou páginas Web.
- **Compatibilidade v1.0 preservada**: `SecurityMode` (`read_only`, `test_sandbox`, `interactive`, `admin`), `check_action()`, `validate_write_path()`, `redact_password_regions()` e `redact_command()` mantidos integralmente.

### 2.3 Camada de Provedores de IA & Engenharia de Contexto (`win_gui_agent/ai/`)
- **`providers.py`**: Interface abstrata `AIProvider` (`generate_text`, `generate_structured`, `analyze_image`, `call_with_tools`, `stream_text`) com implementações HTTP nativas (zero dependências obrigatórias):
  - `OpenAICompatibleProvider` (OpenAI, DeepSeek, Groq, vLLM, LM Studio, servidores locais compatíveis).
  - `AnthropicProvider` (Claude Messages API).
  - `GeminiProvider` (Google Gemini REST API com suporte a texto, JSON estruturado, visão multimodal e function calling).
  - `OllamaProvider` (modelos locais Ollama).
  - `NullAIProvider` (modo tradicional/offline sem IA configurada).
- **`ProviderRouter`**: Permite configurar modelos distintos ou compartilhados para `planning`, `vision`, `execution` e `validation`, com controle de timeout, contabilização de tokens e estimativa de custo.
- **`context.py` (`ContextEngineer`)**: Separa estritamente instruções de sistema de observações não confiáveis em envelopes JSON, resume histórico anterior, limita número de elementos e dimensões de imagens, mantendo compatibilidade com modelos pequenos e avançados.

### 2.4 Cinco Motores Especializados (`win_gui_agent/engines/`)
1. **`PerceptionEngine` (`perception.py`)**: Unifica UIA, Win32, OCR, CV e análise visual de IA; identifica controles, diálogos, tabelas e elementos desabilitados; executa localização adaptativa multi-sinal com escore de confiança (`locate_element_adaptive`) e detecção de mudanças visuais/estruturais.
2. **`ReasoningEngine` (`reasoning.py`)**: Gera `TaskPlan` estruturado e validável (objetivo, etapas, dependências sem ciclos, pré-condições, ações, resultados esperados, critérios de validação, riscos e necessidade de aprovação humana) usando IA quando configurada ou planejador determinístico local em modo offline.
3. **`ExecutionEngine` (`execution.py`)**: Executa ações reais sobre o `GuiBackendAdapter` (preservando `_UiWorkerThread` STA no Windows), validando pré-condições, timeout, cancelamento e autorização antes de cada ação e coletando evidências antes/depois.
4. **`VerificationEngine` (`verification.py`)**: Verifica resultados independentemente do executor usando evidências concretas (mudança de janela, conteúdo de campo, existência de arquivo em disco, diff visual, ausência de crash). Classifica rigorosamente em `SUCCESS`, `PARTIAL`, `FAILED` ou `UNKNOWN` — **nunca retorna `SUCCESS` sem evidências**.
5. **`RecoveryEngine` (`recovery.py`)**: Diagnostica causas de falha (foco perdido, elemento renomeado/movido, app lento, diálogo inesperado, timeout), reavalia o estado atual, verifica se a ação ainda faz sentido, evita repetições cegas (detecção de loop por assinatura de estado+ação) e propõe estratégias controladas dentro do limite de tentativas.

### 2.5 Sistema de Agentes Especializados (`win_gui_agent/agents/`)
Execução compartilhada e econômica em processo único sobre o mesmo `CoreEngine`:
- `OrchestratorAgent` (recebe solicitação, coordena ciclo completo, gerencia aprovações e cancelamento).
- `VisionAgent` (interpreta telas e elementos).
- `PlanningAgent` (constrói e refina planos considerando memória e limitações).
- `SecurityAgent` (avalia riscos de planos/ações e valida aprovações humanas).
- `ExecutionAgent` (executa apenas ações autorizadas).
- `ValidationAgent` (valida resultados de forma independente do executor).
- `RecoveryAgent` (analisa falhas e propõe recuperação controlada).

### 2.6 Memória Inteligente (`win_gui_agent/memory/store.py`)
- Memória de curto prazo (sessão/tarefa atual) + histórico persistente SQLite (`SmartMemoryStore`).
- Registra aplicações, assinaturas de janela, elementos, ações, resultados, erros, estratégias bem-sucedidas e estratégias falhas.
- Recuperação contextual por aplicação e similaridade textual, **com verificação obrigatória de pré-condições ambientais** antes de sugerir reutilização.
- Expiração TTL automática, redação automática de credenciais/senhas e métodos explícitos de exclusão pelo usuário (`delete_for_app`, `clear_all`).

### 2.7 Sistema de Plugins (`win_gui_agent/plugins/manager.py`)
- `PluginManifest` (`id`, `name`, `version`, `description`, `dependencies`, `permissions`, `trusted`), ciclo de vida padronizado (`on_load`, `on_enable`, `on_disable`, `on_unload`) e descoberta via `entry_points`.
- **Isolamento por Subprocesso (`IsolatedPluginRunner`)**: Plugins marcados como não confiáveis são executados em subprocesso isolado via JSON-over-stdio com timeout rígido, nunca executando código arbitrário no processo principal.
- Plugins nativos incluídos: `ExcelCsvPlugin`, `SqliteDatabasePlugin`, `BrowserUrlPlugin`, `OcrPatternPlugin`.

### 2.8 Evolução do MCP (`win_gui_agent/mcp_registry.py` + `mcp_server.py`)
- Preserva integralmente as **37 ferramentas MCP** originais (100% compatível com clientes existentes e testes de contrato).
- Adiciona catálogo enriquecido (`McpToolRegistry`) com categoria, `OperationClass`, timeout, filtro contextual por tarefa (`select_tools_for_task`), auditoria de execuções e ferramentas da plataforma autônoma.

### 2.9 Interface Gráfica Profissional (`win_gui_agent/studio_ui.py` + `studio_server.py`)
- Evolução da interface web servida diretamente pelo servidor HTTP endurecido do WinGuiAgent (preservando `/viewer` legado e servindo o **WinGuiAgent Studio** em `/studio` e `/`):
  - **Dashboard** (status do agente, sessões, apps detectados, tarefas, CPU/RAM/threads, provedor de IA, estatísticas).
  - **Chat de Automação** (instruções em linguagem natural, visualização estruturada do plano, aprovação/rejeição explícita de etapas críticas, cancelamento imediato, acompanhamento em tempo real).
  - **Monitor Visual** (visualização da janela, elemento selecionado, árvore de acessibilidade, elementos identificados com coordenadas e barra de confiança).
  - **Gerenciador de Tarefas** (histórico completo, etapas, status, duração, evidências, tentativas, erros e diagnóstico forense).
  - **Configurações** (provedores de IA, modelos por papel, chaves em memória/env, permissões/modo de segurança, plugins, OCR, limites de execução, memória e logs estruturados).

---

## 3. Fundação Windows v1.0 Preservada

Todos os mecanismos da v1.0 descritos anteriormente permanecem intactos:
- **STA COM (`_UiWorkerThread`)** em `win_gui_agent/daemon.py`
- **Desktop Isolado (`CreateDesktopW`) e Job Objects (`KILL_ON_JOB_CLOSE`)** em `win_gui_agent/desktop.py`
- **Captura GPU/WGC D3D11 ocluída** em `win_gui_agent/capture_wgc.py` e cascata em `win_gui_agent/win32_backend.py`
- **OCR WinRT Persistente (~50ms quente)** em `win_gui_agent/vision_ocr.py`
- **Diff Perceptual SSIM / Anti-Shift / FFT 2D** em `win_gui_agent/vision.py`
- **Linter Visual / Auditorias Responsiva & A11y** em `win_gui_agent/linter.py` e `win_gui_agent/audits.py`
- **6 Sandboxes Plugáveis** em `win_gui_agent/sandboxes/`
