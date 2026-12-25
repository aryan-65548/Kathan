"""Settings, read from environment variables and the .env file."""

import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Settings:
    # repr=False keeps secrets out of logs and error messages.
    sarvam_api_key: str = field(default="", repr=False)
    app_passcode: str = field(default="", repr=False)
    session_secret: str = field(default="", repr=False)
    chat_model: str = "sarvam-105b-conversations"
    story_model: str = "sarvam-105b"
    translate_model: str = "mayura:v1"
    tts_speaker: str = ""
    redis_url: str = "redis://localhost:6379/0"
    data_dir: Path = PROJECT_ROOT / "data"
    spend_limit: float = 100.0


def read_env_file(path: Path) -> dict[str, str]:
    """Read NAME=value lines, skipping blank lines and comments."""
    if not path.is_file():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        values[name.strip()] = value.strip()
    return values


def load_settings(env_file: Path = PROJECT_ROOT / ".env") -> Settings:
    """Real environment variables win over .env. Blank values use the default."""
    values = {**read_env_file(env_file), **os.environ}
    chosen = {}
    for name in Settings.__dataclass_fields__:
        # Docker passes quotes on as they are, so they are removed for both sources.
        value = values.get(name.upper(), "").strip().strip("\"'")
        if value:
            chosen[name] = value

    if "data_dir" in chosen:
        # A relative path is taken from the project root.
        chosen["data_dir"] = PROJECT_ROOT / chosen["data_dir"]
    if "spend_limit" in chosen:
        try:
            chosen["spend_limit"] = float(chosen["spend_limit"])
        except ValueError:
            raise ValueError("SPEND_LIMIT must be a number") from None
        if not 0 <= chosen["spend_limit"] < float("inf"):
            raise ValueError("SPEND_LIMIT must be zero or more")
    return Settings(**chosen)
