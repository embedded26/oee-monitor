"""Minimal JSON client for the demos. Standard library only."""

from __future__ import annotations

import json
import urllib.request
from typing import Any


class Api:
    def __init__(self, url: str, key: str) -> None:
        self.url = url.rstrip("/")
        self._key = key

    def call(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        request = urllib.request.Request(
            self.url + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json", "X-API-Key": self._key},
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)
