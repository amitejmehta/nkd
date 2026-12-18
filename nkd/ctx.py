from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class BrowserConfig:
    profile: Path
    executable: str
    port: int


cwd = ContextVar[Path | None]("cwd", default=None)
browser = ContextVar[BrowserConfig]("browser")
