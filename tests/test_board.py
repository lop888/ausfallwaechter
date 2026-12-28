"""Das Board ohne Browser: Speichern, Fehler und Abfragen."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="braucht Node.js")
def test_board_ohne_browser() -> None:
    datei = Path(__file__).with_name("board.test.mjs")
    lauf = subprocess.run(
        [NODE, "--test", str(datei)],
        capture_output=True,
        encoding="utf-8",
        check=False,
        timeout=60,
    )
    assert lauf.returncode == 0, lauf.stdout + lauf.stderr
