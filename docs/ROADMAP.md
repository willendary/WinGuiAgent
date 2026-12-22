# Roadmap de Evolução — WinGuiAgent v2.0

Plano priorizado em 8 fases incrementais, verificáveis e sem quebra de compatibilidade.

---

## Fase 1 — Auditoria e Consolidação
- [x] Auditoria completa de todos os 36 módulos, 21 suítes de testes, CI/CD e documentação (`docs/PROJECT_AUDIT.md`).
- [x] Mapeamento arquitetural v1.0 -> v2.0 (`docs/ARCHITECTURE.md`).
- [x] Catalogação de dívida técnica (`docs/TECHNICAL_DEBT.md`).
- [ ] Desacoplar imports Windows/Pillow opcionais em `security.py` e módulos centrais para permitir testes unitários cross-platform sem quebrar o Windows.

## Fase 2 — Núcleo Profissional & Segurança
- [ ] Contratos tipados da plataforma autônoma (`win_gui_agent/core/contracts.py`).
- [ ] `EventBus`, `CancellationToken`, `ExecutionBudget` (`events.py`, `cancellation.py`).
- [ ] `AuditLogger`, `TaskTracer` e diagnóstico forense de falhas (`observability.py`).
- [ ] `CoreEngine` com monitoramento de recursos do agente e ciclo de vida (`engine.py`).
- [ ] Evolução de `SecurityPolicy` com 6 `OperationClass`, proteção anti-Prompt Injection, `ApprovalManager` verificável por HMAC e imutabilidade contra auto-elevação pela IA.
- [ ] Configuração estendida em `config.py` para provedores de IA, modelos por papel, memória e limites.

## Fase 3 — Inteligência e Motores Especializados
- [ ] Abstração `AIProvider` + provedores HTTP nativos (OpenAI-compatible, Anthropic, Google Gemini, Ollama, `NullAIProvider`) + `ProviderRouter`.
- [ ] `ContextEngineer` para controle de contexto, resumo de histórico e isolamento de dados não confiáveis.
- [ ] `PerceptionEngine` com fusão multi-fonte e localização adaptativa com escores de confiança.
- [ ] `ReasoningEngine` com geração de `TaskPlan` estruturado, validação de grafo de dependências e fallback determinístico offline.
- [ ] `ExecutionEngine` respeitando STA, pré-condições, timeouts, cancelamento e segurança.
- [ ] `VerificationEngine` independente (`SUCCESS`, `PARTIAL`, `FAILED`, `UNKNOWN`) com exigência estrita de evidências.
- [ ] `RecoveryEngine` com análise de falhas, detecção de loops e estratégias controladas.

## Fase 4 — Sistema de Agentes Especializados
- [ ] `BaseAgent` compartilhado e econômico.
- [ ] `VisionAgent`, `PlanningAgent`, `SecurityAgent`, `ExecutionAgent`, `ValidationAgent`, `RecoveryAgent`.
- [ ] `OrchestratorAgent` coordenando planejamento, aprovação humana, execução, validação, recuperação, memória e cancelamento.

## Fase 5 — Memória Inteligente e Self-Healing
- [ ] `SmartMemoryStore` (curto prazo + SQLite persistente por aplicação).
- [ ] Recuperação por similaridade com verificação obrigatória de pré-condições ambientais.
- [ ] Expiração TTL, redação de privacidade e exclusão controlada pelo usuário.
- [ ] Localização adaptativa multi-sinal e self-healing seguro (nunca modifica ações críticas sem autorização).

## Fase 6 — Extensibilidade e Evolução MCP
- [ ] `PluginManager` com manifestos, permissões, ciclo de vida, descoberta via `entry_points` e isolamento por subprocesso para plugins não confiáveis.
- [ ] Plugins nativos reais (`ExcelCsvPlugin`, `SqliteDatabasePlugin`, `BrowserUrlPlugin`, `OcrPatternPlugin`).
- [ ] `McpToolRegistry` com metadados das 37 ferramentas preservadas, seleção contextual por tarefa, timeout, cancelamento, auditoria e ferramentas autônomas.

## Fase 7 — Interface Gráfica Profissional (Studio Web UI)
- [ ] WinGuiAgent Studio modular (`studio_ui.py`, `studio_server.py`) integrado ao servidor HTTP endurecido.
- [ ] 5 módulos reais e interativos: Dashboard, Chat de Automação, Monitor Visual, Gerenciador de Tarefas e Configurações.
- [ ] Verificação visual e funcional em navegador real (Chromium via `playwright-cli`).

## Fase 8 — Validação Final e Qualidade
- [ ] Suíte abrangente de testes unitários, integração, falhas, segurança, plugins, memória, MCP e Studio HTTP API.
- [ ] Cenários reproduzíveis de demonstração (com IA e sem IA / tradicional).
- [ ] Revisão final de segurança, documentação, progresso (`docs/IMPLEMENTATION_PROGRESS.md`) e compatibilidade CI.
