"""The notes for AI agents stay short, whole and findable (AGENTS.md is loaded into every session)."""

import re
from pathlib import Path

from jobwatcher.sources import READERS

ROOT = Path(__file__).resolve().parent.parent
MAIN = ROOT / "AGENTS.md"
TOPICS = sorted((ROOT / "docs" / "notes").glob("*.md"))


def text(path):
    return path.read_text(encoding="utf-8")


def test_sizes():
    assert len(text(MAIN)) <= 20_000, "AGENTS.md is too long: move details to docs/notes/"
    for path in TOPICS:
        assert len(text(path)) <= 40_000, f"{path.name} is too long: split it"


def test_every_topic_is_in_the_table():
    main = text(MAIN)
    assert TOPICS
    for path in TOPICS:
        assert f"(docs/notes/{path.name})" in main, f"{path.name} is not named in AGENTS.md"


def test_every_assistant_is_sent_to_the_same_file():
    for name in ("CLAUDE.md", "GEMINI.md", ".github/copilot-instructions.md"):
        assert "AGENTS.md" in text(ROOT / name), f"{name} doesn't point to AGENTS.md"


def test_every_reader_is_named():
    row = next(line for line in text(MAIN).splitlines() if line.startswith("| `sources.py`"))
    missing = [name for name in READERS if not re.search(rf"\b{name}\b", row)]
    assert not missing, f"AGENTS.md doesn't name the readers {missing}"


def test_links_work():
    for path in [MAIN, *TOPICS]:
        for link in re.findall(r"\]\((?!https?:|#|mailto:)([^)#]+)", text(path)):
            assert (path.parent / link).exists(), f"{path.name}: {link}"
