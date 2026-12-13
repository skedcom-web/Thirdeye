"""BP07: demonstration pages stay outside the product and cannot be mistaken
for real orders."""

from __future__ import annotations

import re
import socket
from pathlib import Path

import pytest

import goengine

PRODUCT = Path(goengine.__file__).resolve().parent
SCRIPT = PRODUCT.parent / "tools" / "dev" / "demo_landing" / "build.py"
needs_tools = pytest.mark.skipif(not SCRIPT.exists(), reason="tools/ is not in this image, by design")


def test_the_product_contains_no_demonstration_content():
    for path in PRODUCT.rglob("*"):
        if path.suffix in (".py", ".html", ".js", ".css", ".sql"):
            text = path.read_text(encoding="utf-8").lower()
            assert "demonstration data" not in text and "demonstration order" not in text and "demo_landing" not in text, path


@needs_tools
def test_it_refuses_anything_but_explicit_development(monkeypatch, tmp_path):
    from tools.dev.demo_landing import build

    for value in (None, "production", ""):
        monkeypatch.delenv("THIRDEYE_ENV", raising=False) if value is None else monkeypatch.setenv("THIRDEYE_ENV", value)
        assert build.main([str(tmp_path / "out")]) == 2
    assert not (tmp_path / "out").exists()


@needs_tools
def test_every_page_and_card_is_labelled_without_any_connection(monkeypatch, tmp_path):
    from tools.dev.demo_landing import build

    def refuse(*_a, **_k):
        raise AssertionError("a connection was opened")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setenv("THIRDEYE_ENV", "development")
    assert build.main([str(tmp_path)]) == 0
    pages = sorted(tmp_path.glob("*.html"))
    assert len(pages) == len(build.SCENARIOS)
    for page in pages:
        html = page.read_text(encoding="utf-8")
        assert html.index(build.LABEL) < html.index("<body") < html.index(build.BANNER)
        cards = len(re.findall(r"<a\b[^>]*data-order-card", html))
        assert html.count(build.TAG) == cards
        assert cards or page.stem == "landing-empty"
        assert not re.search(r"G\.O\.|₹\s?\d|/orders/\d|\.pdf", html)
        assert "https://fonts" not in html
