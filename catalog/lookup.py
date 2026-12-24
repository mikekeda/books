"""
Look up book details by ISBN in free online catalogs.

Records are edited by the public and some are spam: in December 2026 Open Library's edition record for
"Clean Code" (9780132350884) was an advert. So several records are compared, and a record that lists no
author is only used when nothing better exists.
"""

import json
import logging
import re
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit

import requests
from django.conf import settings
from requests.adapters import HTTPAdapter
from urllib3.util import Retry, parse_url

logger = logging.getLogger(__name__)

OPEN_LIBRARY = "Open Library"
GOOGLE_BOOKS = "Google Books"

# Seconds to connect and to wait for data. Short, because somebody is holding a book and waiting.
TIMEOUT = (3.05, 5)

# Seconds after which a lookup carries on without the catalogs that are still trying.
DEADLINE = 8

# Every request is tried up to three times. Open Library regularly answers 502 for a moment.
RETRY = Retry(
    total=2,
    backoff_factor=0.5,
    status_forcelist=(429, 500, 502, 503, 504),
    respect_retry_after_header=False,
)

# Everything Open Library knows about the book in general, except the lists that repeat a value for each of
# its editions. Those can hold thousands of entries.
WORK_FIELDS = (
    "key,title,subtitle,author_name,author_key,cover_i,edition_count,first_publish_year,language,subject,"
    "number_of_pages_median,ratings_average,ratings_count"
)

MAX_COVER_BYTES = 10 * 1024 * 1024

# Open Library redirects its covers to archive.org and from there to one of its servers.
COVER_HOSTS = ("covers.openlibrary.org", "books.google.com", "archive.org")


@dataclass
class Record:
    """What one catalog says about a book, in our own terms."""

    title: str
    subtitle: str = ""
    authors: list[str] = field(default_factory=list)
    publisher: str = ""
    year: int | None = None
    pages: int | None = None
    cover_url: str = ""
    # False when the details describe the book in general, not the exact edition with this ISBN.
    exact_edition: bool = True
    # The book's page on Google Books, if any of these details came from there.
    google_url: str = ""


@dataclass
class Result:
    """The best record, all original answers by source, and the catalogs that failed to answer."""

    record: Record | None
    raw: dict
    unavailable: list[str]


class CoverAdapter(HTTPAdapter):
    """
    Only connects to the sites that keep covers, also after a redirect.

    Cover addresses come from public records. They must not make our server fetch something else, such as the
    settings of all apps from the server's own metadata service.
    """

    def send(self, request, *args, **kwargs):
        # Read by the same code that makes the connection. Others understand some odd addresses differently.
        host = parse_url(request.url).host or ""
        if not request.url.startswith("https://") or not (host in COVER_HOSTS or host.endswith(".archive.org")):
            raise requests.exceptions.InvalidURL("This isn't the address of a cover.")
        return super().send(request, *args, **kwargs)


def _get(url: str, adapter: type[HTTPAdapter] = HTTPAdapter, **kwargs) -> requests.Response:
    with requests.Session() as session:
        for scheme in ("https://", "http://"):
            session.mount(scheme, adapter(max_retries=RETRY))
        headers = {"User-Agent": "BookCatalog/0.1", **kwargs.pop("headers", {})}
        response = session.get(url, timeout=TIMEOUT, headers=headers, **kwargs)
        response.raise_for_status()
        return response


def _get_json(url: str, params: dict, headers: dict | None = None) -> dict:
    response = _get(url, params=params, headers=headers or {})
    try:
        # PostgreSQL can't store the null character, and it never belongs in a book's details.
        return json.loads(response.text.replace("\\u0000", ""))
    except ValueError as error:
        raise requests.exceptions.InvalidJSONError(f"No JSON from {url}") from error


def download_cover(url: str) -> bytes:
    """Return the image behind a cover address, or raise a RequestException."""
    content = bytearray()
    # Without default=false Open Library answers a missing cover with an empty picture.
    params = {"default": "false"} if "openlibrary" in url else None
    with _get(url, CoverAdapter, params=params, stream=True) as response:
        for chunk in response.iter_content(64 * 1024):
            content += chunk
            if len(content) > MAX_COVER_BYTES:
                raise requests.exceptions.RequestException("The cover is too large.")
    return bytes(content)


def _page_count(value) -> int | None:
    """Accept a number, or a librarian's note: just "272", or "xii, 272 p. ; 25 cm"."""
    if isinstance(value, str):
        numbers = re.findall(r"^\s*([0-9]{1,5})\s*$|\b([0-9]{1,5})\s*(?:p|pp|pages|с|стор)\b", value)
        value = max((int(alone or counted) for alone, counted in numbers), default=0)
    return value if isinstance(value, int) and 0 < value < 100_000 else None


def _year(date: str | None) -> int | None:
    """Catalogs write "2017", "Apr 02, 2017", "07/01/2015" or "2018-Mar-06". Only the year is clear in all of them."""
    match = re.search(r"1[4-9]\d\d|20\d\d", date or "")
    return int(match[0]) if match else None


def _open_library_edition(isbn: str) -> tuple[dict, Record | None]:
    """The exact edition. This is the record that has the title in the language of the printed book."""
    key = f"ISBN:{isbn}"
    params = {"bibkeys": key, "format": "json", "jscmd": "data"}
    raw = _get_json("https://openlibrary.org/api/books", params).get(key, {})
    if not raw.get("title"):
        return raw, None

    cover = raw.get("cover") or {}
    return raw, Record(
        title=raw["title"],
        subtitle=raw.get("subtitle") or "",
        authors=[author["name"] for author in raw.get("authors") or [] if author.get("name")],
        publisher=", ".join(item["name"] for item in raw.get("publishers") or [] if item.get("name")),
        year=_year(raw.get("publish_date")),
        pages=_page_count(raw.get("number_of_pages")) or _page_count(raw.get("pagination")),
        cover_url=cover.get("large") or cover.get("medium") or "",
    )


