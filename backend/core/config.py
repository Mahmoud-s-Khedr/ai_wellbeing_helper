from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    PROJECT_NAME: str = "AI Wellbeing Helper API"
    GEMINI_API_KEY: str = ""  # Set via env for local dev if not using ADC
    GEMINI_LIVE_MODEL: str = "models/gemini-2.5-flash-native-audio-preview-12-2025"
    GEMINI_ANALYSIS_MODEL: str = "gemini-2.5-flash"
    GOOGLE_CLOUD_PROJECT: str = "test-project"
    CALM_CARD_BUCKET: str = "ai-wellbeing-helper-calm-cards"
    ALLOWED_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    DEPLOYMENT_MODE: str = "cloud"  # cloud|local
    AUTH_MODE: str = ""  # firebase|local_dev (derived from DEPLOYMENT_MODE if empty)
    DATA_BACKEND: str = ""  # firestore|sqlite (derived from DEPLOYMENT_MODE if empty)
    CALM_CARD_BACKEND: str = (
        ""  # gcs|local_file (derived from DEPLOYMENT_MODE if empty)
    )
    LOCAL_DB_PATH: str = "backend/data/local.db"
    LOCAL_CALM_CARD_DIR: str = "backend/data/calm_cards"
    LOCAL_USER_ID_DEFAULT: str = "local-user"
    SETUP_TIMEOUT_SECONDS: int = 15
    MAX_IMAGE_BYTES: int = 1_000_000
    CRISIS_QUOTA_COOLDOWN_SECONDS: int = 60
    GEMINI_LIVE_RECONNECT_ATTEMPTS: int = 2
    GEMINI_LIVE_RECONNECT_BACKOFF_MS: int = 750

    _BACKEND_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
    model_config = SettingsConfigDict(
        env_file=(str(_BACKEND_ENV_FILE), ".env"),
        env_file_encoding="utf-8",
    )

    @model_validator(mode="after")
    def apply_mode_defaults(self):
        deployment_mode = self.DEPLOYMENT_MODE.strip().lower()
        if deployment_mode not in {"cloud", "local"}:
            raise ValueError(
                "DEPLOYMENT_MODE must be one of: cloud, local "
                f"(received: {self.DEPLOYMENT_MODE})"
            )
        self.DEPLOYMENT_MODE = deployment_mode

        if not self.AUTH_MODE:
            self.AUTH_MODE = "local_dev" if deployment_mode == "local" else "firebase"
        self.AUTH_MODE = self.AUTH_MODE.strip().lower()
        if self.AUTH_MODE not in {"firebase", "local_dev"}:
            raise ValueError(
                "AUTH_MODE must be one of: firebase, local_dev "
                f"(received: {self.AUTH_MODE})"
            )

        if not self.DATA_BACKEND:
            self.DATA_BACKEND = "sqlite" if deployment_mode == "local" else "firestore"
        self.DATA_BACKEND = self.DATA_BACKEND.strip().lower()
        if self.DATA_BACKEND not in {"firestore", "sqlite"}:
            raise ValueError(
                "DATA_BACKEND must be one of: firestore, sqlite "
                f"(received: {self.DATA_BACKEND})"
            )

        if not self.CALM_CARD_BACKEND:
            self.CALM_CARD_BACKEND = (
                "local_file" if deployment_mode == "local" else "gcs"
            )
        self.CALM_CARD_BACKEND = self.CALM_CARD_BACKEND.strip().lower()
        if self.CALM_CARD_BACKEND not in {"gcs", "local_file"}:
            raise ValueError(
                "CALM_CARD_BACKEND must be one of: gcs, local_file "
                f"(received: {self.CALM_CARD_BACKEND})"
            )

        return self


settings = Settings()
