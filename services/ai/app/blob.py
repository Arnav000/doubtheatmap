"""Vercel Blob, over its HTTP API: what @vercel/blob's put() and del() send.

There's no Python SDK; the API is two calls, so httpx does it. The store id is
the fourth `_`-separated part of the read-write token, as in the JS SDK.
"""

from dataclasses import dataclass

import httpx

DEFAULT_API_URL = "https://vercel.com/api/blob"
API_VERSION = "13"
# Built once: loading the CA certificates takes about 10 ms of CPU, and a deck is many uploads.
TLS = httpx.create_ssl_context()


@dataclass(frozen=True)
class BlobStore:
    token: str
    # Overridden only by the end-to-end test, which runs a fake store.
    api_url: str = DEFAULT_API_URL

    def _headers(self) -> dict[str, str]:
        parts = self.token.split("_")
        return {
            "authorization": f"Bearer {self.token}",
            "x-api-version": API_VERSION,
            "x-vercel-blob-store-id": parts[3] if len(parts) > 3 else "",
        }

    def put(self, pathname: str, data: bytes, content_type: str) -> str:
        """Uploads a public file at exactly `pathname` (overwriting) and returns its URL."""
        response = httpx.put(
            f"{self.api_url}/",
            params={"pathname": pathname},
            content=data,
            headers={
                **self._headers(),
                "x-vercel-blob-access": "public",
                "x-content-type": content_type,
                "x-add-random-suffix": "0",
                "x-allow-overwrite": "1",
            },
            timeout=60,
            verify=TLS,
        )
        response.raise_for_status()
        url: str = response.json()["url"]
        return url

    def delete(self, urls: list[str]) -> None:
        """Removes files by URL or pathname. One that doesn't exist is ignored."""
        if not urls:
            return
        response = httpx.post(
            f"{self.api_url}/delete",
            json={"urls": urls},
            headers={**self._headers(), "content-type": "application/json"},
            timeout=60,
        )
        response.raise_for_status()


def download(url: str) -> bytes:
    response = httpx.get(url, timeout=60, follow_redirects=True)
    response.raise_for_status()
    return response.content
