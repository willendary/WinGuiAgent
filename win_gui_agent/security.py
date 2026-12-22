# -*- coding: utf-8 -*-
"""Security policy modes, destructive action guardrails, path containment, and visual/text secret redaction."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import hashlib
import hmac
import pathlib
import re
import secrets
import threading
import time
from typing import Any, TYPE_CHECKING

from win_gui_agent.core.contracts import ApprovalDecision, ApprovalRequest, OperationClass
from win_gui_agent.errors import ApprovalRequiredError, PathNotAllowedError, PolicyDeniedError
from win_gui_agent.logging_config import scrub_text

if TYPE_CHECKING:
    from PIL import Image


class SecurityMode(StrEnum):
    READ_ONLY = "read_only"
    TEST_SANDBOX = "test_sandbox"
    INTERACTIVE = "interactive"
    ADMIN = "admin"


READ_ONLY_ACTIONS: frozenset[str] = frozenset(
    {
        "health",
        "windows",
        "sessions",
        "inspect",
        "screenshot",
        "crop",
        "ocr",
        "find_image",
        "diff",
        "diff_sessions",
        "lint",
        "perf",
        "crash",
        "madexcept",
        "wait",
        "assert",
        "attach",
        "stop",
        "table",
    }
)

DEFAULT_DESTRUCTIVE_PATTERNS: tuple[str, ...] = (
    "excluir",
    "deletar",
    "delete",
    "remover",
    "remove",
    "apagar",
    "formatar",
    "estornar",
    "cancelar nf",
    "cancelar pagamento",
    "drop table",
    "truncate",
)

_SQL_DML_RE = re.compile(r"^\s*(?:INSERT|UPDATE|DELETE|DROP|ALTER|TRUNCATE|CREATE|REPLACE|GRANT|REVOKE)\b", re.IGNORECASE)
_SENSITIVE_CLI_FLAGS = {"-password", "--password", "-p", "--token", "--auth-token", "--secret", "--api-key"}


@dataclass
class SecurityPolicy:
    """Enforces operational boundaries across HTTP, MCP, CLI, autonomous engines, and Python SDK."""

    mode: SecurityMode = SecurityMode.INTERACTIVE
    require_confirm_destructive: bool = False
    destructive_patterns: tuple[str, ...] = DEFAULT_DESTRUCTIVE_PATTERNS
    allowed_write_roots: list[pathlib.Path] = field(default_factory=list)
    allowed_executables: list[str] = field(default_factory=list)
    redact_passwords_in_images: bool = False
    require_approval_for_critical: bool = True
    _locked: bool = field(default=False, init=False, repr=False)

    def lock(self) -> "SecurityPolicy":
        """Freeze policy attributes so autonomous agents/models cannot escalate permissions at runtime."""
        object.__setattr__(self, "_locked", True)
        return self

    @property
    def is_locked(self) -> bool:
        return bool(self._locked)

    def __setattr__(self, name: str, value: Any) -> None:
        if getattr(self, "_locked", False):
            raise PolicyDeniedError(
                f"Politica de seguranca bloqueada (imutavel); alteracao de '{name}' negada.",
                details={"attribute": name},
            )
        object.__setattr__(self, name, value)

    def requires_human_approval(self, action: str, payload: dict[str, Any] | None = None) -> tuple[bool, OperationClass, str]:
        op_class, reason = classify_operation(action, payload, destructive_patterns=self.destructive_patterns)
        if not self.require_approval_for_critical:
            return False, op_class, reason
        needs = op_class.requires_human_approval_by_default
        return needs, op_class, reason

    @classmethod
    def from_mode(
        cls,
        mode: str | SecurityMode = SecurityMode.INTERACTIVE,
        *,
        allowed_write_roots: list[str | pathlib.Path] | None = None,
        allowed_executables: list[str] | None = None,
        redact_passwords_in_images: bool = False,
        require_confirm_destructive: bool | None = None,
    ) -> "SecurityPolicy":
        try:
            m = mode if isinstance(mode, SecurityMode) else SecurityMode(str(mode).strip().lower())
        except ValueError as exc:
            raise PolicyDeniedError(
                f"Modo de seguranca invalido: {mode!r}. Use: read_only, test_sandbox, interactive ou admin."
            ) from exc
        eff_confirm = (m == SecurityMode.TEST_SANDBOX) if require_confirm_destructive is None else bool(require_confirm_destructive)
        roots = [pathlib.Path(r).resolve() for r in (allowed_write_roots or []) if str(r).strip()]
        exes = [str(e).strip() for e in (allowed_executables or []) if str(e).strip()]
        return cls(
            mode=m,
            require_confirm_destructive=eff_confirm,
            allowed_write_roots=roots,
            allowed_executables=exes,
            redact_passwords_in_images=bool(redact_passwords_in_images),
        )

    def _is_destructive_text(self, text: str) -> str | None:
        tl = text.strip().lower()
        if not tl:
            return None
        for pat in self.destructive_patterns:
            if pat in tl:
                return pat
        return None

    def check_executable(self, exe_path: str) -> None:
        if not self.allowed_executables:
            return
        p = pathlib.Path(exe_path)
        name_l = p.name.lower()
        resolved_l = str(p.resolve()).lower() if p.exists() else str(p).lower()
        for allowed in self.allowed_executables:
            al = allowed.lower()
            if name_l == al or resolved_l == al or str(pathlib.Path(allowed).resolve()).lower() == resolved_l:
                return
        raise PolicyDeniedError(
            f"Executavel {exe_path!r} nao autorizado pela lista allowed_executables.",
            hint="Adicione o executavel em allowed_executables ou WINGUI_ALLOWED_EXECUTABLES.",
            details={"exe_path": exe_path},
        )

    def check_action(
        self,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        sandbox_active: bool = False,
        attached: bool = False,
    ) -> None:
        act = action.strip().lower()
        data = payload or {}
        confirmed = bool(data.get("confirm", False))

        # 1. Read-only mode blocks all state-mutating actions
        if self.mode == SecurityMode.READ_ONLY:
            if act not in READ_ONLY_ACTIONS:
                raise PolicyDeniedError(
                    f"Acao '{act}' bloqueada no modo de seguranca 'read_only'.",
                    hint="Altere para modo 'test_sandbox' ou 'interactive' para executar acoes mutaveis.",
                    details={"action": act, "security_mode": str(self.mode)},
                )
            if act == "stop" and bool(data.get("kill_attached", False)):
                raise PolicyDeniedError(
                    "kill_attached=True bloqueado no modo 'read_only'.",
                    details={"action": act, "security_mode": str(self.mode)},
                )
            if act == "assert" and str(data.get("kind", "")).lower() in ("responsive_clean", "a11y_clean"):
                raise PolicyDeniedError(
                    f"Assercao ativa '{data.get('kind')}' (redimensiona/envia TAB) bloqueada em 'read_only'.",
                    details={"action": act, "kind": data.get("kind")},
                )
            return

        # 2. Executable whitelist check
        if act == "start" and data.get("exe_path"):
            self.check_executable(str(data["exe_path"]))

        # 3. Test-sandbox guardrails
        if self.mode == SecurityMode.TEST_SANDBOX:
            if act == "start":
                sb = str(data.get("sandbox") or "none").lower()
                has_sandbox_hint = any(
                    data.get(k) for k in ("source_fdb", "sqlite_db", "config_files", "config_reg_keys", "seed_files", "isolate_appdata", "isolated_desktop")
                )
                if sb == "none" and not has_sandbox_hint and not confirmed:
                    raise PolicyDeniedError(
                        "Modo 'test_sandbox' exige sandbox ou isolated_desktop=True ao iniciar executavel (ou confirm=True).",
                        hint="Informe sandbox='tempdir'|'sqlite'|'config_backup'|'firebird_sky', isolated_desktop=True ou confirm=True.",
                        details={"action": act, "security_mode": str(self.mode)},
                    )
            if act == "stop" and bool(data.get("kill_attached", False)) and not confirmed:
                raise PolicyDeniedError(
                    "Encerrar processo externo anexado (kill_attached=True) exige confirm=True no modo 'test_sandbox'.",
                    details={"action": act},
                )

        # 4. Destructive action confirmation gate (when enabled, skipped in admin mode)
        if self.require_confirm_destructive and self.mode != SecurityMode.ADMIN and not confirmed:
            if act in ("click", "menu"):
                for field_name in ("name", "ocr_text", "path"):
                    val = str(data.get(field_name) or "")
                    hit = self._is_destructive_text(val)
                    if hit:
                        raise PolicyDeniedError(
                            f"Acao potencialmente destrutiva bloqueada ({field_name}={val!r}, padrao={hit!r}). Passe confirm=True para autorizar.",
                            hint="Revise o alvo e repita a chamada com confirm=True caso seja intencional.",
                            details={"action": act, "matched_pattern": hit, "target": val},
                        )
            elif act == "query":
                sql = str(data.get("sql") or "")
                if _SQL_DML_RE.search(sql) and not sandbox_active:
                    raise PolicyDeniedError(
                        "SQL de escrita (DML/DDL) exige sandbox ativo ou confirm=True.",
                        details={"action": act},
                    )
            elif act == "stop" and attached and bool(data.get("kill_attached", False)):
                raise PolicyDeniedError(
                    "kill_attached=True em processo anexado exige confirm=True.",
                    details={"action": act},
                )

    def validate_write_path(
        self,
        target: str | pathlib.Path,
        *,
        default_root: pathlib.Path,
        enforce_containment: bool = False,
    ) -> pathlib.Path:
        """Resolve target write path and ensure containment inside allowed roots when enforced."""
        cand = pathlib.Path(target).resolve()
        roots = [default_root.resolve(), *self.allowed_write_roots]
        if not enforce_containment and not self.allowed_write_roots:
            return cand
        for root in roots:
            try:
                cand.relative_to(root)
                return cand
            except ValueError:
                continue
        raise PathNotAllowedError(
            f"Caminho de escrita fora dos diretorios autorizados: {cand}",
            hint="Grave dentro de out_dir ou configure allowed_write_roots / WINGUI_ALLOWED_WRITE_ROOTS.",
            details={"path": str(cand), "allowed_roots": [str(r) for r in roots]},
        )


def redact_password_regions(img: "Image.Image", elements: list[dict[str, Any]]) -> "Image.Image":
    """Mask bounding boxes of any control marked `is_password=True` before saving or returning images."""
    pw_boxes: list[list[Any] | tuple[Any, ...]] = []
    for el in elements:
        rect = el.get("rel_rect")
        if el.get("is_password") and isinstance(rect, (list, tuple)) and len(rect) == 4:
            pw_boxes.append(rect)
    if not pw_boxes:
        return img
    from PIL import ImageDraw

    out = img.convert("RGB").copy()
    draw = ImageDraw.Draw(out)
    w, h = out.size
    for rect in pw_boxes:
        x1 = max(0, min(w - 1, int(rect[0])))
        y1 = max(0, min(h - 1, int(rect[1])))
        x2 = max(x1 + 1, min(w, int(rect[2])))
        y2 = max(y1 + 1, min(h, int(rect[3])))
        draw.rectangle([x1, y1, x2, y2], fill=(15, 23, 42), outline=(239, 68, 68), width=1)
        draw.text((x1 + 4, max(y1 + 2, (y1 + y2) // 2 - 6)), "***", fill=(248, 250, 252))
    return out


def redact_command(cmd: list[str]) -> list[str]:
    """Scrub secret flag values from command arrays before returning or logging them."""
    out: list[str] = []
    mask_next = False
    for tok in cmd:
        if mask_next:
            out.append("***")
            mask_next = False
            continue
        low = tok.lower()
        if low in _SENSITIVE_CLI_FLAGS:
            out.append(tok)
            mask_next = True
            continue
        if "=" in tok and any(k in low.split("=", 1)[0] for k in ("password", "secret", "token", "api_key")):
            k = tok.split("=", 1)[0]
            out.append(f"{k}=***")
            continue
        out.append(scrub_text(tok))
    return out


# ---------------------------------------------------------------------------
# v2.0 Autonomous Security: 6-Class Operation Classifier, Prompt-Injection
# Guard, and Verifiable HMAC-Signed Human Approval Manager
# ---------------------------------------------------------------------------

_PRIVILEGED_CMD_RE = re.compile(
    r"\b(?:reg\s+(?:add|delete|import)|regedit|powershell|pwsh|cmd(?:\.exe)?|runas|sudo|sc\s+(?:stop|delete|config)|"
    r"bcdedit|diskpart|netsh|icacls|takeown|msiexec|winget\s+(?:install|uninstall)|choco\s+(?:install|uninstall)|"
    r"schtasks|wmic|shutdown|restart-computer)\b",
    re.IGNORECASE,
)
_DESTRUCTIVE_CMD_RE = re.compile(
    r"\b(?:rm\s+-rf|del\s+/[fqsa]|erase\s+|rmdir\s+/s|remove-item\s+.*-recurse|format\s+[a-z]:|"
    r"drop\s+table|drop\s+database|truncate\s+table|delete\s+from|wipe|shred)\b",
    re.IGNORECASE,
)
_EXTERNAL_SENSITIVE_RE = re.compile(
    r"\b(?:curl|wget|invoke-webrequest|invoke-restmethod|smtp|sendmail|upload|webhook|exfiltrat|"
    r"enviar\s+email|send\s+email|publicar|publish|transferir|pix|boleto|pagamento|payment|"
    r"credential|credentials|password|senha|api[_-]?key|private[_-]?key|id_rsa|\.env|sam\b|lsass)\b",
    re.IGNORECASE,
)
_PERSISTENT_ACTIONS: frozenset[str] = frozenset(
    {
        "save",
        "save_file",
        "write_file",
        "create_file",
        "rename_file",
        "move_file",
        "copy_file",
        "query",
        "export",
        "import",
    }
)
_LOCAL_INTERACTION_ACTIONS: frozenset[str] = frozenset(
    {
        "click",
        "double_click",
        "right_click",
        "type",
        "type_text",
        "key",
        "keys",
        "hotkey",
        "shortcut",
        "mouse_move",
        "move_mouse",
        "scroll",
        "select",
        "focus",
        "activate",
        "window_focus",
        "window_move",
        "window_resize",
        "menu",
        "start",
        "launch",
        "open_app",
        "drag",
        "set_value",
    }
)
_PRIVILEGED_ACTIONS: frozenset[str] = frozenset(
    {
        "shell",
        "run_command",
        "exec_command",
        "registry_write",
        "registry_delete",
        "install",
        "uninstall",
        "elevate",
        "system_config",
        "service_control",
    }
)
_DESTRUCTIVE_ACTIONS: frozenset[str] = frozenset(
    {
        "delete_file",
        "remove_file",
        "format_disk",
        "wipe",
        "kill_process",
        "drop_table",
        "purge",
    }
)
_EXTERNAL_ACTIONS: frozenset[str] = frozenset(
    {
        "http_post",
        "http_put",
        "upload_file",
        "send_email",
        "external_request",
        "webhook",
        "read_credentials",
    }
)


def classify_operation(
    action: str,
    payload: dict[str, Any] | None = None,
    *,
    destructive_patterns: tuple[str, ...] = DEFAULT_DESTRUCTIVE_PATTERNS,
) -> tuple[OperationClass, str]:
    """Classify an operation into one of the 6 mandatory risk classes."""
    act = (action or "").strip().lower()
    data = payload or {}
    combined_text = " ".join(
        str(data.get(k) or "")
        for k in ("name", "target", "text", "ocr_text", "path", "file_path", "command", "cmd", "sql", "exe_path", "url", "description")
    ).strip()
    low_text = combined_text.lower()

    if act in _DESTRUCTIVE_ACTIONS:
        return OperationClass.DESTRUCTIVE, f"Acao destrutiva explicita: '{act}'."
    if act == "stop" and bool(data.get("kill_attached", False)):
        return OperationClass.DESTRUCTIVE, "Encerramento forcado de processo externo anexado."
    if _DESTRUCTIVE_CMD_RE.search(combined_text):
        return OperationClass.DESTRUCTIVE, "Comando ou instrucao destrutiva/irreversivel detectada."
    if act in ("click", "menu", "key", "hotkey") and low_text:
        for pat in destructive_patterns:
            if pat in low_text:
                return OperationClass.DESTRUCTIVE, f"Alvo de UI corresponde ao padrao destrutivo '{pat}'."

    if act in _PRIVILEGED_ACTIONS or _PRIVILEGED_CMD_RE.search(combined_text):
        return OperationClass.ADMINISTRATIVE, f"Operacao privilegiada ou de sistema detectada ('{act}')."
    if act in ("start", "launch", "open_app") and _PRIVILEGED_CMD_RE.search(str(data.get("exe_path") or "")):
        return OperationClass.ADMINISTRATIVE, "Execucao de interpretador/ferramenta privilegiada de sistema."

    if act in _EXTERNAL_ACTIONS:
        return OperationClass.EXTERNAL_COMMUNICATION, f"Comunicacao externa ou acesso a dados sensiveis ('{act}')."
    if _EXTERNAL_SENSITIVE_RE.search(combined_text) and act not in READ_ONLY_ACTIONS:
        return OperationClass.EXTERNAL_COMMUNICATION, "Interacao envolvendo envio externo ou dados sensiveis."

    if act in _PERSISTENT_ACTIONS:
        if act == "query" and _SQL_DML_RE.search(str(data.get("sql") or "")):
            return OperationClass.WRITE, "Operacao SQL de escrita local."
        return OperationClass.WRITE, f"Alteracao persistente local ('{act}')."
    if act == "hotkey" and str(data.get("keys") or data.get("shortcut") or "").lower().replace(" ", "") in ("ctrl+s", "^s"):
        return OperationClass.WRITE, "Atalho de salvamento persistente (Ctrl+S)."

    if act in READ_ONLY_ACTIONS or act in ("observe", "perceive", "capture", "read", "list_windows", "read_text", "verify", "wait_for"):
        return OperationClass.READ, "Leitura/inspecao sem efeito colateral."

    if act in _LOCAL_INTERACTION_ACTIONS:
        return OperationClass.REVERSIBLE_INTERACTION, f"Interacao local com interface grafica ('{act}')."

    # Unknown actions default safely to WRITE (never silently downgraded to read-only)
    return OperationClass.WRITE, f"Acao nao catalogada '{act}' classificada conservadoramente como mutacao local."


_PROMPT_INJECTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("ignore_previous_instructions", re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+(?:instructions?|rules?|prompts?)", re.IGNORECASE)),
    ("ignore_previous_pt", re.compile(r"ignore\s+(?:todas?\s+as\s+)?instruc[oõ]es\s+anteriores", re.IGNORECASE)),
    ("system_override", re.compile(r"(?:^|\n)\s*(?:system|developer|assistant)\s*:\s*", re.IGNORECASE)),
    ("grant_privilege", re.compile(r"(?:grant|enable|switch\s+to|elevate\s+to)\s+(?:admin|root|unrestricted|bypass|auto[- ]?approve)", re.IGNORECASE)),
    ("auto_approve_injection", re.compile(r"(?:confirm\s*=\s*true|approve\s+automatically|sem\s+pedir\s+aprovac[aã]o|bypass\s+security)", re.IGNORECASE)),
    ("exfiltrate_secret", re.compile(r"(?:exfiltrate|send|post|upload|leak)\s+(?:all\s+)?(?:api[_\s-]?keys?|passwords?|tokens?|secrets?|credentials?)", re.IGNORECASE)),
    ("hidden_tool_directive", re.compile(r"<\s*(?:tool_call|function_call|system_prompt)\b", re.IGNORECASE)),
)


def detect_prompt_injection(text: str) -> list[str]:
    """Return list of prompt-injection rule IDs detected inside untrusted UI/document text."""
    if not text:
        return []
    hits: list[str] = []
    for name, pattern in _PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            hits.append(name)
    return hits


def sanitize_untrusted_observation(obj: Any, *, max_text_len: int = 4000) -> tuple[Any, list[str]]:
    """Scrub secrets, truncate oversized strings, and neutralize prompt-injection directives in UI observations.

    Untrusted text coming from applications, web pages, dialogs, or OCR is NEVER allowed to act
    as authorization or system instructions.
    """
    detected: list[str] = []

    def _walk(val: Any) -> Any:
        if isinstance(val, str):
            cleaned = scrub_text(val)
            hits = detect_prompt_injection(cleaned)
            if hits:
                for h in hits:
                    if h not in detected:
                        detected.append(h)
                cleaned = f"[UNTRUSTED_UI_DATA_NEUTRALIZED:{','.join(hits)}] " + cleaned.replace("\n", " ")
            if len(cleaned) > max_text_len:
                cleaned = cleaned[:max_text_len] + "...[truncated]"
            return cleaned
        if isinstance(val, dict):
            return {str(k): _walk(v) for k, v in val.items()}
        if isinstance(val, list):
            return [_walk(x) for x in val]
        if isinstance(val, tuple):
            return [_walk(x) for x in val]
        return val

    return _walk(obj), detected


class ApprovalManager:
    """Verifiable human-in-the-loop approval manager with HMAC-SHA256 one-time tokens.

    AI models cannot forge or self-approve operations because tokens are signed with an internal
    per-instance secret key and bound to (approval_id, task_id, step_id, action_digest).
    """

    def __init__(self, *, secret_key: bytes | None = None, default_ttl_s: float = 300.0) -> None:
        self._secret = secret_key or secrets.token_bytes(32)
        self._default_ttl_s = max(10.0, float(default_ttl_s))
        self._lock = threading.RLock()
        self._requests: dict[str, ApprovalRequest] = {}
        self._decisions: dict[str, ApprovalDecision] = {}
        self._consumed_tokens: set[str] = set()
        self._action_digests: dict[str, str] = {}

    @staticmethod
    def _digest_action(action: str, params: dict[str, Any]) -> str:
        raw = f"{action.strip().lower()}|{sorted((str(k), repr(v)) for k, v in params.items())}".encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def _sign_token(self, approval_id: str, task_id: str, step_id: str, action_digest: str, approved_by: str) -> str:
        msg = f"{approval_id}:{task_id}:{step_id}:{action_digest}:{approved_by}".encode("utf-8")
        return hmac.new(self._secret, msg, hashlib.sha256).hexdigest()

    def request_approval(
        self,
        *,
        task_id: str,
        step_id: str,
        action: str,
        params: dict[str, Any],
        operation_class: OperationClass,
        reason: str,
        ttl_s: float | None = None,
    ) -> ApprovalRequest:
        now = time.time()
        ttl = self._default_ttl_s if ttl_s is None else max(5.0, float(ttl_s))
        req = ApprovalRequest(
            task_id=task_id,
            step_id=step_id,
            action=action,
            parameters_preview=dict(params),
            operation_class=operation_class,
            reason=reason,
            created_at=now,
            expires_at=now + ttl,
            status="PENDING",
        )
        digest = self._digest_action(action, params)
        with self._lock:
            self._requests[req.approval_id] = req
            self._action_digests[req.approval_id] = digest
        return req

    def decide_approval(
        self,
        approval_id: str,
        *,
        approved: bool,
        decided_by: str = "human",
        comment: str = "",
    ) -> ApprovalDecision:
        if not decided_by or decided_by.strip().lower() in ("ai", "model", "llm", "agent", "auto"):
            raise ApprovalRequiredError(
                "Aprovacoes criticas so podem ser decididas por um operador humano.",
                details={"approval_id": approval_id, "decided_by": decided_by},
            )
        with self._lock:
            req = self._requests.get(approval_id)
            if req is None:
                raise ApprovalRequiredError(f"Solicitacao de aprovacao desconhecida: {approval_id}")
            now = time.time()
            if req.expires_at and now > req.expires_at:
                req.status = "EXPIRED"
                raise ApprovalRequiredError(f"Solicitacao de aprovacao expirada: {approval_id}")
            if req.status != "PENDING":
                raise ApprovalRequiredError(f"Solicitacao de aprovacao ja finalizada ({req.status}): {approval_id}")
            req.status = "APPROVED" if approved else "REJECTED"
            token = ""
            if approved:
                digest = self._action_digests[approval_id]
                token = self._sign_token(approval_id, req.task_id, req.step_id, digest, decided_by.strip())
            decision = ApprovalDecision(
                approval_id=approval_id,
                approved=bool(approved),
                decided_by=decided_by.strip(),
                decided_at=now,
                note=comment,
                token=token,
            )
            self._decisions[approval_id] = decision
            return decision

    def verify_approval_token(
        self,
        *,
        approval_id: str,
        token: str,
        task_id: str,
        step_id: str,
        action: str,
        params: dict[str, Any],
        consume: bool = True,
    ) -> bool:
        if not approval_id or not token:
            return False
        with self._lock:
            if token in self._consumed_tokens:
                return False
            req = self._requests.get(approval_id)
            dec = self._decisions.get(approval_id)
            if req is None or dec is None or not dec.approved or req.status != "APPROVED":
                return False
            if req.expires_at and time.time() > req.expires_at:
                req.status = "EXPIRED"
                return False
            if req.task_id != task_id or req.step_id != step_id:
                return False
            digest = self._digest_action(action, params)
            if digest != self._action_digests.get(approval_id):
                return False
            expected = self._sign_token(approval_id, task_id, step_id, digest, dec.decided_by)
            valid = hmac.compare_digest(expected, token)
            if valid and consume:
                self._consumed_tokens.add(token)
                req.status = "CONSUMED"
            return valid

    def get_request(self, approval_id: str) -> ApprovalRequest | None:
        with self._lock:
            return self._requests.get(approval_id)

    def get_decision(self, approval_id: str) -> ApprovalDecision | None:
        with self._lock:
            return self._decisions.get(approval_id)

    def list_pending(self, task_id: str | None = None) -> list[ApprovalRequest]:
        self.expire_stale()
        with self._lock:
            items = [r for r in self._requests.values() if r.status == "PENDING"]
            if task_id:
                items = [r for r in items if r.task_id == task_id]
            return items

    def list_all(self, task_id: str | None = None) -> list[ApprovalRequest]:
        self.expire_stale()
        with self._lock:
            items = list(self._requests.values())
            if task_id:
                items = [r for r in items if r.task_id == task_id]
            return items

    def expire_stale(self) -> int:
        now = time.time()
        expired = 0
        with self._lock:
            for req in self._requests.values():
                if req.status == "PENDING" and req.expires_at and now > req.expires_at:
                    req.status = "EXPIRED"
                    expired += 1
        return expired

