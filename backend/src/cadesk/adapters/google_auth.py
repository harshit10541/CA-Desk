"""Access tokens for Google APIs from a service-account key file."""

from __future__ import annotations

import threading


class ServiceAccountTokens:
    def __init__(self, key_file: str, scopes: list[str]) -> None:
        self.key_file = key_file
        self.scopes = scopes
        self._creds = None
        self._lock = threading.Lock()

    def token(self) -> str:
        from google.auth.transport.requests import Request
        from google.oauth2 import service_account

        with self._lock:
            if self._creds is None:
                self._creds = service_account.Credentials.from_service_account_file(self.key_file, scopes=self.scopes)
            if not self._creds.valid:
                self._creds.refresh(Request())
            return self._creds.token
