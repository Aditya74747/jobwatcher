"""The notes for AI agents stay short, whole and findable (AGENTS.md is loaded into every session)."""

import re
from pathlib import Path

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


def test_links_work():
    for path in [MAIN, *TOPICS]:
        for link in re.findall(r"\]\((?!https?:|#|mailto:)([^)#]+)", text(path)):
            assert (path.parent / link).exists(), f"{path.name}: {link}"
