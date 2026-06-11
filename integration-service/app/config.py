"""Central configuration. All secrets come from the environment (12-factor),
never from source. In Azure these map to App Configuration + Key Vault refs."""
from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # --- Service ---
    service_name: str = "epic-hoh-integration"
    environment: str = "local"
    log_level: str = "INFO"

    # --- Datastore (Postgres in prod, sqlite for tests/local-fast) ---
    database_url: str = "postgresql+psycopg2://hoh:hoh@db:5432/hoh"

    # --- FHIR target (local HAPI for dev; Epic base URL is per-site in prod) ---
    fhir_base_url: str = "http://hapi-fhir:8080/fhir"

    # --- Epic SMART backend-services OAuth2 (client_credentials + JWT assertion) ---
    epic_token_url: str = "https://fhir.epic.com/interconnect-fhir-oauth/oauth2/token"
    epic_client_id: str = "CHANGE_ME"
    epic_jwks_private_key_path: str = "/secrets/epic_private_key.pem"
    epic_fhir_scopes: str = "system/Patient.read system/Observation.write"

    # --- Reliability ---
    max_retries: int = 5
    retry_base_delay_seconds: float = 2.0
    dedup_window_hours: int = 24


@lru_cache
def get_settings() -> Settings:
    return Settings()
