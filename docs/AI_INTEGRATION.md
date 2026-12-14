# Guia de Integração com Agentes de IA & MCP — WinGuiAgent

O **WinGuiAgent** foi projetado para operar em parceria com modelos multimodais e agentes autônomos (Antigravity, OpenCode, Claude Code, Cursor) via **Model Context Protocol (MCP)**.

---

## 1. Arquitetura Recomendada para Agentes (Loop Econômico de Tokens)

1. **Verifique políticas e recursos antes de agir:**
   - Leia `wga://policy` e `wga://sessions` via `resources/read` (zero custo de side-effect).
2. **Inicie com isolamento e Auto-Wait:**
   - `gui_start(exe_path=..., sandbox="tempdir"|"sqlite"|"config_backup", auto_wait_s=5.0, ocr_enrich=true)`
   - Verifique `uipi.uipi_blocked` no retorno: se `true`, avise o usuário que o app está elevado como Administrador.
3. **Inspecione em modo enxuto + delta:**
   - `gui_inspect(lean=true, delta=true, ocr_enrich=true, max_image_width=1280)` envia apenas `elements_compact`, o delta `added/removed/changed` desde o passo anterior e a imagem redimensionada (com compressão adaptativa JPEG caso ultrapasse o teto de bytes).
   - Quando um detalhe for pequeno (texto miúdo, célula de grid, ícone), use `gui_crop(ref=..., zoom=2.0, run_ocr=true)` em vez de pedir resoluções 4K da tela inteira.
4. **Interaja com verificações automáticas:**
   - Prefira seletores estáveis nesta ordem: `automation_id` → `name` → `ref` → `ocr_text` → `image` → `(x, y)`.
   - Observe `visual_changed` e `healed` no retorno de `gui_click`.
5. **Trate erros estruturados (`error_code`):**
   - `ELEMENT_NOT_FOUND` (`retryable: true`): re-inspecione com `ocr_enrich=true` ou aumente `timeout_s`.
   - `UIPI_BLOCKED` (`retryable: false`): informe o usuário; não tente burlar UAC.
   - `POLICY_DENIED` (`retryable: false`): ação bloqueada pelo modo `read_only` ou ação destrutiva exigindo confirmação humana (`confirm=true`).
   - `PROCESS_NOT_RUNNING`: chame `gui_crash_check()` e verifique `details.exit_info` (NTSTATUS).
6. **Finalize sempre com `gui_stop()`:** garante encerramento da árvore de processos, Job Object, desktop isolado e sandbox.

---

## 2. MCP Resources Disponíveis

| URI | Conteúdo |
| :--- | :--- |
| `wga://sessions` | Mapa de todas as sessões ativas e seus status de saúde. |
| `wga://policy` | Política de segurança ativa (`mode`, guardrails, redação). |
| `wga://session/{name}/health` | Estado, PID, UIPI, modo de segurança e última amostra de perf da sessão. |
| `wga://session/{name}/events` | Histórico de eventos, screenshots e resultados de asserções. |
| `wga://session/{name}/perf` | Resumo completo de RAM, Private MB, GDI/USER handles, CPU e alertas de leak. |

---

## 3. MCP Prompts Prontos

| Prompt | Argumentos | Finalidade |
| :--- | :--- | :--- |
| `audit-screen` | `session`, `app_hint` | Executa auditoria completa (SoM+OCR, Layout Linter, A11y/Tab-Order, Responsivo e Perf). |
| `investigate-failure` | `session`, `symptom` | Fluxo forense para diagnosticar crash, UIPI, elemento ausente ou regressão visual. |
| `compare-builds` | `old_exe`, `new_exe`, `scenario` | Comparação A/B de duas versões e triagem de regressões visuais/RAM/GDI. |
| `exploratory-qa` | `exe_path`, `sandbox` | Sessão segura de QA exploratório em sandbox sem ações destrutivas. |
