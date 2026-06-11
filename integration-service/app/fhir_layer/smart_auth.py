"""Epic SMART Backend Services authentication (system-to-system).

Epic backend apps authenticate with OAuth2 client_credentials using a signed
JWT client assertion (no client secret on the wire). Flow:
  1. Build a short-lived JWT signed with the app's RSA private key; the matching
     public key (JWKS) is registered with Epic via Connection Hub.
  2. POST it to the token endpoint as client_assertion.
  3. Receive a bearer access token (typically ~1 hour); cache until expiry.

Reference: https://fhir.epic.com -> "Backend OAuth 2.0".
"""
from __future__ import annotations

import time
import uuid

import httpx
import jwt

from app.config import get_settings


class SmartBackendAuth:
    def __init__(self, settings=None):
        self.s = settings or get_settings()
        self._token: str | None = None
        self._expires_at: float = 0.0

    def _build_assertion(self, private_key_pem: str) -> str:
        now = int(time.time())
        claims = {
            "iss": self.s.epic_client_id,
            "sub": self.s.epic_client_id,
            "aud": self.s.epic_token_url,
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 270,  # <= 5 min per Epic guidance
        }
        return jwt.encode(claims, private_key_pem, algorithm="RS384")

    async def get_token(self, http: httpx.AsyncClient) -> str:
        if self._token and time.time() < self._expires_at - 60:
            return self._token
        with open(self.s.epic_jwks_private_key_path) as fh:
            private_key_pem = fh.read()
        assertion = self._build_assertion(private_key_pem)
        resp = await http.post(
            self.s.epic_token_url,
            data={
                "grant_type": "client_credentials",
                "client_assertion_type":
                    "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                "client_assertion": assertion,
                "scope": self.s.epic_fhir_scopes,
            },
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        resp.raise_for_status()
        payload = resp.json()
        self._token = payload["access_token"]
        self._expires_at = time.time() + int(payload.get("expires_in", 3300))
        return self._token
