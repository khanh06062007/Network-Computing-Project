from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OGK_", env_file=".env", extra="ignore")

    db_url: str = "sqlite:///./ogk.db"
    jwt_secret: str = Field(min_length=32)
    signing_key_path: str = "certs/policy_signing.pem"
    cookie_secure: bool = True
    data_key: str | None = None  # base64 32 byte; không có thì dùng DPAPI (Windows)
