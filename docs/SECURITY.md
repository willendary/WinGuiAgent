# Guia de Segurança e Hardening — WinGuiAgent

Este guia detalha como operar o **WinGuiAgent** com segurança em estações de trabalho, agentes de IA autônomos e pipelines de CI/CD.

---

## 1. Modos de Segurança (`SecurityPolicy`)

Configure via `WINGUI_SECURITY_MODE`, arquivo `win-gui-agent.toml` ou `--security-mode` no `wga serve`:

| Modo | Leitura / Inspeção / OCR / Diff / Lint | Iniciar App / Interagir | Ações Destrutivas | Uso Recomendado |
| :--- | :---: | :---: | :---: | :--- |
| `read_only` | ✅ Permitido | ❌ Bloqueado (`POLICY_DENIED`) | ❌ Bloqueado | Agentes de auditoria, diagnóstico e observação em sistemas sensíveis. |
| `test_sandbox` | ✅ Permitido | ✅ Exige sandbox ou `isolated_desktop` | ⚠️ Exige `confirm=true` | Agentes autônomos de QA e CI/CD contra ambientes de teste. |
| `interactive` | ✅ Permitido | ✅ Permitido | Configurável | Uso local assistido pelo desenvolvedor (padrão). |
| `admin` | ✅ Permitido | ✅ Permitido | ✅ Permitido | Pipelines controlados em VMs descartáveis. |

### Exemplo em `win-gui-agent.toml`
```toml
[win_gui_agent]
host = "127.0.0.1"
port = 18765
security_mode = "test_sandbox"
redact_passwords_in_images = true
allowed_executables = ["MeuApp.exe", "notepad.exe"]
allowed_write_roots = ["D:/Projetos/MeuApp/baselines"]
max_sessions = 8
max_body_bytes = 2097152
```

---

## 2. Hardening do Servidor HTTP Local

```powershell
$env:WINGUI_AUTH_TOKEN = "substitua-por-token-aleatorio-forte"
wga serve --port 18765 --out-dir .\runs\seguro --security-mode test_sandbox --allowed-write-root .\baselines
```

Proteções ativas por padrão:
- **Anti-CSRF:** toda rota `POST` com corpo exige `Content-Type: application/json` e bloqueia cabeçalho `Origin` de outros domínios/portas (`403` / `415`).
- **Anti-DNS Rebinding:** em bind loopback (`127.0.0.1`), rejeita cabeçalhos `Host` externos (`403`).
- **Autenticação Bearer:** obrigatória com `--auth-token` / `WINGUI_AUTH_TOKEN` e gerada automaticamente caso `--host` não seja loopback.
- **Limite de Payload:** requisições acima de `max_body_bytes` (padrão 2 MB) retornam `413 PayloadTooLargeError`.
- **Contenção de Escrita:** `/approve-baseline`, `/export-scenario`, `/diff` e `/compare-builds` só gravam dentro de `out_dir` ou `allowed_write_roots` (`403 PathNotAllowedError`).
- **Sem Criação Fantasma de Sessões:** `GET ?session=foo` retorna `404` se a sessão não existir, evitando exaustão de threads STA.

---

## 3. Proteção de Senhas, Clipboard e Banco de Dados

- **Digitação:** sempre use `secret=true` (`--secret`); o valor é substituído por `***` em respostas, eventos e logs.
- **Gravação (`wga record`):** detecta campos de senha cross-process via `GetGUIThreadInfo` + `ES_PASSWORD` + UIA `IsPassword`, substituindo por `${SECRET_N}`.
- **Screenshots:** com `WINGUI_REDACT_PASSWORDS=1`, qualquer controle `is_password=True` recebe tarja opaca `***` antes da gravação em disco ou envio via MCP.
- **Firebird (`firebird_sky`):** a senha do `isql` é enviada via variável de ambiente `ISC_PASSWORD` (nunca exposta na linha de comando).
- **Logging Estruturado:** o `JsonLogFormatter` mascara automaticamente chaves sensíveis (`password`, `token`, `secret`, `api_key`, `authorization`) e padrões `Bearer ...`.
