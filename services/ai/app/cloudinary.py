"""The two Cloudinary calls this service needs, without the Cloudinary SDK."""

import hashlib
import time
from urllib.parse import urlencode

import httpx

from app.config import CloudinaryCredentials


def sign(params: dict[str, str | int], api_secret: str) -> str:
    """Cloudinary request signature: SHA-1 of the sorted `k=v` pairs joined by
    `&`, followed by the API secret (signature version 2; our values never
    contain `&`, the only character v2 escapes)."""
    to_sign = "&".join(f"{k}={params[k]}" for k in sorted(params) if params[k] != "")
    return hashlib.sha1((to_sign + api_secret).encode()).hexdigest()


def private_download_url(public_id: str, creds: CloudinaryCredentials, timestamp: int | None = None) -> str:
    """A signed Admin API download URL for the original PDF.

    Used instead of the public delivery URL because Cloudinary blocks public
    PDF delivery by default on new accounts; this works either way and keeps
    the original PDF private.
    """
    params: dict[str, str | int] = {
        "timestamp": timestamp if timestamp is not None else int(time.time()),
        "public_id": public_id,
        "format": "pdf",
        "type": "upload",
    }
    query = {**params, "signature": sign(params, creds.api_secret), "api_key": creds.api_key}
    return f"https://api.cloudinary.com/v1_1/{creds.cloud_name}/image/download?{urlencode(query)}"


def download_pdf(public_id: str, creds: CloudinaryCredentials) -> bytes:
    response = httpx.get(private_download_url(public_id, creds), timeout=60, follow_redirects=True)
    response.raise_for_status()
    return response.content
