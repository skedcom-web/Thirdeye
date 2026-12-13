"""Writes plain HTML files that show the public templates with artificial
content, for layout work only (BP07).

    THIRDEYE_ENV=development python -m tools.dev.demo_landing.build [output folder]

No server, database or network connection is opened, and nothing here is in
the application image (the Dockerfile copies only `goengine`). Every page has
a fixed banner and every card a label. Never put a real order number,
department, district, amount or source link in this file.
"""

from __future__ import annotations

import os
import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORKBENCH = ROOT / "goengine" / "workbench"
LABEL = "Demonstration data. Not a Government Order."
BANNER = (
    '<div role="note" style="position:fixed;left:0;right:0;bottom:0;z-index:9999;padding:10px 16px;text-align:center;'
    f'font:700 14px/1.4 sans-serif;background:#7f1d1d;color:#fff;">{LABEL}</div><div style="height:48px"></div>'
)
TAG = (
    '<span style="display:block;margin-bottom:8px;padding:3px 8px;border-radius:6px;font:700 12px/1.4 sans-serif;'
    f'background:#7f1d1d;color:#fff;">{LABEL}</span>'
)
LONG = " with a deliberately long title that keeps going so that wrapping, clipping and card height can be checked on a narrow phone screen"


def _orders(count: int, *, long: bool = False) -> list[dict]:
    return [
        {
            "record_id": n, "go_identifier": f"Demonstration order {n}", "url": "#",
            "department": f"Sample Department {'ABCDE'[n % 5]}", "department_label": f"Sample Department {'ABCDE'[n % 5]}",
            "subject": f"Demonstration order {n}{LONG if long else ''}", "budget": None,
            "go_date": date(2000, 1, 28) - timedelta(days=n), "district_count": n % 4,
            "districts": [f"Sample District {i + 1}" for i in range(n % 4)],
        }
        for n in range(1, count + 1)
    ]


def _context(total: int, recent: list[dict]) -> dict:
    return {
        "current_user": None, "current_citizen": None, "recent_actions": recent,
        "selected_district": "Sample District 1" if recent else "", "district_orders": recent[:4], "district_total": len(recent[:4]),
        "stats": {"total_published": total, "departments_covered": min(total, 5), "years_covered": min(total, 7),
                  "latest_publication_date": "2000-01-27" if total else None},
        "districts": [f"Sample District {i}" for i in range(1, 39)] ,
        "subjects": [{"key": k, "label": f"Sample subject {i}", "count": i if total else 0} for i, k in enumerate(
            ("roads", "health", "edu", "water", "agri", "community"), 1)],
        "district_counts": {f"Sample District {i}": i for i in range(1, 8)} if total else {},
        "spellings": {f"Sample District {i}": f"sample district {i}" for i in range(1, 39)},
        "shapes": _squares(),
    }


def _squares() -> dict:
    """Plain squares in place of the real maps, so no real district ever
    appears beside a made-up count."""
    box = "M{} {}l90 0 0 90-90 0z".format
    return {
        "credit": "demonstration squares, not a map.",
        "india": {"width": 870, "height": 1000, "states": [box(300, 300)], "tamil_nadu": box(300, 780),
                  "outline": box(300, 300), "lakshadweep": []},
        "tamil_nadu": {"width": 700, "height": 800, "x": 300, "y": 780, "scale": .12, "outline": "M0 0l700 0 0 800-700 0z",
                       "districts": [{"name": f"Sample District {i + 1}", "path": box(i % 7 * 100, i // 7 * 100),
                                      "x": i % 7 * 100 + 45, "y": i // 7 * 100 + 45} for i in range(38)]},
    }


SCENARIOS = {
    "landing-full": lambda: _context(12, _orders(6)),
    "landing-empty": lambda: _context(0, []),
    "landing-one": lambda: _context(1, _orders(1)),
    "landing-long-text": lambda: _context(1234567, _orders(6, long=True)),
}


def render(context: dict) -> str:
    from jinja2 import Environment, FileSystemLoader

    from goengine.intelligence import format_day, format_inr

    env = Environment(loader=FileSystemLoader(str(WORKBENCH / "templates")), autoescape=True)
    env.filters["inr"] = format_inr
    env.filters["day"] = format_day
    env.globals["asset"] = lambda name: f"/static/{name}"
    html = env.get_template("landing.html").render(**context)
    css = (WORKBENCH / "static" / "theme.css").read_text(encoding="utf-8")
    js = (WORKBENCH / "static" / "theme.js").read_text(encoding="utf-8")
    page_css = (WORKBENCH / "static" / "landing.css").read_text(encoding="utf-8")
    html = re.sub(r'<link rel="stylesheet" href="/static/landing\.css[^"]*">', lambda _: f"<style>{page_css}</style>", html)
    init = (WORKBENCH / "static" / "theme-init.js").read_text(encoding="utf-8")
    html = re.sub(r'<script src="/static/theme-init\.js"></script>', lambda _: f"<script>{init}</script>", html)
    html = re.sub(r'<link rel="stylesheet" href="/static/theme\.css[^"]*">', lambda _: f"<style>{css}</style>", html)
    html = re.sub(r'<script src="/static/theme\.js[^"]*" defer></script>', lambda _: f"<script>{js}</script>", html)
    page_js = (WORKBENCH / "static" / "landing.js").read_text(encoding="utf-8")
    html = re.sub(r'<script src="/static/landing\.js[^"]*" defer></script>', lambda _: f"<script>{page_js}</script>", html)
    html = re.sub(r'<link[^>]+https://[^>]+>|<link rel="icon"[^>]*>', "", html)
    html = re.sub(r'(href|action)="/[^"]*"', r'\1="#"', html)
    html = re.sub(r"(<a\b[^>]*data-order-card[^>]*>)", lambda m: m.group(1) + TAG, html)
    html = html.replace("<title>", f"<title>{LABEL} ", 1).replace("<head>", '<head>\n<meta name="robots" content="noindex">', 1)
    return re.sub(r"(<body[^>]*>)", lambda m: m.group(1) + BANNER, html, count=1)


def main(argv: list[str]) -> int:
    if os.environ.get("THIRDEYE_ENV") != "development":
        print("refusing to run: set THIRDEYE_ENV=development", file=sys.stderr)
        return 2
    out = Path(argv[0]) if argv else ROOT / "data" / "dev-demo"
    out.mkdir(parents=True, exist_ok=True)
    for name, build in SCENARIOS.items():
        (out / f"{name}.html").write_text(render(build()), encoding="utf-8")
        print(out / f"{name}.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
