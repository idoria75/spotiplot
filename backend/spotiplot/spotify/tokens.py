from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)

# Spotify: refresh tokens expire six months after the user authorizes the app.
REFRESH_TOKEN_LIFETIME = timedelta(days=182)


@dataclass(frozen=True)
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: datetime
    authorized_at: datetime
    scope: str = ""

    @property
    def refresh_expires_at(self) -> datetime:
        return self.authorized_at + REFRESH_TOKEN_LIFETIME

    def to_json(self) -> dict:
        data = asdict(self)
        data["expires_at"] = self.expires_at.isoformat()
        data["authorized_at"] = self.authorized_at.isoformat()
        return data

    @classmethod
    def from_json(cls, data: dict) -> Tokens:
        return cls(
            access_token=data["access_token"],
            refresh_token=data["refresh_token"],
            expires_at=datetime.fromisoformat(data["expires_at"]),
            authorized_at=datetime.fromisoformat(data["authorized_at"]),
            scope=data.get("scope", ""),
        )


class TokenStore:
    """Tokens persisted as a 0600 JSON file in the data volume."""

    def __init__(self, path: Path):
        self.path = path
        self._tokens = self._load()

    def _load(self) -> Tokens | None:
        try:
            return Tokens.from_json(json.loads(self.path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            return None
        except (ValueError, KeyError, TypeError):
            log.warning("Ignoring unreadable token file %s; log in again", self.path)
            return None

    def get(self) -> Tokens | None:
        return self._tokens

    def save(self, tokens: Tokens) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(tokens.to_json(), f)
        os.replace(tmp, self.path)
        self._tokens = tokens

    def clear(self) -> None:
        self._tokens = None
        self.path.unlink(missing_ok=True)
