"""Secret redaction applied to every log line, terminal chunk and tool result before it is shown or saved."""
from __future__ import annotations

import os
import re

_PATTERNS = [
    re.compile(r"\b(sk|rk|pk)-[A-Za-z0-9_\-]{16,}"),                 # sk-... style API keys
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),                     # GitHub tokens
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{20,}"),                            # Hugging Face
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),                  # Slack
    re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),                      # AWS access key id
    re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"),                        # Google API key
    re.compile(r"\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}"),  # JWT
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]
_KV = re.compile(r"(?i)\b([A-Z0-9_]*(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|auth)[A-Z0-9_]*)(\s*[=:]\s*)(['\"]?)([^\s'\"]{4,})(\3)")
_BEARER = re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{12,}")
_URL_CRED = re.compile(r"(?i)(\b[a-z][a-z0-9+.\-]*://)([^/\s:@]+):([^/\s@]+)@")

_SECRET_ENV = re.compile(r"(?i)(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL)")


def _env_values() -> list[str]:
    return sorted({v for k, v in os.environ.items() if _SECRET_ENV.search(k) and len(v) >= 8}, key=len, reverse=True)


def redact(text: str) -> str:
    if not text:
        return text
    for v in _env_values():
        text = text.replace(v, "[REDACTED]")
    for p in _PATTERNS:
        text = p.sub("[REDACTED]", text)
    text = _BEARER.sub(lambda m: f"{m.group(1)} [REDACTED]", text)
    text = _KV.sub(lambda m: m.group(0) if m.group(4).startswith("[REDACTED") or m.group(4).lower() in ("bearer", "basic")
                   else f"{m.group(1)}{m.group(2)}{m.group(3)}[REDACTED]{m.group(5)}", text)
    text = _URL_CRED.sub(lambda m: f"{m.group(1)}{m.group(2)}:[REDACTED]@", text)
    return text


def redact_obj(obj):
    if isinstance(obj, str):
        return redact(obj)
    if isinstance(obj, dict):
        return {k: redact_obj(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [redact_obj(v) for v in obj]
    return obj
