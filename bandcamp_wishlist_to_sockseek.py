#!/usr/bin/env python3
"""Export songs and albums from public Bandcamp wishlists as a Sockseek CSV."""

import argparse
import csv
import json
import sys
import time
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


MAX_PAGE_SIZE = 20 * 1024 * 1024
USER_AGENT = "BandcampWishlistToSockseek/1.1"
WISHLIST_ITEMS_API = "https://bandcamp.com/api/fancollection/1/wishlist_items"


@dataclass(frozen=True)
class CsvRow:
    artist: str
    title: str
    album: str


class PageDataParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.blob = None

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "div" and attributes.get("id") == "pagedata":
            self.blob = attributes.get("data-blob")


def is_bandcamp_url(url):
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return (
        parsed.scheme == "https"
        and (host == "bandcamp.com" or host.endswith(".bandcamp.com"))
        and parsed.username is None
        and parsed.password is None
    )


def fetch_html(url, delay, last_request):
    if not is_bandcamp_url(url):
        raise ValueError(f"not an HTTPS Bandcamp URL: {url}")
    wait_for_request(delay, last_request)

    request = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urlopen(request, timeout=30) as response:
            final_url = response.geturl()
            if not is_bandcamp_url(final_url):
                raise ValueError(f"Bandcamp redirected outside bandcamp.com: {final_url}")
            content = response.read(MAX_PAGE_SIZE + 1)
            if len(content) > MAX_PAGE_SIZE:
                raise ValueError(f"Bandcamp page is too large: {url}")
            charset = response.headers.get_content_charset() or "utf-8"
    except HTTPError as error:
        raise RuntimeError(f"Bandcamp returned HTTP {error.code} for {url}") from error
    except URLError as error:
        raise RuntimeError(f"could not fetch {url}: {error.reason}") from error
    last_request[0] = time.monotonic()
    page = content.decode(charset, errors="replace")
    if "client challenge" in page.casefold():
        raise RuntimeError(
            f"Bandcamp showed an anti-bot challenge at {url}; open the wishlist in "
            "a browser and retry later"
        )
    return page


def wait_for_request(delay, last_request):
    if last_request[0] is not None:
        wait = delay - (time.monotonic() - last_request[0])
        if wait > 0:
            time.sleep(wait)


