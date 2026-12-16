"""The editor reads the API's field names literally, so a renamed or misspelled key silently shows nothing.

This pins the keys of what the editor displays to the real API output: every key the server returns
under `arm.correction` must be named in `frontend/src/api.ts`.
"""

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from scipy.spatial.transform import Rotation as R

from src.api import server as s
from tests.test_orientation import observe, seed

API_TS = Path(__file__).parents[1] / "frontend" / "src" / "api.ts"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app)


def test_every_correction_key_the_server_returns_is_known_to_the_editor(client):
    import numpy as np
    from tests.test_orientation import body_rig
    from src.core import rig

    doc = body_rig(True)
    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(doc))})
    key = seed(client, [observe("Right", np.eye(3))] * 3)
    clip = {
        "rig": info.json()["id"], "video": key, "start": 0, "end": 2, "side": "Right",
        "smoothing": 0, "outliers": 0, "denoise": 0, "edge_hold": True,
        "arm": {"enabled": True, "first_person": False},
        "wrist_offset": R.from_euler("y", 40, degrees=True).as_quat().tolist(),
    }
    res = client.post("/api/axes", json=clip)
    assert res.is_success, res.text
    correction = res.json()["arm"]["correction"]
    ts = API_TS.read_text(encoding="utf8")
    declared = set(re.findall(r"^\s+(\w+)\??:", ts[ts.index("interface ArmCorrection"):], re.M))
    missing = [k for k in correction if k not in declared]
    assert not missing, f"the server returns {missing} under arm.correction but api.ts does not declare them"
    assert "direction_error_deg" in correction
