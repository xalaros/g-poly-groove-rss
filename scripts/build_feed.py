#!/usr/bin/env python3
"""Build a podcast RSS feed from the public ERT G-Poly Groove archive."""
import io
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

SHOW_URL = "https://www.ertecho.gr/radio/kosmos/show/g-poly-groove/"
OUT = Path("feed.xml")
MASTER_COVER_SOURCE = Path("cover.jpg")
MASTER_COVER = Path("cover.jpg")
COVER_URL = "https://raw.githubusercontent.com/xalaros/g-poly-groove-rss/main/cover.jpg"
COVERS_DIR = Path("covers")
COVER_BASE_URL = "https://raw.githubusercontent.com/xalaros/g-poly-groove-rss/main/covers"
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


def make_master_cover():
    """Normalize the supplied artwork to a real, square JPEG without redesigning it."""
    if not MASTER_COVER_SOURCE.exists():
        raise FileNotFoundError("The master cover.jpg is missing.")
    with Image.open(MASTER_COVER_SOURCE) as original:
        image = ImageOps.fit(original.convert("RGB"), (3000, 3000),
                             method=Image.Resampling.LANCZOS)
        # Keep 3000x3000 pixels while targeting Apple's commonly recommended 512 KB limit.
        encoded = None
        chosen_quality = None
        for quality in range(85, 9, -5):
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=quality, subsampling=2,
                       optimize=True, progressive=True)
            if buffer.tell() <= 500 * 1024:
                encoded = buffer.getvalue()
                chosen_quality = quality
                break
        if encoded is None:
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=8, subsampling=2,
                       optimize=True, progressive=True)
            encoded = buffer.getvalue()
            chosen_quality = 8
    # Replace the original PNG-disguised-as-JPG only after its pixels are fully read.
    temp_cover = MASTER_COVER.with_name("cover-converted.tmp")
    temp_cover.write_bytes(encoded)
    temp_cover.replace(MASTER_COVER)
    print(f"Created {MASTER_COVER}: 3000x3000 JPEG, quality={chosen_quality}, "
          f"size={len(encoded)} bytes.")


