from contextvars import ContextVar
from pathlib import Path
from typing import NamedTuple


class BrowserConfig(NamedTuple):
    profile: Path
    executable: str
    port: int


cwd = ContextVar[Path | None]("cwd", default=None)
browser = ContextVar[BrowserConfig]("browser")
