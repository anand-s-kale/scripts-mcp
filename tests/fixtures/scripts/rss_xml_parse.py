"""Parse an RSS or Atom XML feed and print article titles, dates, and links."""

from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from pathlib import Path


def parse_feed(xml_text: str) -> list[dict[str, str]]:
    root = ET.fromstring(xml_text)
    items: list[dict[str, str]] = []
    for item in root.findall(".//item"):
        items.append(
            {
                "title": (item.findtext("title") or "").strip(),
                "link": (item.findtext("link") or "").strip(),
                "date": (item.findtext("pubDate") or "").strip(),
            }
        )
    return items


def main() -> None:
    parser = argparse.ArgumentParser(description="Parse RSS/XML feed file.")
    parser.add_argument("feed", type=Path)
    args = parser.parse_args()
    for entry in parse_feed(args.feed.read_text(encoding="utf-8")):
        print(f"- {entry['title']} ({entry['date']}) -> {entry['link']}")


if __name__ == "__main__":
    main()
