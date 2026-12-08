from __future__ import annotations

import hashlib
import json

from app.ledger.types import TransferRequest


def compute_request_hash(request: TransferRequest) -> str:
    """Return a deterministic SHA256 hex digest of the canonical transfer payload."""
    canonical_payload = {
        "amount_cents": request.amount_cents,
        "currency": request.currency.upper().strip(),
        "destination_account_id": str(request.destination_account_id),
        "reference": request.reference.strip(),
        "source_account_id": str(request.source_account_id),
        "tx_type": str(request.tx_type),
    }
    encoded = json.dumps(canonical_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
