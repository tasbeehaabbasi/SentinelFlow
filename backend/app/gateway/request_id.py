"""Request/correlation ID handling (# PENDING APPROVAL header: X-Request-ID)."""
from __future__ import annotations

import uuid
from typing import Optional

from .config import PENDING_REQUEST_ID_HEADER

REQUEST_ID_HEADER = PENDING_REQUEST_ID_HEADER  # PENDING APPROVAL


def resolve_request_id(header_value: Optional[str]) -> str:
    """Propagate a client-supplied UUID (normalised, lower-case) or generate one."""
    if header_value:
        try:
            return str(uuid.UUID(header_value.strip()))
        except (ValueError, AttributeError):
            pass
    return str(uuid.uuid4())
