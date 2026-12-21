import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Config:
    data_dir: Path
    https: bool = False
    tz: str = "Asia/Jakarta"
    model_dir: Path = Path("/app/model")

    @property
    def db_path(self) -> Path:
        return self.data_dir / "atarashi.db"

    @property
    def trigger_path(self) -> Path:
        return self.data_dir / "trigger"

    @property
    def lock_path(self) -> Path:
        return self.data_dir / "worker.lock"

    @property
    def telegram_token_path(self) -> Path:
        return self.data_dir / "telegram-token"

    @property
    def openalex_key_path(self) -> Path:
        return self.data_dir / "openalex-key"

    @classmethod
    def from_env(cls) -> "Config":
        return cls(
            data_dir=Path(os.environ.get("ATARASHI_DATA", "data")),
            https=os.environ.get("ATARASHI_HTTPS") == "1",
            model_dir=Path(os.environ.get("ATARASHI_MODEL", "/app/model")),
            tz=os.environ.get("ATARASHI_TZ") or "Asia/Jakarta",
        )
