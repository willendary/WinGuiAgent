# Guia de Extensibilidade e Plugins — WinGuiAgent

O **WinGuiAgent** expõe pontos de extensão limpos para adicionar novos sandboxes, detectores de crash e asserções sem alterar o fluxo principal.

---

## 1. Adicionando um Novo `SandboxProvider`

Herde de `SandboxProvider` em `win_gui_agent/sandboxes/base.py`:

```python
from win_gui_agent.sandboxes.base import SandboxProvider

class MeuSandbox(SandboxProvider):
    kind = "meu_sandbox"

    def prepare(self) -> dict:
        # Prepare arquivos temporários, banco descartável ou backup
        return {"kind": self.kind, "tmp_dir": str(self.tmp_dir)}

    def launch_env(self) -> dict[str, str]:
        return {"MEU_APP_ENV": "test"}

    def cleanup(self) -> dict:
        # Limpe 100% dos recursos criados em prepare()
        return {"kind": self.kind, "tmp_dir_exists": False}
```

Registre o provedor em `create_sandbox()` ([sandboxes/__init__.py](file:///D:/Dados/Projetos/WinGuiAgent/win_gui_agent/sandboxes/__init__.py)).

---

## 2. Registrando Detectores de Crash Customizados (`crash.py`)

Sem alterar o núcleo, registre detectores para frameworks específicos (ex.: BugSplat, Sentry/Crashpad, diálogos proprietários):

```python
from win_gui_agent.crash import register_crash_detector

def detect_bugsplat(windows, target_pids):
    return [
        {"detector": "bugsplat", "severity": "fatal", "hwnd": w["hwnd"], "title": w["title"]}
        for w in windows
        if "bugsplat" in w.get("title", "").lower()
    ]

register_crash_detector("bugsplat", detect_bugsplat)
```

---

## 3. Adicionando Novas Asserções

Em [assertions.py](file:///D:/Dados/Projetos/WinGuiAgent/win_gui_agent/assertions.py), adicione um bloco `if kind == "<minha_assercao>":` retornando o contrato padrão:

```python
return {
    "passed": bool(ok),
    "kind": kind,
    "message": "Descricao clara do resultado.",
    "details": {...},
}
```

E inclua o novo `kind` no `enum` de `gui_assert` em [mcp_server.py](file:///D:/Dados/Projetos/WinGuiAgent/win_gui_agent/mcp_server.py) para descoberta e validação automática por agentes de IA.

> **Roadmap (Fase 5 — Issue #34):** a descoberta dinâmica via `importlib.metadata.entry_points` (`win_gui_agent.backends`, `.sandboxes`, `.db_adapters`, `.assertions`, `.crash_detectors`) permitirá distribuir plugins em pacotes Python independentes.

---

## 4. Sistema Modular de Plugins v2.0 (`win_gui_agent/plugins/manager.py`)

A plataforma v2.0 introduz um gerenciador formal de plugins (`PluginManager`) com manifesto, controle explícito de permissões (`PluginPermission`), métricas de execução, ativação/desativação dinâmica e **isolamento obrigatório em subprocesso** para plugins não confiáveis.

### Plugins Integrados (Confiáveis)
1. **`excel_csv`**: leitura, inspeção e exportação segura de planilhas CSV/TSV com validação de raiz de diretório.
2. **`sqlite_db`**: inspeção somente leitura de bancos SQLite (`list_tables`, `query_readonly`) com bloqueio de DML/DDL (`DELETE`, `DROP`, `UPDATE`, `INSERT`).
3. **`browser_url`**: parsing e validação de URLs contra allowlist de domínios.
4. **`ocr_patterns`**: extração estruturada de entidades de texto OCR (e-mails, datas, valores BRL, documentos).

### Isolamento de Plugins Externos (`IsolatedPluginRunner`)
Plugins externos registrados via `register_untrusted_script(manifest, script_path)` nunca rodam in-process:
- Executam em subprocesso Python dedicado com comunicação JSON via `stdin`/`stdout`.
- Recebem ambiente mínimo sanitizado (variáveis sensíveis do host como `WINGUI_AI_API_KEY` são removidas).
- Aplicam timeout rígido configurável no manifesto (`manifest.timeout_s`).

