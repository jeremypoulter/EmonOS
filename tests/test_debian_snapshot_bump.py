"""Host-only checks of ci/update-debian-snapshot.py picks."""

import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "ci/update-debian-snapshot.py"
spec = importlib.util.spec_from_file_location("update_debian_snapshot", SCRIPT)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

INDEX = "".join(
    f'<a href="{stamp}/">x</a>\n'
    for stamp in ("20261201T000000Z", "20261209T120000Z", "20261211T120000Z", "20261213T080000Z")
)


def test_picks_newest_capture_at_least_two_days_old():
    now = module.parse_stamp("20261213T090000Z")
    # 20261211T120000Z is 45 h old (too fresh); 20261209T120000Z is the newest settled one.
    assert module.pick(INDEX, now) == "20261209T120000Z"


def test_every_pin_is_found_and_they_agree():
    values = set()
    for path, pattern in module.TARGETS:
        match = pattern.search(path.read_text())
        assert match, path
        values.add(match.group(2))
    assert len(values) == 1
