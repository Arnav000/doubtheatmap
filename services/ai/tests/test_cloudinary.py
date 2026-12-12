from urllib.parse import parse_qs, urlparse

from app.cloudinary import private_download_url, sign
from app.config import CloudinaryCredentials

# Expected values were produced by the official Cloudinary Node SDK
# (cloudinary@2.11.0, utils.api_sign_request / utils.private_download_url),
# so these tests pin our implementation to the same signing scheme the web
# app uses.
CREDS = CloudinaryCredentials(cloud_name="demo", api_key="key123", api_secret="secret456")


def test_sign_matches_node_sdk() -> None:
    params: dict[str, str | int] = {
        "timestamp": 1700000000,
        "public_id": "doubtheatmap/t/abc",
        "allowed_formats": "pdf",
    }
    assert sign(params, "secret456") == "c17dad243f132a43ad159e2ee2a6b24592614259"


def test_private_download_url_matches_node_sdk() -> None:
    url = urlparse(private_download_url("doubtheatmap/t/abc", CREDS, timestamp=1700000000))
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.netloc == "api.cloudinary.com"
    assert url.path == "/v1_1/demo/image/download"
    assert query == {
        "timestamp": "1700000000",
        "public_id": "doubtheatmap/t/abc",
        "format": "pdf",
        "type": "upload",
        "signature": "7fd2d43134f3f1905e979f69de5b945e2696b4af",
        "api_key": "key123",
    }
