# Guia de Contribuição — WinGuiAgent

Obrigado pelo interesse em contribuir com o **WinGuiAgent**!

## Ambiente de Desenvolvimento

```powershell
git clone https://github.com/willendary/WinGuiAgent.git
cd WinGuiAgent
python -m pip install -e ".[gpu,dev]" --no-build-isolation
wga doctor
```

## Padrões de Engenharia

- **Python 3.11+** com type annotations (`from __future__ import annotations`).
- **Compatibilidade retroativa:** preserve assinaturas públicas, rotas HTTP, ferramentas MCP e formatos de cenário JSON existentes.
- **Erros padronizados:** lance subclasses de `WinGuiError` (`win_gui_agent/errors.py`) em vez de `RuntimeError` genérico.
- **Observabilidade limpa:** use `get_logger(...)` de `win_gui_agent/logging_config.py`; **nunca** escreva logs ou `print()` em `stdout` em caminhos chamados pelo servidor MCP stdio.
- **Segurança:** nunca armazene credenciais em código/exemplos/testes; respeite `SecurityPolicy` e contenção de caminhos.
- **Recursos Windows:** feche sempre handles Win32, threads STA (`controller.close()`), processos filhos e arquivos temporários.

## Qualidade e Testes Antes de Abrir PR

```powershell
# Verificação estática
ruff check win_gui_agent tests
mypy win_gui_agent/errors.py win_gui_agent/models.py win_gui_agent/config.py win_gui_agent/logging_config.py win_gui_agent/security.py

# Suíte completa (sem ResourceWarnings)
python -W default -m unittest discover -s tests -v
```

## Convenção de Commits

Utilize **Conventional Commits** em inglês ou português claro, referenciando a issue relacionada:
- `feat(mcp): add resources/read and prompts/get (Closes #11)`
- `fix(security): block cross-origin CSRF on POST routes (Closes #1)`
- `refactor(core): extract vision_ocr module (Closes #4)`
- `test(cli): cover all CLI subcommands and exit codes (Closes #8)`
- `docs(security): add threat model and hardening guide (Closes #10)`
