# Política de Segurança — WinGuiAgent

## Versões Suportadas

| Versão | Suporte de Segurança |
| :--- | :---: |
| `1.x` (`main`) | ✅ Suportada |
| `< 1.0` | ❌ Atualize para `1.x` |

## Modelo de Ameaças e Limites de Segurança

O **WinGuiAgent** automatiza interfaces gráficas Windows, lança executáveis, captura telas e manipula área de transferência — portanto deve ser operado como uma ferramenta privilegiada de automação local/QA:

1. **Bind HTTP Local e Proteção Anti-CSRF:**
   - Por padrão o daemon escuta apenas em `127.0.0.1`.
   - Requisições mutáveis (`POST`/`DELETE`) exigem `Content-Type: application/json`, rejeitam `Origin` externo (anti-CSRF) e rejeitam `Host` fora de loopback (anti-DNS rebinding).
   - Ao usar `--host` diferente de loopback, um token Bearer é exigido/gerado automaticamente. **Nunca exponha o daemon em rede externa sem TLS (reverse proxy) e `--auth-token` forte.**
2. **Modos de Segurança (`WINGUI_SECURITY_MODE` / `--security-mode`):**
   - `read_only`: permite apenas inspeção, captura, OCR, diff, lint, perf e crash check.
   - `test_sandbox`: exige sandbox/desktop isolado para `start` e exige `confirm=true` para ações destrutivas ou `kill_attached=true`.
   - `interactive` (padrão local): uso interativo em desenvolvimento com proteção HTTP e contenção de escrita.
   - `admin`: operações completas sem gate de confirmação interativa (uso estrito em pipelines controlados).
3. **Contenção de Escrita (Path Containment):**
   - Endpoints HTTP de gravação (`/approve-baseline`, `/export-scenario`, `/diff`, `/compare-builds`) restringem escritas ao `out_dir` e diretórios explicitamente autorizados via `--allowed-write-root` / `WINGUI_ALLOWED_WRITE_ROOTS`.
4. **Credenciais e Dados Sensíveis:**
   - Sempre passe `secret=true` (`--secret`) ao digitar senhas ou gravar no clipboard; jamais versione senhas em cenários JSON (use `${ENV_VAR}`).
   - Ative `WINGUI_REDACT_PASSWORDS=1` para mascarar visualmente controles `is_password` em screenshots.
5. **UAC / UIPI:**
   - O Windows impede que um processo padrão envie mensagens Win32/UIA para um aplicativo elevado como Administrador. O campo `uipi.uipi_blocked` sinaliza esse estado explicitamente.

## Reporte de Vulnerabilidades

Para reportar vulnerabilidades de segurança com responsabilidade, abra um **GitHub Security Advisory** privado em https://github.com/willendary/WinGuiAgent/security/advisories/new ou informe os detalhes mínimos de reprodução sem expor credenciais ou dados de terceiros.
