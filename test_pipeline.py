import av, numpy as np, pytest, time
import server as s
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(s, "DATA", tmp_path)
    return TestClient(s.app)


def movie(client, n=6):
    path = s.DATA / "test.mp4"
    with av.open(str(path), "w") as c:
        st = c.add_stream("mpeg4", rate=60)
        st.width = st.height = 128
        for i in range(n):
            frame = av.VideoFrame.from_ndarray(
                np.zeros((128, 128, 3), dtype=np.uint8), format="rgb24"
            )
            frame.pts = i
            c.mux(st.encode(frame))
        c.mux(st.encode())
    response = client.post("/api/videos", files={"file": ("a.mp4", path.read_bytes())})
    assert response.is_success, response.text
    return response.json()["id"]


def run(client, span):
    info = client.post("/api/track", json=span).json()
    for _ in range(500):
        if info["status"] != "running":
            break
        time.sleep(0.02)
        info = client.get("/api/jobs/" + info["id"]).json()
    assert info["status"] == "complete", info
    return info


def test_cache(client, monkeypatch):
    key = movie(client)
    span = dict(video=key, start=1, end=5)
    assert run(client, span)["done"] == 5
    monkeypatch.setattr(s, "detector", lambda: pytest.fail("cache miss"))
    assert run(client, span)["cached"] == 5
    frames = client.get(f"/api/raw/{key}?start=1&end=5").json()["frames"]
    assert len(frames) == 5 and frames[-1]["time"] == pytest.approx(5 / 60)
    assert frames[0]["hands"] == []
    assert (
        client.get(
            "/api/videos/" + key, headers={"origin": "https://example.org"}
        ).status_code
        == 403
    )


import rig
from scipy.spatial.transform import Rotation as R


def points(angle=0):
    p = [[0.0, 0.0, 0.0]]
    for j in range(5):
        p.append([(j - 2) * 0.02, 0.08, 0])
        for n in range(1, 4):
            p.append(
                np.asarray(p[-1])
                + R.from_euler("x", angle * n if j == 1 else 0, degrees=True).apply(
                    [0, 0.03, 0]
                )
            )
    return (np.array(p) * [1, -1, -1]).tolist()


def test_T03_T07():
    r = rig.Rig(rig.standard())
    m = r.auto()
    assert len(m) == 16
    solver = rig.Solver(r, m, m, points())
    for name, q in solver.solve(points(90)).items():
        expected = R.from_euler(
            "x", 90 if name.startswith("index") else 0, degrees=True
        )
        assert np.degrees((expected.inv() * R.from_quat(q)).magnitude()) < 0.1


def test_T04(client):
    doc = rig.standard()
    doc["nodes"][6]["name"] = "renamed"
    info = client.post("/api/rigs", files={"file": ("rig.glb", rig.pack(doc))}).json()
    assert "index2" not in info["mapping"]
    data = client.post(
        "/api/map", json=dict(rig=info["id"], mapping={"index2": 6}, locked=["index2"])
    ).json()
    assert data["errors"] == {} and data["mapping"]["index2"] == 6
    r = rig.Rig(doc)
    for i in [5, 8]:
        assert r.errors(dict(data["mapping"], index2=i), "Right")
