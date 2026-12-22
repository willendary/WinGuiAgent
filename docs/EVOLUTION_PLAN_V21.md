# Análise Completa e Plano de Evolução — WinGuiAgent v2.1

Esta análise forense revisa o projeto atual ponta a ponta (base v1.0 + evolução autônoma v2.0), separando objetivamente **o que mudar**, **o que implementar** e **o que remover**, com evidências exatas em arquivos e linhas de código.

---

## 1. O Que Mudar (Correções de Bugs, Robustez e Consistência)

| # | Alvo | Evidência Atual | Mudança Planejada |
|---|---|---|---|
| **M1** | `win_gui_agent/agents/orchestrator.py:405` | `task.token_usage = self.provider_router.total_usage` atribui o acumulado **global** de todas as tarefas anteriores a cada tarefa individual. | Capturar baseline de tokens/custo no início da tarefa e registrar o **delta real** consumido por aquela tarefa. |
| **M2** | `win_gui_agent/studio_ui.py:1058` | `AuditLogger` emite `ts` como string ISO-8601 (`"2026-12-22T..."`) e `epoch` como float; a UI fazia `new Date(ev.ts * 1000)`, exibindo `Invalid Date` na coluna Hora. | Formatar usando `ev.epoch` (ms) com fallback seguro para `new Date(ev.ts)` e remover fallbacks legados obsoletos (`ev.level`, `ev.event`, `t.goal`). |
| **M3** | `win_gui_agent/client.py:16-21, 159-163` | Imports top-level de `daemon`, `compare_builds`, `recorder`, `runner` forçam `uiautomation` e `PIL` antes do parse de argumentos, impedindo `wga studio` e `wga agent` em ambientes sem dependências Windows; além disso `wga agent` não aceitava `--goal` nem `--json`. | Tornar os imports pesados lazy por subcomando, suportar `goal` posicional ou `--goal`, adicionar `--json` e `--workspace` mantendo 100% da interface CLI v1.0. |
| **M4** | `win_gui_agent/engines/reasoning.py` | Modo determinístico offline cobre Bloco de Notas, Calculadora, Exclusão e Comandos Privilegiados, mas não cobre fluxos multi-etapa no ERP Financeiro. | Expandir planejamento determinístico para suportar fluxos multi-etapa no ERP (ex.: abrir formulário de lançamento, preencher dados, salvar). |
| **M5** | `pyproject.toml` & `.github/workflows/ci.yml` | Falta entrypoint `win-gui-agent-studio` e cobertura `mypy` nos novos módulos `core/` e `mcp_autonomous.py`. | Adicionar script `win-gui-agent-studio` (preservando `version = "1.0.0"` e scripts legados) e expandir checagem `mypy` no CI. |

---

## 2. O Que Implementar (Lacunas Funcionais Reais)

| # | Funcionalidade | Justificativa Técnica |
|---|---|---|
| **I1** | **Despachante Real das 7 Ferramentas MCP Autônomas (`win_gui_agent/mcp_autonomous.py` + integração em `mcp_server.py`)** | `mcp_server.py:1206` listava as 7 `AUTONOMOUS_TOOLS` (`agent_plan`, `agent_run`, `agent_status`, `agent_approve`, `agent_cancel`, `memory_search`, `plugins_list`) quando `include_autonomous=true`, mas `_call_tool()` só conhecia as 37 ferramentas legadas e retornava `Unknown MCP tool`. Implementar `AutonomousMcpDispatcher` completo e integrá-lo em `McpServer._call_tool()` sem alterar o padrão `len(TOOLS) == 37`. |
| **I2** | **Avaliação Real de Pré-condições (`win_gui_agent/engines/execution.py`)** | `PlanStep.preconditions` e `ActionRecord.preconditions_met` existiam no contrato, mas não eram avaliados antes da ação. Implementar `_evaluate_preconditions()` real (`desktop_ready`, `window_open`, `element_available`, `document_has_content`) com evidências estruturadas. |
| **I3** | **Recarga Persistente do `AuditLogger` (`win_gui_agent/core/observability.py`)** | `AuditLogger` gravava JSONL em disco, mas reiniciava vazio em memória. Carregar automaticamente as últimas `max_memory_entries` válidas no `__init__` para manter histórico auditável entre reinícios. |
| **I4** | **Endpoints Operacionais e Controles Interativos no Studio (`studio_server.py` + `studio_ui.py`)** | Adicionar `/api/studio/events` (feed incremental do `EventBus`), `/api/studio/tasks/<id>/export` (exportação de relatório JSON), `/api/studio/monitor/inject-failure` (simulação controlada de diálogo inesperado no sandbox para demonstrar self-healing ao vivo), além de botão **Exportar JSON** no Gerenciador de Tarefas e **Simular Diálogo Inesperado** no Monitor Visual. |

---

## 3. O Que Remover (Limpeza Segura Sem Quebra de Compatibilidade)

- **Preservado integralmente**: nenhuma das 37 ferramentas MCP legadas, worker STA, backends Win32/UIA, sandboxes ou testes v1.0 será removida.
- **R1 — Blocos `except Exception: pass` silenciosos** em `win_gui_agent/agents/orchestrator.py:108, 161, 519`: substituir por logging estruturado de diagnóstico (regra #7).
- **R2 — Código de compatibilidade transitório morto em `studio_ui.py`**: remover checagens órfãs (`t.goal`, `ev.timestamp`, `ev.level`, `ev.event`) agora que todos os endpoints seguem exclusivamente `core/contracts.py`.
- **R3 — Teste incompleto/morto em `tests/test_ai_providers_and_context.py:115`**: `bad = OpenAICompatibleProvider(...)` não exercitava HTTP 500 real; substituir por asserção real contra endpoint `/error500` retornando `ProviderError(retryable=True)`.
- **R4 — Higiene de `.gitignore`**: garantir que `.playwright-cli/`, bancos temporários `*.sqlite3` locais e artefatos transitórios não poluam commits.

---

## 4. Plano de Execução Verificável

1. **Etapa 1**: Criar `win_gui_agent/mcp_autonomous.py` e conectá-lo a `win_gui_agent/mcp_server.py` mantendo `len(TOOLS) == 37` no padrão.
2. **Etapa 2**: Endurecer `core/observability.py` (recarga JSONL), `engines/execution.py` (pré-condições reais), `agents/orchestrator.py` (delta de tokens por tarefa + remoção de `except: pass` silenciosos) e `engines/reasoning.py` (fluxo ERP multi-etapa).
3. **Etapa 3**: Desacoplar imports lazy em `client.py`, adicionar `--goal`/`--json` em `wga agent`, atualizar `pyproject.toml`, `.gitignore` e `.github/workflows/ci.yml`.
4. **Etapa 4**: Atualizar `studio_server.py` (`/api/studio/events`, `/api/studio/tasks/<id>/export`, `/api/studio/monitor/inject-failure`) e `studio_ui.py` (correção de timestamp dos logs de auditoria, remoção de fallbacks mortos, botões Exportar JSON e Simular Diálogo Inesperado).
5. **Etapa 5**: Expandir testes unitários e de integração cobrindo todas as mudanças (despachante MCP autônomo, pré-condições, recarga de auditoria, delta de tokens, HTTP 500 real, CLI `agent`, novos endpoints do Studio) e verificar visualmente no Chromium na porta 3000.
