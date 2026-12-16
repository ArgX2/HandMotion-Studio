"""Generate a deterministic synthetic animation without touching project data."""

from pathlib import Path
from tempfile import TemporaryDirectory

from src.api import server
from tests.test_pipeline import seed

if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        server.DATA = Path(tmp)
        clip = server.Clip(**seed(120))
        result = server.glb(clip)
        with open("sample.glb", "xb") as f:
            f.write(result.body)
