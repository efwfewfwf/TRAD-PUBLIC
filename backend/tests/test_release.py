from pathlib import Path


def test_release_identity() -> None:
    root = Path(__file__).resolve().parents[2]
    for file in ("README.md", "frontend/index.html", "frontend/src/App.tsx"):
        assert "TRAD PUBLIC" in (root / file).read_text(encoding="utf8")
    assert (root / "Start-TRAD.cmd").is_file()
    assert "Start-TRAD.cmd" in (root / "README.md").read_text(encoding="utf8")