def fetch_wishlist_batch(fan_id, token, count, referer, delay, last_request):
    wait_for_request(delay, last_request)
    payload = json.dumps({
        "fan_id": fan_id,
        "older_than_token": token,
        "count": count,
    }).encode("utf-8")
    request = Request(
        WISHLIST_ITEMS_API,
        data=payload,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Referer": referer,
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urlopen(request, timeout=30) as response:
            content = response.read(MAX_PAGE_SIZE + 1)
            if len(content) > MAX_PAGE_SIZE:
                raise ValueError("Bandcamp wishlist response is too large")
            if "json" not in response.headers.get("Content-Type", "").lower():
                raise RuntimeError(
                    "Bandcamp returned a non-JSON wishlist response; it may be showing "
                    "an anti-bot challenge"
                )
    except HTTPError as error:
        raise RuntimeError(
            f"Bandcamp returned HTTP {error.code} for its wishlist API"
        ) from error
    except URLError as error:
        raise RuntimeError(f"could not fetch Bandcamp wishlist items: {error.reason}") from error
    last_request[0] = time.monotonic()
    try:
        data = json.loads(content)
    except json.JSONDecodeError as error:
        raise ValueError(f"Bandcamp returned invalid wishlist JSON: {error}") from error
    if not isinstance(data, dict):
        raise ValueError("Bandcamp returned an unexpected wishlist API response")
    return data


def read_page_data(page, url):
    parser = PageDataParser()
    parser.feed(page)
    if parser.blob is None:
        if "client challenge" in page.casefold():
            raise RuntimeError(
                f"Bandcamp showed an anti-bot challenge at {url}; open the wishlist in "
                "a browser and retry later"
            )
        raise ValueError(f"no Bandcamp wishlist data found at {url}")
    try:
        data = json.loads(parser.blob)
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid wishlist data at {url}: {error}") from error
    if not isinstance(data, dict):
        raise ValueError(f"unexpected wishlist data at {url}")
    return data


def parse_wishlist_items(wishlist, url):
    if isinstance(wishlist, dict):
        items = list(wishlist.values())
    elif isinstance(wishlist, list):
        items = wishlist
    else:
        raise ValueError(f"no public wishlist items found at {url}")

    result = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError(f"unexpected wishlist item at {url}")
        item_url = item.get("item_url") or item.get("url")
        artist = item.get("band_name")
        title = item.get("item_title")
        if not all(isinstance(value, str) and value.strip() for value in (item_url, artist, title)):
            raise ValueError(f"wishlist item is missing its URL, artist, or title at {url}")
        if not is_bandcamp_url(item_url):
            raise ValueError(f"wishlist item has a non-Bandcamp URL: {item_url}")
        item_type = item.get("item_type")
        path = urlparse(item_url).path
        if item_type in ("album", "a") or (
            item_type not in ("track", "t") and path.startswith("/album/")
        ):
            result.append(CsvRow(artist.strip(), "", title.strip()))
        elif item_type in ("track", "t") or (
            item_type not in ("album", "a") and path.startswith("/track/")
        ):
            album = item.get("album_title") or ""
            if not isinstance(album, str):
                raise ValueError(f"wishlist item has an invalid album title at {url}")
            result.append(CsvRow(artist.strip(), title.strip(), album.strip()))
        else:
            print(
                f"warning: skipping unsupported wishlist item {title!r} "
                f"({item_type!r}) from {url}",
                file=sys.stderr,
            )
    return result


def read_wishlist_items(page, url):
    data = read_page_data(page, url)
    item_cache = data.get("item_cache")
    wishlist = item_cache.get("wishlist") if isinstance(item_cache, dict) else None
    return parse_wishlist_items(wishlist, url)


def read_all_wishlist_items(page, url, delay, last_request):
    data = read_page_data(page, url)
    item_cache = data.get("item_cache")
    wishlist = item_cache.get("wishlist") if isinstance(item_cache, dict) else None
    items = parse_wishlist_items(wishlist, url)

    wishlist_data = data.get("wishlist_data")
    if not isinstance(wishlist_data, dict):
        return items
    item_count = wishlist_data.get("item_count", len(items))
    if not isinstance(item_count, int) or item_count < len(items):
        raise ValueError(f"invalid wishlist item count at {url}")
    if item_count == len(items):
        return items

    fan_data = data.get("fan_data")
    fan_id = fan_data.get("fan_id") if isinstance(fan_data, dict) else None
    token = wishlist_data.get("last_token")
    batch_size = wishlist_data.get("batch_size")
    if not isinstance(fan_id, int) or not isinstance(token, str) or not token:
        raise ValueError(f"wishlist pagination data is incomplete at {url}")
    if not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError(f"invalid wishlist batch size at {url}")

    while len(items) < item_count:
        batch = fetch_wishlist_batch(fan_id, token, batch_size, url, delay, last_request)
        batch_items = batch.get("items")
        next_token = batch.get("last_token")
        more_available = batch.get("more_available")
        if not isinstance(batch_items, list) or not isinstance(more_available, bool):
            raise ValueError(f"unexpected wishlist API response for {url}")
        if batch_items:
            items.extend(parse_wishlist_items(batch_items, url))
        if not more_available:
            break
        if not isinstance(next_token, str) or not next_token or next_token == token:
            raise ValueError(f"wishlist pagination did not advance at {url}")
        token = next_token

    if len(items) < item_count:
        raise RuntimeError(
            f"Bandcamp returned {len(items)} of {item_count} wishlist items for {url}"
        )
    return items


def normalized(text):
    return " ".join(text.casefold().split())


def export_wishlists(urls, output, delay):
    last_request = [None]
    rows = []
    for url in urls:
        page = fetch_html(url, delay, last_request)
        rows.extend(read_all_wishlist_items(page, url, delay, last_request))

    unique_rows = []
    seen_rows = set()
    for row in rows:
        key = (normalized(row.artist), normalized(row.title), normalized(row.album))
        if key not in seen_rows:
            seen_rows.add(key)
            unique_rows.append(row)

    if not unique_rows:
        raise ValueError("no songs or albums were found in the supplied wishlists")

    output_path = Path(output)
    with output_path.open("w", encoding="utf-8", newline="") as csv_file:
        writer = csv.DictWriter(csv_file, fieldnames=("Artist", "Title", "Album"))
        writer.writeheader()
        writer.writerows(
            {"Artist": row.artist, "Title": row.title, "Album": row.album}
            for row in unique_rows
        )
    return len(unique_rows)


def main():
    parser = argparse.ArgumentParser(
        description="Export songs and albums from public Bandcamp fan wishlists."
    )
    parser.add_argument("urls", nargs="+", help="public Bandcamp fan wishlist URL(s)")
    parser.add_argument(
        "-o", "--output", default="sockseek.csv", help="output CSV path (default: sockseek.csv)"
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=3.0,
        help="minimum seconds between Bandcamp requests (default: 3)",
    )
    args = parser.parse_args()
    if args.delay < 0:
        parser.error("--delay must be zero or greater")
    try:
        count = export_wishlists(args.urls, args.output, args.delay)
    except (OSError, RuntimeError, ValueError) as error:
        parser.error(str(error))
    print(f"Wrote {count} songs and albums to {args.output}")


if __name__ == "__main__":
    main()
