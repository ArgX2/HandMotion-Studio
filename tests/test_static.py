"""The built editor page is always re-validated so a rebuild reaches the browser."""

import pytest
from fastapi.testclient import TestClient

from src.api import server as s

pytestmark = pytest.mark.skipif(
    not (s.dist / "index.html").is_file(), reason="frontend/dist is not built"
)


def test_index_page_is_revalidated_on_every_load():
    client = TestClient(s.app)
    for path in ("/", "/index.html"):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-cache"


def test_hashed_assets_are_not_forced_to_revalidate():
    client = TestClient(s.app)
    page = client.get("/").text
    asset = next(part for part in page.split('"') if part.startswith("/assets/") and part.endswith(".js"))
    response = client.get(asset)
    assert response.status_code == 200
    assert "no-cache" not in response.headers.get("cache-control", "")
