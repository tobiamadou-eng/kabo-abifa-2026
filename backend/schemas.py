"""Modèles Pydantic stricts conformes à Notes/CONTRAT_API_WS.md (V1.1)."""

from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator


class RejoindrePoolRequest(BaseModel):
    client_nom: str = Field(..., min_length=2, max_length=100)
    client_telephone: str = Field(..., min_length=6, max_length=30)
    moyen_paiement: Literal["MTN_MOMO", "MOOV_FLOOZ", "CELTIIS_CASH"] = "MTN_MOMO"

    @field_validator("client_nom", "client_telephone")
    @classmethod
    def strip_non_empty(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Ce champ ne peut pas être vide.")
        return cleaned


class DemarrerTourneeRequest(BaseModel):
    photo_controle_prise_en_charge: str = Field(
        default="mock-ok-depot-kpota", min_length=2, max_length=250000
    )


class ScanRetraitRequest(BaseModel):
    relais_id: str = Field(..., min_length=2, max_length=36)
    qr_token_hash: Optional[str] = Field(default=None, max_length=128)
    code_secret_secours: Optional[str] = Field(default=None, max_length=12)

    @field_validator("qr_token_hash", "code_secret_secours")
    @classmethod
    def normalize_optional(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        return cleaned or None


class SignalerLitigeRequest(BaseModel):
    relais_id: str = Field(..., min_length=2, max_length=36)
    part_id: str = Field(..., min_length=2, max_length=36)
    motif: str = Field(..., min_length=2, max_length=60)
    description: str = Field(..., min_length=3, max_length=500)

    @field_validator("motif", "description")
    @classmethod
    def strip_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Ce champ est requis.")
        return cleaned
