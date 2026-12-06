"""Configuración central de MailBrain."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Valores leídos desde variables de entorno con prefijo ``MAILBRAIN_``.

    El límite de cuota y el resto de parámetros se guardan en ``app_settings``;
    el consumo real se persiste en SQLite desde la Fase 6.
    """

    app_name: str = "MailBrain"
    app_version: str = "1.0.0-demo"
    host: str = "127.0.0.1"
    port: int = 8000
    ui_locale: str = "es"
    database_url: str = "sqlite:///./mailbrain.db"
    monthly_quota: int = 100
    mocked_quota_used: int = 75
    db_echo: bool = False
    allowed_hosts: str = "127.0.0.1,localhost,testserver,::1"
    run_migrations: bool = True
    # Cold-start de un modelo local puede tardar más de un minuto en equipos
    # modestos; 180 s evita timeouts al analizar sin recurrir a servicios cloud.
    ollama_timeout_s: float = 180.0
    # Tiempo que Ollama conserva el modelo cargado entre peticiones.
    ollama_keep_alive: str = "30m"

    @property
    def allowed_hosts_list(self) -> list[str]:
        """Hosts aceptados por el middleware, separados por comas en ``.env``."""

        return [host.strip() for host in self.allowed_hosts.split(",") if host.strip()]

    # Microsoft Graph (Fase 5): Public Client multi-tenant, sin client secret.
    graph_client_id: str = ""
    graph_authority: str = "https://login.microsoftonline.com/organizations/v2.0"
    graph_redirect_uri: str = "http://localhost:8000/auth/graph/callback"

    model_config = SettingsConfigDict(
        env_prefix="MAILBRAIN_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
