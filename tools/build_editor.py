"""Build the checked-out editor only when its inputs have changed."""

import hashlib
import subprocess
from pathlib import Path


def digest(root, files):
    h = hashlib.sha256()
    for path in sorted(files):
        h.update(path.relative_to(root).as_posix().encode())
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def build(root):
    inputs = [root / "package.json", root / "package-lock.json"]
    dependencies = digest(root, inputs)
    inputs.extend(
        root / name for name in ("index.html", "tsconfig.json", "vite.config.ts")
    )
    for folder in ("src", "public"):
        inputs.extend(path for path in (root / folder).rglob("*") if path.is_file())
    version = digest(root, inputs)
    stamp = root / "dist/.handmotion-build"
    if (
        (root / "dist/index.html").is_file()
        and stamp.is_file()
        and stamp.read_text() == version
    ):
        return
    installed = root / "node_modules/.handmotion-deps"
    if not installed.is_file() or installed.read_text() != dependencies:
        subprocess.run(
            ["npm.cmd", "ci", "--no-audit", "--no-fund"], cwd=root, check=True
        )
        installed.write_text(dependencies)
    subprocess.run(["npm.cmd", "run", "build"], cwd=root, check=True)
    stamp.write_text(version)


if __name__ == "__main__":
    build(Path(__file__).resolve().parent.parent / "frontend")
