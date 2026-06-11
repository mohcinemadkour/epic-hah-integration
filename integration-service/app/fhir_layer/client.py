"""Thin async FHIR R4 client.

Targets a local HAPI FHIR server in dev and Epic's per-site FHIR base URL in
production. Uses conditional create (If-None-Exist) so re-processing the same
patient is idempotent at the FHIR layer as well as the message layer.
"""
from __future__ import annotations

from typing import Any, Optional

import httpx

from app.config import get_settings
from app.fhir_layer.smart_auth import SmartBackendAuth


class FhirClient:
    def __init__(self, settings=None, use_epic_auth: bool = False):
        self.s = settings or get_settings()
        self.base = self.s.fhir_base_url.rstrip("/")
        self.use_epic_auth = use_epic_auth
        self._auth = SmartBackendAuth(self.s) if use_epic_auth else None

    async def _headers(self, http: httpx.AsyncClient) -> dict[str, str]:
        h = {"Content-Type": "application/fhir+json",
             "Accept": "application/fhir+json"}
        if self._auth:
            token = await self._auth.get_token(http)
            h["Authorization"] = f"Bearer {token}"
        return h

    async def conditional_create_patient(
        self, http: httpx.AsyncClient, patient_json: dict[str, Any],
        mrn_system: str, mrn: str,
    ) -> str:
        """Create a Patient only if one with this MRN does not exist.
        Returns the resource reference (Patient/{id})."""
        headers = await self._headers(http)
        headers["If-None-Exist"] = f"identifier={mrn_system}|{mrn}"
        resp = await http.post(f"{self.base}/Patient",
                               json=patient_json, headers=headers)
        resp.raise_for_status()
        # 200 => already existed (HAPI returns the match), 201 => created
        rid = resp.json().get("id")
        return f"Patient/{rid}"

    async def create(self, http: httpx.AsyncClient, resource_type: str,
                     body: dict[str, Any]) -> str:
        headers = await self._headers(http)
        resp = await http.post(f"{self.base}/{resource_type}",
                               json=body, headers=headers)
        resp.raise_for_status()
        return f"{resource_type}/{resp.json().get('id')}"

    async def read(self, http: httpx.AsyncClient, resource_type: str,
                   rid: str) -> Optional[dict[str, Any]]:
        headers = await self._headers(http)
        resp = await http.get(f"{self.base}/{resource_type}/{rid}",
                              headers=headers)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        return resp.json()

    async def search_patient_by_identifier(
        self, http: httpx.AsyncClient, system: str, mrn: str,
    ) -> Optional[str]:
        """Resolve a Patient reference by MRN. In production this hits Epic's
        FHIR endpoint to find the Epic patient id for an outbound write."""
        headers = await self._headers(http)
        resp = await http.get(f"{self.base}/Patient",
                              params={"identifier": f"{system}|{mrn}"},
                              headers=headers)
        resp.raise_for_status()
        bundle = resp.json()
        entries = bundle.get("entry") or []
        if not entries:
            return None
        return f"Patient/{entries[0]['resource']['id']}"
