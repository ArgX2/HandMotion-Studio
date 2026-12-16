from tools import build_editor


def test_editor_build_cache(tmp_path, monkeypatch):
    def npm(command, cwd, check):
        assert cwd == tmp_path and check
        calls.append(command[1])
        if command[1] == "ci":
            (cwd / "node_modules").mkdir(exist_ok=True)
        else:
            (cwd / "dist").mkdir(exist_ok=True)
            (cwd / "dist/index.html").touch()

    calls = []
    monkeypatch.setattr(build_editor.subprocess, "run", npm)
    for name in (
        "index.html",
        "tsconfig.json",
        "vite.config.ts",
        "package.json",
        "package-lock.json",
    ):
        (tmp_path / name).touch()
    (tmp_path / "src").mkdir()
    build_editor.build(tmp_path)
    build_editor.build(tmp_path)
    assert calls == ["ci", "run"]
    (tmp_path / "src/App.tsx").write_text("new")
    build_editor.build(tmp_path)
    assert calls == ["ci", "run", "run"]
    (tmp_path / "package-lock.json").write_text("changed")
    build_editor.build(tmp_path)
    assert calls == ["ci", "run", "run", "ci", "run"]
