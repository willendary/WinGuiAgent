# -*- coding: utf-8 -*-
"""Security policy modes, destructive action guardrails, path containment, and visual/text secret redaction."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
import pathlib
import re
from typing import Any

from PIL import Image, ImageDraw

from win_gui_agent.errors import PathNotAllowedError, PolicyDeniedError
from win_gui_agent.logging_config import scrub_text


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
    """Enforces operational boundaries across HTTP, MCP, CLI, and Python SDK."""

    mode: SecurityMode = SecurityMode.INTERACTIVE
    require_confirm_destructive: bool = False
    destructive_patterns: tuple[str, ...] = DEFAULT_DESTRUCTIVE_PATTERNS
    allowed_write_roots: list[pathlib.Path] = field(default_factory=list)
    allowed_executables: list[str] = field(default_factory=list)
    redact_passwords_in_images: bool = False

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


def redact_password_regions(img: Image.Image, elements: list[dict[str, Any]]) -> Image.Image:
    """Mask bounding boxes of any control marked `is_password=True` before saving or returning images."""
    pw_boxes: list[list[Any] | tuple[Any, ...]] = []
    for el in elements:
        rect = el.get("rel_rect")
        if el.get("is_password") and isinstance(rect, (list, tuple)) and len(rect) == 4:
            pw_boxes.append(rect)
    if not pw_boxes:
        return img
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
