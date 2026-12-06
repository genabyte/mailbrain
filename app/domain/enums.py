"""Enumeraciones estables del dominio.

Los valores ``str`` son la clave de catálogo i18n y el valor canónico
guardado en futuras bases de datos / respuestas de IA.
"""

from __future__ import annotations

from enum import StrEnum


class Category(StrEnum):
    COMERCIAL = "comercial"
    VENTAS = "ventas"
    PEDIDO = "pedido"
    FACTURA = "factura"
    INCIDENCIA = "incidencia"
    SOPORTE = "soporte-tecnico"
    PROVEEDOR = "proveedor"
    RRHH = "recursos-humanos"
    INFORMATIVO = "informativo"
    SPAM = "spam"
    OTROS = "otros"


class Priority(StrEnum):
    ALTA = "alta"
    MEDIA = "media"
    BAJA = "baja"


class AnalysisStatus(StrEnum):
    PENDING = "pending"
    ANALYZED = "analyzed"
    ERROR = "error"


class AIProviderKind(StrEnum):
    OLLAMA = "ollama"
    OPENAI = "openai"
    ANTHROPIC = "anthropic"
    MOCK = "mock"


class MailProviderKind(StrEnum):
    DEMO = "demo"
    IMAP = "imap"
    GRAPH = "graph"


class MailAuthMethod(StrEnum):
    """Métodos de autenticación de correo.

    ``OAUTH2`` existe solo como costura reservada (decisión 4): no se adquieren
    tokens XOAUTH2 en esta demo y cualquier uso devuelve ``OAUTH2_POSTPONED``
    antes de abrir una conexión IMAP.
    """

    PASSWORD = "password"
    APP_PASSWORD = "app_password"
    OAUTH2 = "oauth2"


class SyncStatus(StrEnum):
    """Estados previstos para ``sync_runs`` (Fase 4/5).

    ``INTERRUPTED`` permite recuperar ejecuciones huérfanas tras un reinicio:
    al arrancar, las filas en ``RUNNING`` sin latido se marcan como
    ``INTERRUPTED`` y se reanudan desde ``cursor_after``.
    """

    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
