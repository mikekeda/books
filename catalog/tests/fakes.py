"""Stand-ins for the online catalogs, so that no test touches the internet."""

from unittest.mock import patch

ISBN = "9780132350884"

EDITION = {
    "title": "Clean Code",
    "authors": [{"name": "Robert C. Martin"}],
    "publishers": [{"name": "Prentice Hall"}],
    "publish_date": "2008",
    "number_of_pages": 431,
    "cover": {"large": "https://covers.openlibrary.org/b/id/1-L.jpg"},
}
SPAM_EDITION = {"title": "Discount Code", "publishers": [{"name": "Discount Code"}], "publish_date": "2026"}
DETAILS = {"details": {"languages": [{"key": "/languages/eng"}], "physical_format": "Paperback"}}
WORK = {"title": "Clean Code (work)", "author_name": ["Robert C. Martin"], "cover_i": 7, "edition_count": 9}
GOOGLE = {
    "title": "Clean Code (Google)",
    "authors": ["Robert C. Martin"],
    "publishedDate": "2009-08-01",
    "pageCount": 464,
    "industryIdentifiers": [{"type": "ISBN_13", "identifier": ISBN}],
    "imageLinks": {"thumbnail": "http://books.google.com/books/content?id=abc&zoom=1&edge=curl&source=gbs_api"},
}


def fake_catalogs(edition=None, works=(), google=(), details=None):
    """Replace all online requests. Pass an exception as an answer to make that catalog fail."""

    def get_json(url, params, _headers=None):
        if "googleapis" in url:
            answer, body = google, lambda: {"items": [{"id": "abc", "volumeInfo": info} for info in google]}
        elif "search.json" in url:
            answer, body = works, lambda: {"docs": list(works)}
        elif params["jscmd"] == "details":
            answer, body = details, lambda: {f"ISBN:{ISBN}": details} if details else {}
        else:
            answer, body = edition, lambda: {f"ISBN:{ISBN}": edition} if edition else {}
        if isinstance(answer, Exception):
            raise answer
        return body()

    return patch("catalog.lookup._get_json", side_effect=get_json)