def _open_library_details(isbn: str) -> tuple[dict, None]:
    """The same edition with language, series, format and more. Only stored for later use."""
    key = f"ISBN:{isbn}"
    params = {"bibkeys": key, "format": "json", "jscmd": "details"}
    return _get_json("https://openlibrary.org/api/books", params).get(key, {}), None


def _open_library_work(isbn: str) -> tuple[dict, Record | None]:
    """The book in general, across editions and translations. Survives a spoiled edition record."""
    raw = _get_json("https://openlibrary.org/search.json", {"isbn": isbn, "fields": WORK_FIELDS, "limit": 10})
    works = [work for work in raw.get("docs", []) if work.get("title") and work.get("author_name")]
    if not works:
        return raw if raw.get("docs") else {}, None

    work = max(works, key=lambda item: item.get("edition_count", 0))
    cover_id = work.get("cover_i")
    return raw, Record(
        title=work["title"],
        subtitle=work.get("subtitle") or "",
        authors=work["author_name"],
        cover_url=f"https://covers.openlibrary.org/b/id/{cover_id}-L.jpg" if cover_id else "",
        exact_edition=False,
    )


def _google_cover(info: dict) -> str:
    """
    The cover at up to 800 pixels wide instead of 128, without the drawn page curl.

    Don't ask for a higher "zoom" instead: for many books that is a picture saying "image not available".
    """
    address = urlsplit(info.get("imageLinks", {}).get("thumbnail", ""))
    if not address.hostname:
        return ""
    query = [(key, value) for key, value in parse_qsl(address.query) if key != "edge"]
    return address._replace(scheme="https", query=urlencode([*query, ("fife", "w800")])).geturl()


def _google_books(isbn: str) -> tuple[dict, Record | None]:
    if not settings.GOOGLE_BOOKS_API_KEY:
        return {}, None

    # The key goes in a header, because addresses end up in logs and error messages.
    raw = _get_json(
        "https://www.googleapis.com/books/v1/volumes",
        {"q": f"isbn:{isbn}"},
        {"X-Goog-Api-Key": settings.GOOGLE_BOOKS_API_KEY},
    )
    for item in raw.get("items", []):
        info = item.get("volumeInfo", {})
        # The search also returns near matches, so check the ISBN itself.
        if info.get("title") and isbn in {entry.get("identifier") for entry in info.get("industryIdentifiers", [])}:
            return item, Record(
                title=info["title"],
                subtitle=info.get("subtitle") or "",
                authors=info.get("authors") or [],
                publisher=info.get("publisher") or "",
                year=_year(info.get("publishedDate")),
                pages=_page_count(info.get("pageCount")),
                cover_url=_google_cover(info),
                google_url=f"https://books.google.com/books?{urlencode({'id': item['id']})}",
            )
    return {}, None


# In order of preference: an exact edition comes before the book in general.
SOURCES = {
    "open_library_edition": (OPEN_LIBRARY, _open_library_edition),
    "google_books": (GOOGLE_BOOKS, _google_books),
    "open_library_work": (OPEN_LIBRARY, _open_library_work),
    "open_library_details": (OPEN_LIBRARY, _open_library_details),
}


def _same_title(one: Record, other: Record) -> bool:
    return one.title.casefold().strip() == other.title.casefold().strip()


def _choose(records: list[Record]) -> Record | None:
    """Pick the most trustworthy of the records, which are in order of preference."""
    # Some good edition records just lack the author. Another record with the same title proves that they aren't spam.
    for record in records:
        if not record.authors:
            twin = next((other for other in records if other.authors and _same_title(record, other)), None)
            if twin:
                record.authors = twin.authors
                record.google_url = record.google_url or twin.google_url

    credible = [record for record in records if record.authors]
    if not credible:
        return records[0] if records else None

    best = credible[0]
    if best.exact_edition:
        # Fill gaps only from another credible record of the same edition, so covers and page counts match.
        for other in credible[1:]:
            if other.exact_edition:
                if other.title.casefold() == f"the {best.title.casefold()}":  # Open Library often leaves it out.
                    best.title, best.google_url = other.title, other.google_url
                for name in ("subtitle", "publisher", "year", "pages", "cover_url"):
                    if not getattr(best, name) and getattr(other, name):
                        setattr(best, name, getattr(other, name))
                        best.google_url = best.google_url or other.google_url
    return best


def lookup(isbn: str) -> Result:
    """
    Ask every catalog about a valid ISBN-13 at the same time and return the best answer.

    `unavailable` lists catalogs that failed to answer, so that an outage isn't mistaken for a missing book.
    """
    pool = ThreadPoolExecutor(max_workers=len(SOURCES))
    futures = {key: pool.submit(fetch, isbn) for key, (_, fetch) in SOURCES.items()}
    wait(futures.values(), timeout=DEADLINE)
    pool.shutdown(wait=False, cancel_futures=True)

    records, raw, unavailable = [], {}, []
    for key, future in futures.items():
        name = SOURCES[key][0]
        try:
            answer, record = future.result(timeout=0)
        except (OSError, ValueError, AttributeError, KeyError, TypeError) as error:
            # Failed requests and timeouts are OSErrors. The others mean an answer without the usual structure.
            logger.warning("%s failed for %s: %r", key, isbn, error)
            if name not in unavailable:
                unavailable.append(name)
            continue
        if answer:
            raw[key] = answer
        if record:
            records.append(record)
    return Result(_choose(records), raw, unavailable)
