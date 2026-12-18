from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[2]
ENV_FILE = BACKEND_DIR / ".env"


class Settings(BaseSettings):
    app_name: str = "AGP Pricing Process API"
    app_env: str = "local"
    app_host: str = "0.0.0.0"
    app_port: int = 5000

    easy_auth_enabled: bool = True
    local_auth_enabled: bool = True
    local_auth_email: str = "miuser@agpglass.com"
    local_auth_name: str = "Usuario Local"

    # MSAL / Entra ID: la API valida el JWT Bearer emitido para su app registration.
    msal_auth_enabled: bool = False
    msal_tenant_id: str = ""
    msal_client_id: str = ""
    msal_required_scope: str = "access_as_user"
    # Mapeo app role de Entra -> rol interno (los app roles se asignan a grupos en Entra).
    msal_role_admin: str = "Pricing.Admin"
    msal_role_analyst: str = "Pricing.Analyst"
    msal_role_viewer: str = "Pricing.Viewer"

    sql_server: str = ""
    sql_database: str = ""
    sql_driver: str = "ODBC Driver 18 for SQL Server"
    sql_trusted_connection: bool = False
    sql_username: str | None = None
    sql_password: str | None = None
    # 'sql' = usuario/contrasena; 'msi' = Managed Identity de la web app (sin contrasena).
    # Con 'msi', sql_msi_client_id es el clientId de la identidad asignada por el usuario.
    sql_auth_mode: str = "sql"
    sql_msi_client_id: str = ""

    frontend_origins: str = (
        "http://localhost:5173,"
        "http://127.0.0.1:5173"
    )

    access_policy_enabled: bool = True
    # Admins de arranque (break-glass): siempre ADMIN aunque la tabla de usuarios falle o no los tenga.
    admin_users: str = ""
    # OBSOLETAS: los roles se administran en dbo.App_Finanzas_Pricing_Usuario. Se ignoran (warning al arrancar).
    analyst_users: str = ""
    viewer_users: str = ""
    # Dominios cuyos usuarios (no registrados en la tabla) entran como VIEWER. Nunca dan mas que VIEWER.
    default_viewer_domains: str = ""   # obsoleta (rol COMERCIAL): se ignora
    # Cache del rol leido de la tabla (se limita a 60 s como maximo; se invalida al modificar un usuario).
    role_cache_seconds: int = 60

    admin_groups: str = ""
    analyst_groups: str = ""
    viewer_groups: str = ""

    log_level: str = "INFO"
    audit_log_enabled: bool = True

    # Correo por Microsoft Graph (App Registration pricing-process-automation-mail, client secret).
    # Nombres GRAPH_* a proposito: NO usar AZURE_CLIENT_ID/AZURE_TENANT_ID/AZURE_CLIENT_SECRET,
    # que DefaultAzureCredential leeria y romperian la Managed Identity de SQL.
    graph_tenant_id: str = ""
    graph_client_id: str = ""
    graph_client_secret: SecretStr = SecretStr("")
    mail_sender: str = ""
    # Proceso en segundo plano: envia la bandeja de salida (dbo.App_Finanzas_Pricing_Correo) y
    # encola el resumen diario. Apagado por defecto (local y pruebas); en Azure MAIL_WORKER_ENABLED=true.
    mail_worker_enabled: bool = False
    mail_worker_interval_seconds: int = 60

    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    def get_frontend_origins(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.frontend_origins.split(",")
            if origin.strip()
        ]

    def get_admin_users(self) -> set[str]:
        return self._split_csv_to_set(self.admin_users)

    @staticmethod
    def _split_csv_to_set(value: str) -> set[str]:
        return {
            item.strip().lower()
            for item in value.split(",")
            if item.strip()
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()