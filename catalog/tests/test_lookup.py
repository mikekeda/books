"""Tests for the online lookup."""

import io
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import requests
from django.test import SimpleTestCase, override_settings

from catalog.lookup import _get_json, download_cover, lookup
from catalog.tests.fakes import DETAILS, EDITION, GOOGLE, ISBN, SPAM_EDITION, WORK, fake_catalogs


@override_settings(GOOGLE_BOOKS_API_KEY="test-key")
class LookupTest(SimpleTestCase):
    """lookup() combines what the catalogs say into one trustworthy answer."""

    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)

    def test_exact_edition_wins(self):
        """The printed edition is preferred, so a translation keeps its own title."""
        with fake_catalogs(edition=EDITION, works=[WORK], google=[GOOGLE]):
            result = lookup(ISBN)
        self.assertEqual(result.record.title, "Clean Code")
        self.assertEqual(result.record.pages, 431)
        self.assertTrue(result.record.exact_edition)
        self.assertEqual(result.unavailable, [])

    def test_all_original_answers_are_returned(self):
        """Including those that weren't used for the details."""
        with fake_catalogs(edition=EDITION, works=[WORK], google=[GOOGLE], details=DETAILS):
            raw = lookup(ISBN).raw
        self.assertEqual(
            raw,
            {
                "open_library_edition": EDITION,
                "open_library_details": DETAILS,
                "open_library_work": {"docs": [WORK]},
                "google_books": {"id": "abc", "volumeInfo": GOOGLE},
            },
        )

    def test_page_count_from_a_note(self):
        """Many Open Library records only have the librarian's note."""
        bare = {key: value for key, value in EDITION.items() if key != "number_of_pages"}
        for note, expected in (
            ("272", 272),
            ("xii, 304 pages ; 25 cm", 304),
            ("431 с.", 431),
            ("1 volume ; 25 cm", None),
        ):
            with self.subTest(note=note), fake_catalogs(edition={**bare, "pagination": note}):
                self.assertEqual(lookup(ISBN).record.pages, expected)

    def test_year_from_a_date(self):
        """Every catalog writes dates in its own way."""
        for date, expected in (
            ("2008", 2008),
            ("Apr 02, 2017", 2017),
            ("07/01/2015", 2015),
            ("n.d.", None),
            ("", None),
        ):
            with self.subTest(date=date), fake_catalogs(edition={**EDITION, "publish_date": date}):
                self.assertEqual(lookup(ISBN).record.year, expected)

    def test_missing_article_comes_from_google(self):
        """Open Library often has "God Equation" for "The God Equation"."""
        with fake_catalogs(edition=EDITION, google=[{**GOOGLE, "title": "The Clean Code"}]):
            record = lookup(ISBN).record
        self.assertEqual((record.title, record.pages, bool(record.google_url)), ("The Clean Code", 431, True))

    def test_gaps_filled_from_same_edition_only(self):
        """A missing cover comes from Google's record of the same ISBN, never from the general record."""
        bare = {key: value for key, value in EDITION.items() if key not in ("cover", "number_of_pages", "publish_date")}
        with fake_catalogs(edition=bare, works=[WORK], google=[GOOGLE]):
            record = lookup(ISBN).record
        self.assertEqual(record.title, "Clean Code")
        self.assertEqual((record.pages, record.year), (464, 2009))
        self.assertEqual(
            record.cover_url, "https://books.google.com/books/content?id=abc&zoom=1&source=gbs_api&fife=w800"
        )
        with fake_catalogs(edition=bare, works=[WORK]):
            self.assertEqual(lookup(ISBN).record.cover_url, "")

    def test_google_is_credited_only_when_used(self):
        """Its rules require a link to the book's page next to its details."""
        page = "https://books.google.com/books?id=abc"
        without_cover = {key: value for key, value in EDITION.items() if key != "cover"}
        for edition, expected in ((None, page), (without_cover, page), ({**EDITION, "subtitle": "A Handbook"}, "")):
            with self.subTest(edition=edition), fake_catalogs(edition=edition, google=[GOOGLE]):
                self.assertEqual(lookup(ISBN).record.google_url, expected)

    def test_spam_edition_is_passed_over(self):
        """A record without an author loses to any record that has one, and adds nothing to it."""
        with fake_catalogs(edition=SPAM_EDITION, works=[WORK]):
            record = lookup(ISBN).record
        self.assertEqual(record.title, "Clean Code (work)")
        self.assertEqual(record.publisher, "")
        self.assertFalse(record.exact_edition)

    def test_edition_that_only_lacks_the_author(self):
        """The title shows that it is the right book, so its details are used and nobody has to check them."""
        with fake_catalogs(edition={**EDITION, "authors": []}, works=[{**WORK, "title": "clean code"}]):
            record = lookup(ISBN).record
        self.assertEqual((record.title, record.authors, record.pages), ("Clean Code", ["Robert C. Martin"], 431))
        self.assertTrue(record.exact_edition)

    def test_google_near_match_is_ignored(self):
        """Google also returns books with other ISBNs."""
        other = {**GOOGLE, "industryIdentifiers": [{"type": "ISBN_13", "identifier": "9780306406157"}]}
        with fake_catalogs(google=[other]):
            self.assertIsNone(lookup(ISBN).record)

    def test_outage_is_not_a_missing_book(self):
        """A catalog that fails is reported, and the others are still used."""
        down = requests.exceptions.ConnectionError()
        with fake_catalogs(edition=down, works=down, details=down, google=[GOOGLE]):
            result = lookup(ISBN)
        self.assertEqual(result.record.title, "Clean Code (Google)")
        self.assertEqual(result.unavailable, ["Open Library"])
        with fake_catalogs():
            result = lookup(ISBN)
        self.assertEqual((result.record, result.unavailable), (None, []))

    def test_malformed_answer_is_an_outage_of_that_catalog(self):
        """Empty fields are fine. Anything stranger must not take the other catalogs' answers down with it."""
        empty = {**EDITION, "subtitle": None, "publishers": None, "cover": None}
        with fake_catalogs(edition=empty):
            self.assertEqual(lookup(ISBN).record.publisher, "")
        with fake_catalogs(edition={**EDITION, "authors": "Robert"}, google=[GOOGLE]):
            result = lookup(ISBN)
        self.assertEqual((result.record.title, result.unavailable), ("Clean Code (Google)", ["Open Library"]))

    def test_nobody_waits_for_a_hanging_catalog(self):
        """After the deadline the lookup carries on with what it has."""
        with fake_catalogs(edition=EDITION) as get_json, patch("catalog.lookup.DEADLINE", 0.2):
            answer = get_json.side_effect

            def hang_on_details(url, params, headers=None):
                if params.get("jscmd") == "details":
                    time.sleep(1)
                return answer(url, params, headers)

            get_json.side_effect = hang_on_details
            started = time.monotonic()
            result = lookup(ISBN)
        self.assertLess(time.monotonic() - started, 0.8)
        self.assertEqual((result.record.title, result.unavailable), ("Clean Code", ["Open Library"]))

    @override_settings(GOOGLE_BOOKS_API_KEY="")
    def test_google_is_skipped_without_a_key(self):
        """No key means no request at all."""
        with fake_catalogs(edition=EDITION) as get_json:
            lookup(ISBN)
        self.assertFalse([call for call in get_json.call_args_list if "googleapis" in call.args[0]])