def make_episode_cover(date):
    """Create a date-stamped version of the show's master artwork."""
    source = MASTER_COVER
    if not source.exists():
        raise FileNotFoundError("The normalized master artwork is missing.")
    COVERS_DIR.mkdir(exist_ok=True)
    output = COVERS_DIR / f"{date.strftime('%Y%m%d')}.jpg"
    with Image.open(source) as original:
        image = ImageOps.fit(original.convert("RGB"), (1400, 1400),
                             method=Image.Resampling.LANCZOS)
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    band_top = 1110
    draw.rectangle((0, band_top, 1400, 1400), fill=(18, 15, 13, 190))
    font = ImageFont.truetype(
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 92
    )
    label = date.strftime("%d.%m.%Y")
    bounds = draw.textbbox((0, 0), label, font=font, stroke_width=1)
    text_width = bounds[2] - bounds[0]
    text_height = bounds[3] - bounds[1]
    x = (1400 - text_width) // 2
    y = band_top + (290 - text_height) // 2 - bounds[1]
    draw.text((x, y), label, font=font, fill=(255, 255, 255, 255),
              stroke_width=1, stroke_fill=(0, 0, 0, 180))
    Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB").save(
        output, "JPEG", quality=92, optimize=True
    )
    return f"{COVER_BASE_URL}/{output.name}"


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
    make_master_cover()
    session = requests.Session()
    session.headers.update(HEADERS)
    audio_urls = set(KNOWN)
    episode_pages = set()

    # ERT exposes six archive pages for this show. Read all of them explicitly.
    for page_no in range(1, 7):
        page_url = SHOW_URL if page_no == 1 else urljoin(SHOW_URL, f"page/{page_no}/")
        try:
            response = session.get(page_url, timeout=30)
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"Skipping archive {page_url}: {exc}")
            continue

        soup = BeautifulSoup(response.text, "html.parser")
        for a in soup.find_all("a", href=True):
            href = urljoin(page_url, a["href"])
            if "ertecho.gr" in href and "/ondemand/" in href and "g-poly-groove" in href.lower():
                episode_pages.add(href.split("#", 1)[0])

        # Some ERT templates place audio URLs in inline scripts/JSON rather than <audio>.
        for match in re.findall(r'https?://[^"\'\s<>]+?\.mp3(?:\?[^"\'\s<>]*)?', response.text, re.I):
            if "polychroniou" in match.lower():
                audio_urls.add(match.rstrip("\\\\),;"))

    print(f"Found {len(episode_pages)} episode pages across the archive.")
    for episode_url in sorted(episode_pages):
        try:
            response = session.get(episode_url, timeout=30)
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"Skipping episode {episode_url}: {exc}")
            continue

        # Match the MP3 even when it is embedded in an audio-player script.
        for match in re.findall(r'https?://[^"\'\s<>]+?\.mp3(?:\?[^"\'\s<>]*)?', response.text, re.I):
            clean = match.rstrip("\\\\),;")
            if "polychroniou" in clean.lower():
                audio_urls.add(clean)

        soup = BeautifulSoup(response.text, "html.parser")
        for tag in soup.find_all(["audio", "source"]):
            raw = tag.get("src")
            if raw:
                clean = urljoin(episode_url, raw)
                if clean.lower().endswith(".mp3") and "polychroniou" in clean.lower():
                    audio_urls.add(clean)

    # Keep every previously published item, including items no longer in ERT's archive.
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
        "xmlns:content": "http://purl.org/rss/1.0/modules/content/",
        "xmlns:atom": "http://www.w3.org/2005/Atom",
        "xmlns:podcast": "https://podcastindex.org/namespace/1.0",
    })
    channel = ET.SubElement(rss, "channel")
    fields = [
        ("title", "G-Poly Groove — Γιώργος Πολυχρονίου"),
        ("link", SHOW_URL),
        ("description", "Όλες οι διαθέσιμες εκπομπές G-Poly Groove τα Σαββατοκύριακα 14:00 - 16:00 από τον Kosmos 93,6 της ΕΡΤ"),
        ("language", "el-GR"),
        ("itunes:author", "Γιώργος Πολυχρονίου"),
        ("itunes:explicit", "false"),
    ]
    for tag, value in fields:
        ET.SubElement(channel, tag).text = value

    ET.SubElement(channel, "itunes:image", {"href": COVER_URL})
    ET.SubElement(channel, "itunes:category", {"text": "Music"})
    ET.SubElement(channel, "atom:link", {
        "href": "https://raw.githubusercontent.com/xalaros/g-poly-groove-rss/main/feed.xml",
        "rel": "self",
        "type": "application/rss+xml",
    })
    ET.SubElement(channel, "podcast:guid").text = "38b61a00-6e9f-50f0-b013-4adbf90f8ae0"

    for url, data in sorted(items.items(), key=lambda pair: pair[1].get("pubDate", ""), reverse=True):
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = data["title"]
        date = episode_date(url)
        episode_cover = make_episode_cover(date) if date else COVER_URL
        ET.SubElement(item, "itunes:image", {"href": episode_cover})
        ET.SubElement(item, "link").text = SHOW_URL
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = url
        if data.get("pubDate"):
            ET.SubElement(item, "pubDate").text = data["pubDate"]
        ET.SubElement(item, "description").text = data["description"]
        date_label = date.strftime("%d/%m/%Y") if date else "Επεισόδιο"
        notes = '<p>' + data["description"] + '</p><p><img src="' + episode_cover + '" alt="G-Poly Groove — ' + date_label + '" /></p>'
        ET.SubElement(item, "content:encoded").text = notes
        ET.SubElement(item, "enclosure", {"url": url, "length": "0", "type": "audio/mpeg"})

    ET.indent(rss, space="  ")
    OUT.write_bytes(b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="utf-8"))
    print(f"Created {OUT} with {len(items)} episodes.")

if __name__ == "__main__":
    main()
