"""The Site acceptance subprocess must leave one validated intent, not a silent hold."""

import json
import subprocess
import sys
from pathlib import Path

from waagd_discovery.editorial.publication import validate_publication_intent


def test_publication_fixture_exports_real_intent(tmp_path: Path) -> None:
    output = tmp_path.resolve() / "publication-intent.json"
    script = Path(__file__).resolve().parents[2] / "scripts/sprint6-publication-fixture.py"
    subprocess.run([sys.executable, str(script), "--output", str(output)], check=True)
    assert output.is_file()
    intent = json.loads(output.read_text())
    validate_publication_intent(intent)
    assert intent["version"] == 1
    assert intent["origin"] == "auto"
    assert intent["post"]["url"] == "https://example.test/cross-repository-fixture"
