"""The editor's key-pose routes, on the bundled rig with made-up tracking."""

import json

import numpy as np
import pytest

from src.refine import keypack
from tests.test_reach import client, clip  # noqa: F401


@pytest.fixture
def body(client, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setattr(keypack, "DATA", tmp_path)
    made = clip(client)
    path = tmp_path / f"{made['video']}.json"  # a real upload also records where the video is
    path.write_text(json.dumps({**json.loads(path.read_text("utf8")), "url": "/api/files/x.mp4"}), "utf8")
    return made


def test_extract_edit_undo_and_find(client, body):  # noqa: F811
    assert client.post("/api/keyposes/find", json=body).json() is None
    res = client.post("/api/keyposes", json=body)
    assert res.is_success, res.text
    made = res.json()
    axes = client.post("/api/axes", json=body).json()
    assert made["count"] == axes["count"] == len(made["frames"])
    assert set(made["frames"][0]) == set(axes["frames"][0]["rotations"])
    assert {str(n["node"]) for n in axes["arm"]["nodes"]} & set(made["nodes"])

    url = f"/api/keyposes/{made['name']}"
    res = client.post(f"{url}/edit", json={"changes": [{"op": "bend", "key": 0, "finger": "index", "percent": 100}]})
    assert res.is_success, res.text
    bent = res.json()
    assert bent["keys"]["fingers"][0]["closed_percent"]["index"] > 90
    assert bent["frames"] != made["frames"]
    assert client.post("/api/keyposes/find", json=body).json()["state"] == bent["state"]
    assert client.post("/api/keyposes/find", json={**body, "smoothing": 0.5}).json() is None

    back = client.post(f"{url}/edit", json={"restore": made["state"]}).json()
    for old, new in zip(made["frames"], back["frames"], strict=True):
        assert all(np.allclose(old[r], new[r], atol=2e-5) for r in old)  # stored rounded


def test_bad_requests_say_why(client, body):  # noqa: F811
    name = client.post("/api/keyposes", json=body).json()["name"]
    for change in ({"op": "delete", "key": 0}, {"op": "nope"}, {"op": "bend", "key": 99, "finger": "index", "percent": 5}):
        assert client.post(f"/api/keyposes/{name}/edit", json={"changes": [change]}).status_code == 422
    assert client.post(f"/api/keyposes/{name}/edit", json={"restore": {"tracks": 3}}).status_code == 422
    assert client.post("/api/keyposes/none/edit", json={"changes": []}).status_code == 404
    assert client.post("/api/keyposes", json={**body, "both": True}).status_code == 422
    assert client.get(f"/api/keyposes/{name}/files/motion.blend").status_code == 404
    assert client.get(f"/api/keyposes/{name}/files/other.txt").status_code == 422
