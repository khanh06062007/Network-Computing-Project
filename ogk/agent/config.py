import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class AgentSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OGK_AGENT_", extra="ignore")

    data: Path = Path(os.environ.get("ProgramData", ".")) / "OGK"
    server_url: str = "http://localhost:8000"
    pubkey_path: Path | None = None
    ca_path: Path | None = None
    tz: str = "Asia/Ho_Chi_Minh"

    @property
    def pubkey(self) -> Path:
        return self.pubkey_path or self.data / "policy_signing.pub.pem"

    @property
    def ca(self) -> Path:
        return self.ca_path or self.data / "ca.pem"
