#!/usr/bin/env python3
"""Build a podcast RSS feed from the public ERT G-Poly Groove archive."""
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

SHOW_URL = "https://www.ertecho.gr/radio/kosmos/show/g-poly-groove/"
OUT = Path("feed.xml")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; GPolyGrooveRSS/1.0)"}
DATE_RE = re.compile(r"/(20\d{2})(\d{2})(\d{2})-polychroniou\.mp3(?:$|\?)", re.I)
KNOWN = [
    "https://www.ertecho.gr/wp-content/uploads/2026/12/20261220-polychroniou.mp3",
    "https://www.ertecho.gr/wp-content/uploads/2026/09/20260912-polychroniou.mp3",
    "https://www.ertecho.gr/wp-content/uploads/2026/08/20260829-polychroniou.mp3",
    "https://www.ertecho.gr/wp-content/uploads/2026/08/20260816-polychroniou.mp3",
    "https://www.ertecho.gr/wp-content/uploads/2026/08/20260801-polychroniou.mp3",
    "https://www.ertecho.gr/wp-content/uploads/2026/05/20260516-polychroniou.mp3",
    "https://www.ertecho.gr/wp-content/uploads/2026/02/20260201-polychroniou.mp3",
]

def episode_date(url):
    match = DATE_RE.search(url)
    if not match:
        return None
    try:
        return datetime(*map(int, match.groups()), tzinfo=timezone.utc)
    except ValueError:
        return None

def load_old_items():
    if not OUT.exists():
        return {}
    try:
        root = ET.parse(OUT).getroot()
        channel = root.find("channel")
        saved = {}
        if channel is not None:
            for item in channel.findall("item"):
                enclosure = item.find("enclosure")
                if enclosure is not None and enclosure.get("url"):
                    saved[enclosure.get("url")] = {
                        "title": item.findtext("title", "G-Poly Groove"),
                        "pubDate": item.findtext("pubDate", ""),
                        "description": item.findtext("description", "Εκπομπή G-Poly Groove από το Kosmos της ΕΡΤ."),
                    }
        return saved
    except (ET.ParseError, OSError):
        return {}

def main():
    session = requests.Session()
    session.headers.update(HEADERS)
    queue = [SHOW_URL]
    visited = set()
    audio_urls = set(KNOWN)

    # Crawl the show archive and its linked episode pages.
    while queue and len(visited) < 80:
        page_url = queue.pop(0)
        if page_url in visited:
            continue
        visited.add(page_url)
        try:
            response = session.get(page_url, timeout=30)
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"Skipping {page_url}: {exc}")
            continue

        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup.find_all(["a", "audio", "source"]):
            raw = tag.get("href") or tag.get("src")
            if not raw:
                continue
            url = urljoin(page_url, raw).split("#", 1)[0]
            low = url.lower()
            if low.endswith(".mp3") and "polychroniou" in low:
                audio_urls.add(url)
            elif "ertecho.gr" in low and "g-poly-groove" in low:
                # Include archive pagination and episode pages only.
                if url not in visited and url not in queue:
                    if "/page/" in low or "page=" in low or re.search(r"20\d{2}", low):
                        queue.append(url)

    # Retain previously found episodes, even if ERT removes archive links.
    items = load_old_items()
    for url in audio_urls:
        date = episode_date(url)
        if not date:
            continue
        items[url] = {
            "title": f"G-Poly Groove — {date.strftime('%d/%m/%Y')}",
            "pubDate": format_datetime(date),
            "description": "Εκπομπή G-Poly Groove με τον Γιώργο Πολυχρονίου από το Kosmos της ΕΡΤ.",
        }

    rss = ET.Element("rss", {
        "version": "2.0",
        "xmlns:itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    })
    channel = ET.SubElement(rss, "channel")
    fields = [
        ("title", "G-Poly Groove — Γιώργος Πολυχρονίου"),
        ("link", SHOW_URL),
        ("description", "Όλες οι διαθέσιμες εκπομπές G-Poly Groove από το Kosmos της ΕΡΤ."),
        ("language", "el-GR"),
        ("itunes:author", "Γιώργος Πολυχρονίου"),
        ("itunes:explicit", "false"),
    ]
    for tag, value in fields:
        ET.SubElement(channel, tag).text = value

    for url, data in sorted(items.items(), key=lambda pair: pair[1].get("pubDate", ""), reverse=True):
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = data["title"]
        ET.SubElement(item, "link").text = SHOW_URL
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = url
        if data.get("pubDate"):
            ET.SubElement(item, "pubDate").text = data["pubDate"]
        ET.SubElement(item, "description").text = data["description"]
        ET.SubElement(item, "enclosure", {"url": url, "length": "0", "type": "audio/mpeg"})

    ET.indent(rss, space="  ")
    OUT.write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="utf-8"))
    print(f"Created {OUT} with {len(items)} episodes.")

if __name__ == "__main__":
    main()
