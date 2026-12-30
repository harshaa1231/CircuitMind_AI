"""Tests that read Microchip's ATmega328P datasheet skip with a clear reason when it isn't present.

The vendor's PDF is not redistributed here: `scripts/fetch_inputs.sh` downloads it from the URL recorded in
data/SOURCES.md and checks its sha256.
"""
from pathlib import Path

import pytest

DATASHEET = Path(__file__).parent / "data" / "datasheets" / "ATmega328P.pdf"
NEEDS = {"test_datasheet.py", "test_pdfsafe.py", "test_app.py", "test_peripheral.py", "test_pipeline.py"}


def pytest_collection_modifyitems(config, items):
    if DATASHEET.exists():
        return
    skip = pytest.mark.skip(reason="data/datasheets/ATmega328P.pdf is not in the repo: run scripts/fetch_inputs.sh")
    for item in items:
        if item.path.name in NEEDS:
            item.add_marker(skip)
