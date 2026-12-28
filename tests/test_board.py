"""Das Board: Speichern, Fehler und Abfragen, dazu die Zeitachse in einem Browser."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="braucht Node.js")
@pytest.mark.parametrize("name", ["board", "browser"])
def test_board(name: str) -> None:
    """Ohne Playwright überspringt sich der zweite Teil selbst."""
    datei = Path(__file__).with_name(f"{name}.test.mjs")
    lauf = subprocess.run(
        [NODE, "--test", str(datei)],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert lauf.returncode == 0, lauf.stdout + lauf.stderr
