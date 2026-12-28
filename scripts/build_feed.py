#!/usr/bin/env python3
"""Build a podcast RSS feed from the public ERT G-Poly Groove archive."""
import io
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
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
DATE_RE = re.compile(r"/(20\d{2})[-_/]?(\d{2})[-_/]?(\d{2})(?:[-_.?/]|$)", re.I)
PAGE_DATE_RE = re.compile(r"(?<!\d)(\d{2})[-./](\d{2})[-./](20\d{2})(?!\d)")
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
    """Read YYYYMMDD (or YYYY-MM-DD) from an audio URL, regardless of filename."""
    match = DATE_RE.search(url)
    if not match:
        return None
    try:
        return datetime(*map(int, match.groups()), tzinfo=timezone.utc)
    except ValueError:
        return None


def episode_page_date(page_url, soup):
    """Fall back to the date shown in the ERT episode URL/title."""
    candidates = [page_url]
    for selector in ("h1", "title"):
        node = soup.find(selector)
        if node:
            candidates.append(node.get_text(" ", strip=True))
    for candidate in candidates:
        match = PAGE_DATE_RE.search(candidate)
        if match:
            day, month, year = map(int, match.groups())
            try:
                return datetime(year, month, day, tzinfo=timezone.utc)
            except ValueError:
                pass
    return None


def extract_audio_urls(html, base_url):
    """Extract MP3 URLs without assuming ERT's filename contains 'polychroniou'."""
    soup = BeautifulSoup(html, "html.parser")
    found = set()
    for match in re.findall(
        r'https?://[^\s"<>]+\.mp3(?:\?[^\s"<>]*)?',
        html, re.I
    ):
        found.add(match.rstrip("\\),;"))
    for tag in soup.find_all(["audio", "source"]):
        raw = tag.get("src")
        if raw:
            found.add(urljoin(base_url, raw))
    for tag in soup.find_all(True):
        for attr in ("data-src", "data-audio", "data-url"):
            raw = tag.get(attr)
            if raw and ".mp3" in raw.lower():
                found.add(urljoin(base_url, raw))
    return {url for url in found if ".mp3" in url.lower()}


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

def discover_archive_pages(session):
    """Discover every page in the show's archive from its own pagination links."""
    pending = [SHOW_URL]
    visited = set()
    pages = []
    while pending and len(visited) < 40:
        page_url = pending.pop(0)
        if page_url in visited:
            continue
        visited.add(page_url)
        try:
            response = session.get(page_url, timeout=30)
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"Skipping archive {page_url}: {exc}")
            continue

        pages.append((page_url, response.text))
        soup = BeautifulSoup(response.text, "html.parser")
        # Follow pagination links actually advertised by ERT instead of assuming
        # a fixed number of archive pages.
        for a in soup.find_all("a", href=True):
            href = urljoin(page_url, a["href"]).split("#", 1)[0]
            if (href.startswith("https://www.ertecho.gr/radio/kosmos/show/g-poly-groove/") and
                    re.search(r"/page/\d+/?$", href) and
                    href not in visited and href not in pending):
                pending.append(href)
        for link in soup.find_all("link", rel=True, href=True):
            rel = link.get("rel", [])
            if isinstance(rel, str):
                rel = [rel]
            if "next" in [x.lower() for x in rel]:
                href = urljoin(page_url, link["href"]).split("#", 1)[0]
                if href.startswith("https://www.ertecho.gr/radio/kosmos/show/g-poly-groove/") and href not in visited and href not in pending:
                    pending.append(href)
    print(f"Discovered {len(pages)} archive pages.")
    return pages


def main():
    make_master_cover()
    session = requests.Session()
    session.headers.update(HEADERS)
    audio_urls = set(KNOWN)
    audio_dates = {}
    episode_pages = set()

    archive_pages = discover_archive_pages(session)
    for page_url, page_html in archive_pages:
        soup = BeautifulSoup(page_html, "html.parser")
        for a in soup.find_all("a", href=True):
            href = urljoin(page_url, a["href"]).split("#", 1)[0]
            label = " ".join(a.get_text(" ", strip=True).split()).lower()
            is_show_episode = (
                "/ondemand/" in href.lower() and
                ("g-poly-groove" in href.lower() or
                 "g-poly groove" in label or
                 "γιωργοσ πολυχρονιου" in label or
                 "γιώργος πολυχρονίου" in label)
            )
            if "ertecho.gr" in href and is_show_episode:
                episode_pages.add(href)

        # Some archive cards expose their audio URL directly in page metadata.
        for audio_url in extract_audio_urls(page_html, page_url):
            audio_urls.add(audio_url)
            found_date = episode_date(audio_url)
            if found_date:
                audio_dates[audio_url] = found_date

    print(f"Found {len(episode_pages)} episode pages across the discovered archive.")
    pages_without_audio = []
    for episode_url in sorted(episode_pages):
        try:
            response = session.get(episode_url, timeout=30)
            response.raise_for_status()
        except requests.RequestException as exc:
            print(f"Skipping episode {episode_url}: {exc}")
            continue

        page_soup = BeautifulSoup(response.text, "html.parser")
        page_date = episode_page_date(episode_url, page_soup)
        page_audio_urls = extract_audio_urls(response.text, episode_url)
        if not page_audio_urls:
            pages_without_audio.append(episode_url)
            print(f"No MP3 URL found on episode page: {episode_url}")
            continue

        for audio_url in page_audio_urls:
            audio_urls.add(audio_url)
            found_date = episode_date(audio_url) or page_date
            if found_date:
                audio_dates[audio_url] = found_date
            else:
                print(f"Could not determine episode date for audio URL: {audio_url}")

    print(f"Collected {len(audio_urls)} unique audio URLs; "
          f"{len(audio_dates)} have a usable episode date.")
    print(f"Episode pages without a discoverable MP3 URL: {len(pages_without_audio)}")

    items = load_old_items()
    for url in audio_urls:
        date = audio_dates.get(url) or episode_date(url)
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

    def item_date(url, data):
        parsed = episode_date(url)
        if parsed:
            return parsed
        try:
            return parsedate_to_datetime(data.get("pubDate", ""))
        except (TypeError, ValueError, OverflowError):
            return None

    def sort_key(pair):
        parsed = item_date(pair[0], pair[1])
        return parsed or datetime.min.replace(tzinfo=timezone.utc)

    for url, data in sorted(items.items(), key=sort_key, reverse=True):
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = data["title"]
        date = item_date(url, data)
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
