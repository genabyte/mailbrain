"""Configuración de logging: solo eventos técnicos, nunca secretos ni correo."""

from __future__ import annotations

import logging
import re

_BEARER = re.compile(r"(?i)(Bearer\s+)[^\s,;]+")
_API_KEY = re.compile(r"\b(?:sk|sk-proj)-[A-Za-z0-9_-]{4,}\b")
_TOKEN_FIELD = re.compile(
    r'(?i)("?(?:access_token|refresh_token|id_token|token_cache)"?\s*[:=]\s*"?)([^"\s,;}]+)'
)
_FORM_SECRET = re.compile(
    r'(?i)("?(?:api[_-]?key|password|passwd|secret|authorization|code_verifier|code|state)"?'
    r'\s*[:=]\s*"?)(?!Bearer\b)([^"\s,;&}]+)'
)
_QUERY_SECRET = re.compile(r"(?i)([?&](?:code|state|access_token|api_key|password)=)([^&#\s]+)")
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")
_EMAIL_BLOCK = re.compile(r"(?s)---BEGIN UNTRUSTED EMAIL---.*?---END UNTRUSTED EMAIL---")
_TEXT_PAYLOAD = re.compile(
    r'(?i)("?(?:prompt|response|completion|email_text|body_text|messages)"?\s*[:=]\s*'
    r'["\'])(.{0,400}?)(["\'])'
)


def redact(value: str) -> str:
    """Enmascara secretos, tokens y bloques de correo/prompt en un texto."""

    value = _EMAIL_BLOCK.sub("[EMAIL_REDACTED]", value)
    value = _TEXT_PAYLOAD.sub(r"\1[CONTENT_REDACTED]\3", value)
    value = _BEARER.sub(r"\1***", value)
    value = _TOKEN_FIELD.sub(r"\1***", value)
    value = _FORM_SECRET.sub(r"\1***", value)
    value = _QUERY_SECRET.sub(r"\1***", value)
    value = _JWT.sub("***", value)
    return _API_KEY.sub("sk-***", value)


class SecretRedactingFilter(logging.Filter):
    """Última línea de defensa: enmascara aunque un logger reciba secretos."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            # Se interpreta primero y se enmascara después para no romper `%s`.
            record.msg = redact(record.getMessage())
            record.args = ()
        else:
            record.msg = redact(str(record.msg))
        if record.exc_info:
            record.exc_info = None
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


class AccessLogRedactingFilter(logging.Filter):
    """Redacta solo la URL del access log sin destruir los 5 args del formatter."""

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 3:
            record.args = args[:2] + (redact(str(args[2])),) + args[3:]
        return True


def _attach(logger_name: str, filter_: logging.Filter) -> None:
    logger = logging.getLogger(logger_name)
    for handler in logger.handlers:
        if not any(isinstance(item, type(filter_)) for item in handler.filters):
            handler.addFilter(filter_)


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
    )
    redactor = SecretRedactingFilter()
    for handler in logging.getLogger().handlers:
        if not any(isinstance(item, SecretRedactingFilter) for item in handler.filters):
            handler.addFilter(redactor)

    # Uvicorn no propaga al root; hay que filtrar sus handlers explícitamente.
    _attach("uvicorn", redactor)
    _attach("uvicorn.error", redactor)
    _attach("uvicorn.access", AccessLogRedactingFilter())


__all__ = [
    "AccessLogRedactingFilter",
    "SecretRedactingFilter",
    "redact",
    "setup_logging",
]