class RetryTest(SimpleTestCase):
    """Requests against a real local server that misbehaves on purpose."""

    def serve(self, *answers):
        """Start a server that gives these (status, body) answers in turn. Returns its address and a request log."""
        remaining, log = list(answers), []

        class Handler(BaseHTTPRequestHandler):
            """Answers from the list and repeats the last one."""

            def do_GET(self):  # pylint: disable=invalid-name
                """Send the next answer."""
                log.append(self.path)
                status, body = remaining.pop(0) if len(remaining) > 1 else remaining[0]
                self.send_response(status)
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):  # pylint: disable=arguments-differ
                """Keep the test output clean."""

        server = HTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}/", log

    def test_recovers_from_two_failures(self):
        """Two errors in a row are survived without anyone noticing."""
        url, log = self.serve((502, b"offline"), (503, b"busy"), (200, b'{"title": "a\\u0000b"}'))
        self.assertEqual(_get_json(url, {}), {"title": "ab"})
        self.assertEqual(len(log), 3)

    def test_gives_up_after_three_tries(self):
        """A lasting outage becomes one clear error."""
        url, log = self.serve((502, b"offline"))
        with self.assertRaises(requests.exceptions.RequestException):
            _get_json(url, {})
        self.assertEqual(len(log), 3)

    def test_pages_instead_of_json(self):
        """An error page sent with a success status counts as a failure too."""
        url, _ = self.serve((200, b"<html>"))
        with self.assertRaises(requests.exceptions.RequestException):
            _get_json(url, {})

    def test_covers_only_come_from_cover_sites(self):
        """Neither an odd address nor a redirect gets our server to fetch something else."""
        url, log = self.serve((200, b"secret"))
        inside = url.removeprefix("http://").rstrip("/")
        for address in (
            url,
            f"https://{inside}/",
            f"http://{inside}\\@covers.openlibrary.org/1.jpg",
            f"https://{inside}\\@covers.openlibrary.org/1.jpg",
            f"https://covers.openlibrary.org@{inside}/1.jpg",
            "https://covers.openlibrary.org.example.com/1.jpg",
            "https://notarchive.org/1.jpg",
            "http://covers.openlibrary.org/1.jpg",
            "https://[broken/1.jpg",
        ):
            with self.subTest(address), self.assertRaises(requests.exceptions.InvalidURL):
                download_cover(address)

        def answer(status, body=b"", **headers):
            response = requests.Response()
            response.status_code, response.raw = status, io.BytesIO(body)
            response.headers.update(headers)
            return response

        def send(_adapter, request, **_kwargs):
            response = answers.pop(0)
            response.url, response.request = request.url, request
            return response

        with patch("requests.adapters.HTTPAdapter.send", autospec=True, side_effect=send):
            answers = [answer(302, Location="https://ia800.us.archive.org/1.jpg"), answer(200, b"picture")]
            self.assertEqual(download_cover("https://covers.openlibrary.org/1.jpg"), b"picture")
            answers = [answer(302, Location=url), answer(200, b"secret")]
            with self.assertRaises(requests.exceptions.InvalidURL):
                download_cover("https://covers.openlibrary.org/1.jpg")
        self.assertEqual(log, [])
