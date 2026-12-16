"""AI review: CLI detection, scene picking, and that only hand crops are prepared and sent."""

import json
import sys
from contextlib import closing

import av
import numpy as np
import pytest
from PIL import Image

from src.ai import providers, review
from tests.test_reach import clip
from tests.test_orientation import client  # noqa: F401  (fixture)


@pytest.mark.parametrize("name", ["codex", "claude", "gemini"])
def test_a_missing_cli_is_reported_not_raised(monkeypatch, tmp_path, client, name):  # noqa: F811
    monkeypatch.setenv(providers.PROVIDERS[name].override, str(tmp_path / "nothing.exe"))
    status = client.get(f"/api/ai/status?provider={name}").json()
    assert not status["installed"] and not status["logged_in"]
    assert status["command"] or status["url"]
    assert client.get("/api/ai/status?provider=other").status_code == 422


def fake(tmp_path, monkeypatch, name, lines):
    script = tmp_path / f"{name}.cmd"
    script.write_text('@echo off\r\necho %* > "' + str(tmp_path / "args.txt") + '"\r\n' + lines + "\r\n")
    monkeypatch.setenv(providers.PROVIDERS[name].override, str(script))
    image = tmp_path / "sheet.png"
    image.write_bytes(b"png")
    return image


ANSWER = '{"summary":"ok","items":[]}'


@pytest.mark.skipif(sys.platform != "win32", reason="uses a .cmd stand-in for the CLI")
@pytest.mark.parametrize(
    "name,lines,wanted",
    [
        ("codex", f"echo {ANSWER}> answer.json", ("read-only", "shell_tool", "--ignore-user-config", "--ephemeral")),
        ("claude", f'echo {{"type":"result","structured_output":{ANSWER}}}', ('--tools ""', "--safe-mode", "--strict-mcp-config")),
        ("gemini", f'echo {{"structured_output":{ANSWER}}}', ("--sandbox", "@sheet.png")),
    ],
)
def test_each_cli_is_asked_without_tools_and_its_answer_read(monkeypatch, tmp_path, name, lines, wanted):
    image = fake(tmp_path, monkeypatch, name, lines)
    assert providers.PROVIDERS[name].ask("p", image, review.SCHEMA) == {"summary": "ok", "items": []}
    args = (tmp_path / "args.txt").read_text()
    for word in wanted:
        assert word in args
    assert "dangerously" not in args


def give_it_a_video(server, key):
    """The shared fixture is observations only: add frames and on-screen landmarks."""
    meta = server.read(server.DATA / (key + ".json"))
    with av.open(str(server.DATA / (key + ".mp4")), "w", format="mp4") as out:
        stream = out.add_stream("mpeg4", rate=30)
        stream.width, stream.height = meta["width"], meta["height"]
        for _ in meta["times"]:
            out.mux(stream.encode(av.VideoFrame.from_image(Image.new("RGB", (meta["width"], meta["height"]), "gray"))))
        out.mux(stream.encode())
    server.save(server.DATA / (key + ".json"), dict(meta, url=f"/api/files/{key}.mp4"))
    marks = [[0.4 + 0.01 * i, 0.4 + 0.01 * (i % 5), 0] for i in range(21)]
    with closing(server.database(key)) as db, db:
        for i, hands in db.execute("SELECT i,hands FROM observations").fetchall():
            seen = [dict(h, image=marks) for h in json.loads(hands)]
            db.execute("UPDATE observations SET hands=? WHERE i=?", (json.dumps(seen), i))


def test_only_the_chosen_section_is_sent_and_redesigned(client, monkeypatch):  # noqa: F811
    from src.api import server

    body = clip(client)
    give_it_a_video(server, body["video"])
    first, last = body["start"] + 1, (body["start"] + body["end"]) // 2
    made = client.post(f"/api/ai/prepare?first={first}&last={last}", json=body)
    assert made.status_code == 200, made.text
    made = made.json()
    assert made["items"] and all(first <= x["frame"] <= last for x in made["items"])
    sheet = server.DATA / "ai" / f"{made['id']}.png"
    assert Image.open(sheet).width == review.COLUMNS * review.CELL

    def ask(prompt, image, schema, cancelled):
        assert image == sheet
        bends = {"thumb": -1, "index": 100, "middle": 0, "ring": -1, "pinky": -1}
        return {"summary": "쥠", "items": [dict(bends, n=x["n"]) for x in made["items"]]}

    monkeypatch.setattr(providers.PROVIDERS["claude"], "ask", ask)
    got = client.post("/api/ai/run", json={"id": made["id"], "provider": "claude"}).json()
    assert [f["finger"] for f in got["fixes"]] == ["index", "middle"]
    assert all((f["start"], f["end"], f["mode"]) == (first, last, "keys") for f in got["fixes"])
    before = client.post("/api/axes", json=body).json()["frames"]
    after = client.post("/api/axes", json=dict(body, finger_ranges=got["fixes"])).json()["frames"]
    assert all(a["rotations"]["ring1"] == b["rotations"]["ring1"] for a, b in zip(before, after))  # unknown to the AI: kept
    assert any(a["rotations"]["index2"] != b["rotations"]["index2"] for a, b in zip(before, after))
    assert client.post("/api/ai/run", json={"id": "0" * 32}).status_code == 404
    assert client.post(f"/api/ai/prepare?first=100000&last=100001", json=body).status_code >= 400
