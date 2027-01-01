import ipaddress
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import trafilatura

from .hydrate import BANNED, belongs, domain, validate

BLOCKED = (*BANNED, "collector.com.tr")
SKIP = re.compile(r"logo|icon|sprite|favicon|pixel|spacer|tracking|advert|doubleclick|adservice|/ads?/|banner", re.I)
REGION = re.compile(r"related|recommend|popular|ranking|advert|banner|shorts|footer|gnb|aside", re.I)
ARTICLE_ID = re.compile(r"(?:AKR|MYH)\d+")
VOID = {"area","base","br","col","embed","hr","img","input","link","meta","source","track","wbr"}


def clean(value):
    return re.sub(r"\s+", " ", value or "").strip()


def stem(url):
    path = urlsplit(url).path
    return re.sub(r"_(?:P|T|I)\d+(?=\.[A-Za-z0-9]+$)", "", path)


def safe_https(url, base=""):
    absolute = urljoin(base, str(url or "").strip())
    if not absolute.lower().startswith("https://") or SKIP.search(absolute):
        return ""
    try:
        parsed = validate(absolute)
    except ValueError:
        return ""
    host = parsed.hostname or ""
    if host in {"localhost"} or host.endswith((".local", ".internal")) or belongs(domain(absolute), BLOCKED):
        return ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (not address.is_global or address.is_private or address.is_loopback
                                or address.is_link_local or address.is_reserved or address.is_multicast):
        return ""
    if re.search(r"\.(?:svg|gif|ico)(?:$|\?)", absolute, re.I):
        return ""
    return absolute


def safe_icon(url, base=""):
    absolute = urljoin(base, str(url or "").strip())
    if not absolute.lower().startswith("https://") or re.search(r"pixel|spacer|tracking|doubleclick|adservice", absolute, re.I):
        return ""
    try:
        parsed = validate(absolute)
    except ValueError:
        return ""
    host = parsed.hostname or ""
    if host in {"localhost"} or host.endswith((".local", ".internal")) or belongs(domain(absolute), BLOCKED):
        return ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if address is not None and (not address.is_global or address.is_private or address.is_loopback
                                or address.is_link_local or address.is_reserved or address.is_multicast):
        return ""
    if re.search(r"\.(?:svg|gif)(?:$|\?)", absolute, re.I):
        return ""
    return absolute


def link_icons(html, url):
    found = []
    for tag in re.findall(r"<link\b[^>]{0,500}>", html or "", re.I):
        if not re.search(r"\brel\s*=\s*[\"']?[^\"'\s>]*\b(?:apple-touch-icon|icon)\b", tag, re.I):
            continue
        href = re.search(r"\bhref\s*=\s*[\"']([^\"']+)", tag, re.I)
        icon = safe_icon(href.group(1) if href else "", url)
        if icon and icon not in found:
            found.append(icon)
    return found


class Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.metas, self.figures, self.tables = [], [], []
        self.skip = 0
        self.figure = None
        self.caption = None
        self.table = None
        self.row = None
        self.cell = None
        self.author = self.sitename = ""

    def handle_starttag(self, tag, attrs):
        attr = {key: value or "" for key, value in attrs}
        label = f"{attr.get('class','')} {attr.get('id','')} {attr.get('role','')}"
        if self.skip:
            if tag not in VOID:
                self.skip += 1
        elif tag in {"aside", "nav", "footer"} or REGION.search(label):
            self.skip = 1
        if tag == "meta":
            self.metas.append(attr)
            key = (attr.get("property") or attr.get("name") or "").lower()
            if key == "author" and not self.author:
                self.author = clean(attr.get("content"))
            if key == "og:site_name" and not self.sitename:
                self.sitename = clean(attr.get("content"))
        if self.skip:
            return
        if tag == "figure" and self.figure is None:
            self.figure = dict(images=[], caption="", hrefs=[])
        elif tag == "figcaption" and self.figure is not None:
            self.caption = []
        elif tag == "img" and self.figure is not None:
            self.figure["images"].append(attr)
        elif tag == "a" and self.figure is not None and attr.get("href"):
            self.figure["hrefs"].append(attr["href"])
        elif tag == "table" and self.table is None:
            self.table = dict(caption="", headers=[], rows=[])
        elif tag == "caption" and self.table is not None and self.cell is None:
            self.cell = []
            self.row = "caption"
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in {"td", "th"} and isinstance(self.row, list):
            self.cell = []
            self.row.append((tag, self.cell))

    def handle_endtag(self, tag):
        if tag == "figcaption" and self.caption is not None and self.figure is not None:
            self.figure["caption"] = clean("".join(self.caption))
            self.caption = None
        elif tag == "figure" and self.figure is not None:
            self.figures.append(self.figure)
            self.figure = None
        elif tag == "tr" and isinstance(self.row, list) and self.table is not None:
            headers = [clean("".join(buf)) for kind, buf in self.row if kind == "th"]
            values = [clean("".join(buf)) for _, buf in self.row]
            if headers and not self.table["headers"]:
                self.table["headers"] = headers
            elif any(values):
                self.table["rows"].append(values)
            self.row = None
            self.cell = None
        elif tag == "caption" and self.row == "caption" and self.table is not None:
            self.table["caption"] = clean("".join(self.cell or []))
            self.row = self.cell = None
        elif tag in {"td", "th"}:
            self.cell = None
        elif tag == "table" and self.table is not None:
            if self.table["headers"] and self.table["rows"]:
                self.tables.append(self.table)
            self.table = self.row = self.cell = None
        if self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if self.caption is not None:
            self.caption.append(data)
        elif self.cell is not None and (isinstance(self.row, list) or self.row == "caption"):
            self.cell.append(data)


def meta_values(page, *keys):
    found = []
    for attr in page.metas:
        key = (attr.get("property") or attr.get("name") or "").lower()
        if key in keys and attr.get("content"):
            found.append(attr["content"])
    return found


def tiny(image):
    try:
        width, height = int(image.get("width") or 0), int(image.get("height") or 0)
    except ValueError:
        return False
    return bool(width and height and (width < 80 or height < 80))


def photos_from(html, url):
    page = Page()
    page.feed(html)
    page.close()
    ids = set(ARTICLE_ID.findall(url))
    credits = {}
    figures = []
    for figure in page.figures:
        hrefs = " ".join(figure["hrefs"])
        found_ids = set(ARTICLE_ID.findall(hrefs))
        foreign = bool(ids and found_ids and not found_ids <= ids)
        caption = figure["caption"]
        for image in figure["images"]:
            src = safe_https(image.get("src") or "", url)
            image_ids = set(ARTICLE_ID.findall(src))
            if not src or tiny(image) or "{" in src or "/reporter/" in src or (ids and image_ids and not image_ids <= ids):
                continue
            credits.setdefault(stem(src), caption or clean(image.get("alt")))
            if foreign:
                continue
            linked = ids and any(item in src for item in ids)
            if caption or linked or clean(image.get("alt")):
                figures.append(src)
    chosen = []
    for candidate in [*meta_values(page, "og:image", "twitter:image"), *figures]:
        src = safe_https(candidate, url)
        if not src or stem(src) in {stem(item["url"]) for item in chosen}:
            continue
        credit = credits.get(stem(src)) or page.author or page.sitename
        chosen.append(dict(url=src, credit=credit, kind="photo"))
        if len(chosen) == 3:
            break
    tables = [dict(caption=item["caption"], headers=item["headers"][:8],
                   rows=[row[:8] for row in item["rows"][:12]]) for item in page.tables[:4]]
    return chosen, tables, page


def extract(raw, url):
    html = raw.decode("utf-8", "replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    doc = trafilatura.bare_extraction(html, url=url, with_metadata=True, include_tables=True,
                                     favor_precision=True, deduplicate=True)
    photos, tables, page = photos_from(html, url)
    return dict(title=(getattr(doc, "title", "") or ""), text=(getattr(doc, "text", "") or ""),
                author=(getattr(doc, "author", "") or "") or page.author,
                date=(getattr(doc, "date", "") or ""), sitename=(getattr(doc, "sitename", "") or "") or page.sitename,
                tags=list(getattr(doc, "tags", None) or []), photos=photos, tables=tables)
