from pathlib import Path


def test_crossboard_vendored_candd_matches_the_package_copy():
    root = Path(__file__).resolve().parent.parent
    assert (root / "crossboard" / "candd.py").read_text() == (root / "cryptp" / "candd.py").read_text(), "copy cryptp/candd.py over crossboard/candd.py"
