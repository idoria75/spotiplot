from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str
    public_url: str
    data_dir: Path
    # When set, every raw GET /me/player response is appended to a JSONL file here.
    # Useful for building test fixtures and for the Stage 3 spike.
    record_dir: Path | None = None
    # Default time zone for day/hour buckets when the client doesn't send one.
    timezone: str = "UTC"
    # Built frontend (frontend/dist). Unset: the copy packaged at spotiplot/static, if any.
    static_dir: Path | None = None
    # Fair shuffle feeds Spotify's queue while regular shuffle is on. SPOTIPLOT_FAIR_SHUFFLE=off
    # turns it off entirely (Spotify's own shuffle then works as usual).
    fair_shuffle: bool = True

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.public_url)

    @property
    def redirect_uri(self) -> str:
        return self.public_url.rstrip("/") + "/auth/callback"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "spotiplot.db"

    @property
    def token_path(self) -> Path:
        return self.data_dir / "tokens.json"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Settings:
        record_dir = env.get("SPOTIPLOT_RECORD_DIR", "").strip()
        return cls(
            client_id=env.get("SPOTIFY_CLIENT_ID", "").strip(),
            client_secret=env.get("SPOTIFY_CLIENT_SECRET", "").strip(),
            public_url=env.get("PUBLIC_URL", "").strip(),
            data_dir=Path(env.get("SPOTIPLOT_DATA_DIR", "./data")),
            record_dir=Path(record_dir) if record_dir else None,
            timezone=env.get("TZ", "").strip() or "UTC",
            static_dir=Path(static_dir)
            if (static_dir := env.get("SPOTIPLOT_STATIC_DIR"))
            else None,
            fair_shuffle=env.get("SPOTIPLOT_FAIR_SHUFFLE", "on").strip().lower()
            not in ("off", "0", "false", "no"),
        )
