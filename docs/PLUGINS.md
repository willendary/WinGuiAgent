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
