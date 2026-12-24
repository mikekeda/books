"""Tests for the catalog: saved books, separate users and covers."""

import io
import logging
import tempfile
from datetime import timedelta
from unittest.mock import patch

import requests
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from PIL import Image

from catalog.forms import BookForm
from catalog.lookup import download_cover, lookup
from catalog.models import Book, LibraryEntry
from catalog.tests.fakes import DETAILS, EDITION, GOOGLE, ISBN, SPAM_EDITION, WORK, fake_catalogs


def picture(size=(600, 900), image_format="JPEG", **options) -> bytes:
    """An image file."""
    output = io.BytesIO()
    Image.new("RGB", size, "#1f5f4a").save(output, image_format, **options)
    return output.getvalue()


@override_settings(
    GOOGLE_BOOKS_API_KEY="",
    # So that the tests also pass with debug off.
    SECURE_SSL_REDIRECT=False,
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    },
)
class CatalogTestCase(TestCase):
    """Two users with separate libraries. Ann is logged in."""

    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        media = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(media.cleanup)
        settings = override_settings(MEDIA_ROOT=media.name)
        settings.enable()
        self.addCleanup(settings.disable)
        # No cover is ever downloaded, unless a test says what the download returns.
        download = patch(
            "catalog.covers.download_cover", side_effect=requests.exceptions.ConnectionError("no internet in tests")
        )
        self.download = download.start()
        self.addCleanup(download.stop)

        self.ann = get_user_model().objects.create_user("ann")
        self.bob = get_user_model().objects.create_user("bob")
        self.client.force_login(self.ann)

    def scan(self, isbn=ISBN):
        """Scan a barcode."""
        return self.client.post(reverse("scan_isbn"), {"isbn": isbn})

    def give(self, user, **details):
        """Put a new book into a user's library."""
        book = Book.objects.create(**{"title": "A book", **details})
        LibraryEntry.objects.create(user=user, book=book)
        return book


class ScanTest(CatalogTestCase):
    """Scanning a book: our own catalog comes first."""

    def test_scanning_adds_the_book(self):
        """At once, with its details and the original answers for later."""
        with fake_catalogs(edition=EDITION, works=[WORK], details=DETAILS):
            answer = self.scan("0-13-235088-2").json()
        self.assertEqual(answer["book"]["title"], "Clean Code")
        self.assertTrue(answer["added"])
        book = self.ann.entries.get().book
        self.assertEqual((book.isbn, book.authors, book.pages), (ISBN, ["Robert C. Martin"], 431))
        self.assertEqual(book.api_data["open_library_details"], DETAILS)
        self.assertEqual(book.api_data["open_library_work"], {"docs": [WORK]})
        self.assertIsNotNone(book.api_fetched_at)

    def test_scanning_again_and_undo(self):
        """The second scan changes nothing and says so. Undo only affects the user's own library."""
        book = self.give(self.bob, isbn=ISBN)
        self.assertEqual([self.scan().json()["added"] for _ in range(2)], [True, False])
        self.assertEqual(self.ann.entries.count(), 1)

        undo_url = self.scan().json()["book"]["undo_url"]
        self.assertEqual(self.client.post(undo_url).json(), {"removed": True})
        self.assertEqual((self.ann.entries.count(), self.bob.entries.count()), (0, 1))
        self.assertEqual(self.client.post(undo_url).status_code, 404)
        self.assertTrue(Book.objects.filter(pk=book.pk).exists())

    def test_known_book_needs_no_request(self):
        """Not for the same user, and not for anyone else."""
        with fake_catalogs(edition=EDITION):
            self.scan()
        with fake_catalogs(edition=EDITION) as get_json:
            self.assertEqual(self.scan().json()["book"]["title"], "Clean Code")
            self.client.force_login(self.bob)
            self.assertEqual(self.scan().json()["book"]["title"], "Clean Code")
        get_json.assert_not_called()

    def test_doubtful_book_is_looked_up_again_until_someone_has_it(self):
        """During an outage we may only learn about another edition. That must not stick."""
        with fake_catalogs(edition=requests.exceptions.ConnectionError(), works=[WORK]):
            answer = self.scan().json()
        self.assertIn("another edition", answer["book"]["warning"])
        self.client.post(answer["book"]["undo_url"])
        with fake_catalogs(edition=EDITION, works=[WORK]):
            book = self.scan().json()["book"]
        self.assertEqual((book["title"], book["warning"]), ("Clean Code", ""))
        self.assertEqual(Book.objects.count(), 1)

        Book.objects.update(needs_check=True, title="Corrected by hand")
        with fake_catalogs(edition=EDITION) as get_json:
            self.assertEqual(self.scan().json()["book"]["title"], "Corrected by hand")
        get_json.assert_not_called()

    def test_outage_is_made_up_for_later(self):
        """Gaps are filled once the catalog is back. Corrections made by hand in the meantime stay."""
        down = requests.exceptions.ConnectionError()
        with override_settings(GOOGLE_BOOKS_API_KEY="test-key"):
            with fake_catalogs(edition=down, works=down, details=down, google=[{**GOOGLE, "pageCount": 0}]):
                url = self.scan().json()["book"]["complete_url"]
            Book.objects.update(title="My title")
            with fake_catalogs(edition=EDITION, details=DETAILS, google=[GOOGLE]) as get_json:
                self.client.post(url)
                get_json.assert_not_called()  # Not again so soon.
                Book.objects.update(api_fetched_at=timezone.now() - timedelta(hours=1))
                self.client.post(url)
        book = Book.objects.get()
        self.assertEqual((book.title, book.pages, book.publisher), ("My title", 431, "Prentice Hall"))
        self.assertEqual(book.api_data["open_library_details"], DETAILS)
        self.assertEqual(book.unavailable_sources, [])

    def test_doubtful_details_are_replaced_later(self):
        """Even though the scan already put the book into a library."""
        with fake_catalogs(edition=requests.exceptions.ConnectionError(), works=[WORK]):
            url = self.scan().json()["book"]["complete_url"]
        Book.objects.update(api_fetched_at=timezone.now() - timedelta(hours=1))
        with fake_catalogs(edition=EDITION, works=[WORK]):
            self.client.post(url)
        book = Book.objects.get()
        self.assertEqual((book.title, book.needs_check), ("Clean Code", False))

    def test_no_cover_of_another_edition_after_an_outage(self):
        """While only the general record is known, its cover is shown but not kept."""
        self.download.side_effect = None
        self.download.return_value = picture()
        with fake_catalogs(edition=requests.exceptions.ConnectionError(), works=[WORK]):
            url = self.scan().json()["book"]["complete_url"]
            self.client.post(url)
        self.assertFalse(Book.objects.get().cover)
        self.assertTrue(Book.objects.get().cover_src)
        Book.objects.update(api_fetched_at=timezone.now() - timedelta(hours=1))
        with fake_catalogs(edition=EDITION, works=[WORK]):
            self.client.post(url)
        book = Book.objects.get()
        self.assertTrue(book.cover)
        self.download.assert_called_once_with(book.cover_url)

    def test_correction_during_a_lookup_stays(self):
        """Two people scan the same new book. One is done with correcting it before the other lookup ends."""
        with fake_catalogs(edition=EDITION) as get_json:
            answer = get_json.side_effect

            def corrected_meanwhile(isbn):
                self.give(self.bob, isbn=isbn, title="Corrected")
                get_json.side_effect = answer
                return lookup(isbn)

            with patch("catalog.services.lookup", side_effect=corrected_meanwhile):
                self.assertEqual(self.scan().json()["book"]["title"], "Corrected")

    def test_record_without_author_is_flagged(self):
        """It may be spam."""
        with fake_catalogs(edition=SPAM_EDITION):
            self.assertIn("No author", self.scan().json()["book"]["warning"])

    def test_google_credit_is_shown(self):
        """On the scan page and on the book's own page, but not for books from elsewhere."""
        with override_settings(GOOGLE_BOOKS_API_KEY="test-key"), fake_catalogs(google=[GOOGLE]):
            self.assertEqual(self.scan().json()["book"]["google_url"], "https://books.google.com/books?id=abc")
        book = self.ann.entries.get().book
        self.assertContains(self.client.get(reverse("book", args=[book.pk])), "Powered by Google")
        other = self.give(self.ann)
        self.assertNotContains(self.client.get(reverse("book", args=[other.pk])), "Powered by Google")

    def test_missing_book(self):
        """Nothing is saved, and an outage is told apart from a book that doesn't exist."""
        with fake_catalogs():
            answer = self.scan().json()
        self.assertEqual((answer["book"], answer["unavailable"]), (None, []))
        self.assertEqual(answer["by_hand_url"], f"/books/new/?isbn={ISBN}")
        with fake_catalogs(edition=requests.exceptions.ConnectionError()):
            self.assertEqual(self.scan().json()["unavailable"], ["Open Library"])
        self.assertFalse(Book.objects.exists())

    def test_bad_isbn(self):
        """A readable error and no request."""
        with fake_catalogs() as get_json:
            response = self.scan("123")
        self.assertEqual(response.status_code, 400)
        self.assertIn("10 or 13 digits", response.json()["error"])
        get_json.assert_not_called()


class LibraryTest(CatalogTestCase):
    """Every user has their own library."""

    def test_login_is_required_everywhere(self):
        """Nothing but the login page is open."""
        book = self.give(self.ann)
        self.client.logout()
        for name in ("library", "scan", "new_book", "password"):
            self.assertRedirects(self.client.get(reverse(name)), f"{reverse('login')}?next={reverse(name)}")
        for name in ("book", "edit_book"):
            self.assertEqual(self.client.get(reverse(name, args=[book.pk])).status_code, 302)
        for name in ("undo_scan", "edit_book", "change_cover", "complete_book", "confirm_book", "remove_book"):
            self.assertIn(reverse("login"), self.client.post(reverse(name, args=[book.pk])).url)
        self.assertIn(reverse("login"), self.scan().url)
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        self.assertEqual(LibraryEntry.objects.count(), 1)

    def test_other_libraries_are_out_of_reach(self):
        """Ann can't see, change or remove what only Bob has."""
        book = self.give(self.bob, title="Bob's secret book")
        self.assertNotContains(self.client.get(reverse("library")), "secret")
        self.assertNotContains(self.client.get(reverse("library"), {"q": "secret"}), "Bob&#x27;s")
        for name in ("book", "edit_book"):
            self.assertEqual(self.client.get(reverse(name, args=[book.pk])).status_code, 404)
        for name in ("undo_scan", "edit_book", "change_cover", "complete_book", "confirm_book", "remove_book"):
            response = self.client.post(reverse(name, args=[book.pk]), {"title": "Mine now"})
            self.assertEqual(response.status_code, 404)
        book.refresh_from_db()
        self.assertEqual(book.title, "Bob's secret book")
        self.assertTrue(LibraryEntry.objects.filter(user=self.bob, book=book).exists())

    def test_remove(self):
        """It leaves the other library and the shared details alone."""
        book = self.give(self.bob, isbn=ISBN)
        self.scan()
        self.assertRedirects(self.client.post(reverse("remove_book", args=[book.pk])), reverse("library"))
        self.assertEqual((self.ann.entries.count(), self.bob.entries.count()), (0, 1))

    def test_search(self):
        """By title, author or ISBN, in any order and case, also in Ukrainian."""
        self.give(self.ann, title="Гобіт, або Туди і звідти", authors=["Дж. Р. Р. Толкін"], isbn="9786176642145")
        self.give(self.ann, title="Clean Code", authors=["Robert C. Martin"], isbn=ISBN)
        for query, expected in (
            ("гобіт", ["Гобіт, або Туди і звідти"]),
            ("ТОЛКІН туди", ["Гобіт, або Туди і звідти"]),
            ("martin code", ["Clean Code"]),
            ("978-0-13", ["Clean Code"]),
            ("0-13-235088-2", ["Clean Code"]),
            ("978 0 13 235088 4", ["Clean Code"]),
            ("martin гобіт", []),
            ("clean - code", ["Clean Code"]),
            ("", ["Clean Code", "Гобіт, або Туди і звідти"]),
        ):
            with self.subTest(query=query):
                page = self.client.get(reverse("library"), {"q": query}).context["page"]
                self.assertEqual([entry.book.title for entry in page], expected)

    def test_search_ignores_the_kind_of_apostrophe(self):
        """Books print one kind and phones type another. The letter ї can also be stored in two ways."""
        self.give(self.ann, title="Комп\u2019ютерна графіка", authors=["Мар\u02bcяна Їжак"])
        for query in (
            "комп'ютерна",
            "КОМП\u02bcЮТЕРНА",
            "мар\u2018яна",
            "\u0406\u0308жак".replace("\u0406", "І"),
            "\u0457жак",
        ):
            with self.subTest(query=query):
                self.assertEqual(self.client.get(reverse("library"), {"q": query}).context["page"].paginator.count, 1)

    def titles(self, **params):
        """What the library page lists, in order."""
        return [entry.book.title for entry in self.client.get(reverse("library"), params).context["page"]]

    def test_sorting(self):
        """Both alphabets, whatever the case, and authors by their surname."""
        for title, authors in (
            ("zebra", ["Ann Young"]),
            ("Їжак", []),
            ("Apple", ["Zoe Adams"]),
            ("Зірка", ["Леся Гук"]),
        ):
            self.give(self.ann, title=title, authors=authors)
        self.assertEqual(self.titles(), ["Зірка", "Apple", "Їжак", "zebra"])
        self.assertEqual(self.titles(sort="nonsense"), self.titles())
        self.assertEqual(self.titles(sort="title"), ["Apple", "zebra", "Зірка", "Їжак"])
        self.assertEqual(self.titles(sort="author"), ["Apple", "zebra", "Зірка", "Їжак"])

    def test_doubtful_books_can_be_found(self):
        """Scanning adds them without a question, so there has to be a way back to them."""
        self.give(self.ann, title="Fine")
        self.assertNotContains(self.client.get(reverse("library")), "Needs checking")
        self.give(self.ann, title="Doubtful", needs_check=True)
        self.give(self.bob, title="Bob's", needs_check=True)
        self.assertContains(self.client.get(reverse("library")), "Needs checking (1)")
        self.assertEqual(self.titles(check=1), ["Doubtful"])

    def test_checking_doubtful_books(self):
        """Confirming or correcting one leads to the next, and after the last one to the book itself."""
        first, second = (self.give(self.ann, title=title, needs_check=True) for title in ("First", "Second"))
        response = self.client.post(reverse("confirm_book", args=[first.pk]))
        self.assertRedirects(response, f"{reverse('library')}?check=1")
        self.assertEqual(self.titles(check=1), ["Second"])
        response = self.client.post(reverse("edit_book", args=[second.pk]), {"title": "Corrected"})
        self.assertRedirects(response, reverse("book", args=[second.pk]))
        self.assertContains(self.client.get(reverse("library"), {"check": 1}), "Nothing left to check")

    def test_search_the_way_people_type(self):
        """Initials with or without dots, and title and subtitle as our own pages write them."""
        self.give(self.ann, title="The Hobbit", authors=["J. R. R. Tolkien"])
        self.give(self.ann, title="Clean Code", subtitle="A Handbook", authors=["Robert C. Martin"])
        self.give(self.ann, title="Slaughterhouse Five", authors=["Kurt Vonnegut Jr."])
        for query, title in (
            ("jrr tolkien", "The Hobbit"),
            ("J.R.R. Tolkien", "The Hobbit"),
            ("tolkien, j. r. r.", "The Hobbit"),
            ("Clean Code: A Handbook", "Clean Code"),
            ("slaughterhouse-five", "Slaughterhouse Five"),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.titles(q=query), [title])
        self.assertEqual(self.titles(q="..."), self.titles())

    def test_sorting_is_remembered(self):
        """Also after going to another page and back."""
        for title in ("A", "C", "B"):
            self.give(self.ann, title=title)
        self.titles(sort="title")
        self.assertEqual(self.titles(), ["A", "B", "C"])

    def test_count_of_a_search(self):
        """The heading says how many were found, not only how many there are."""
        self.give(self.ann, title="One")
        self.give(self.ann, title="Two")
        self.assertContains(self.client.get(reverse("library"), {"q": "two"}), "1 of 2")
        self.assertEqual(len(self.client.get(reverse("library"), {"q": "a " * 2000}).context["query"]), 100)

    def test_pages_render(self):
        """Pages that no other test opens."""
        self.assertContains(self.client.get(reverse("scan"), {"isbn": ISBN}), f'value="{ISBN}"')
        self.assertContains(self.client.get(reverse("account")), "ann")
        self.assertContains(self.client.get("/books/999/"), "no longer in your books", status_code=404)

    def test_by_hand_with_a_known_isbn(self):
        """Leads to the page that adds the book we already know."""
        self.give(self.bob, isbn=ISBN)
        response = self.client.post(reverse("new_book"), {"title": "Clean Code", "isbn": ISBN})
        self.assertContains(response, f'<a href="{reverse("scan")}?isbn={ISBN}">')

    def test_expired_login(self):
        """Pages come back after the login. Addresses that only accept forms don't, because they'd show an error."""
        book = self.give(self.ann)
        self.client.logout()
        page = reverse("book", args=[book.pk])
        self.assertRedirects(self.client.get(page), f"{reverse('login')}?next={page}")
        self.assertRedirects(self.client.post(reverse("remove_book", args=[book.pk])), reverse("login"))

    def test_password_change_is_confirmed(self):
        """Django's own view says nothing."""
        self.ann.set_password("old-Pass-93")
        self.ann.save()
        self.client.force_login(self.ann)
        data = {"old_password": "old-Pass-93", "new_password1": "new-Pass-47", "new_password2": "new-Pass-47"}
        self.assertContains(self.client.post(reverse("password"), data, follow=True), "Password changed.")

    def test_admin_follows_the_same_rules(self):
        """Names with a comma stay whole and ISBNs are stored in one form."""
        self.client.force_login(get_user_model().objects.create_superuser("root"))
        data = {"title": "Strength to Love", "authors": "Martin Luther King, Jr.", "isbn": "0-306-40615-2"}
        self.client.post(reverse("admin:catalog_book_add"), data)
        book = Book.objects.get()
        self.assertEqual((book.authors, book.isbn), (["Martin Luther King, Jr."], "9780306406157"))
        self.assertContains(self.client.get(reverse("admin:catalog_book_change", args=[book.pk])), "Strength to Love")

    def test_add_by_hand(self):
        """With several authors and an ISBN typed the way it is printed."""
        data = {"title": "Seven Myths", "authors": "Rob Dix\r\nSomeone Else\r\n", "isbn": "978-1-80494-562-9"}
        response = self.client.post(reverse("new_book"), data)
        book = Book.objects.get()
        self.assertRedirects(response, reverse("book", args=[book.pk]))
        self.assertEqual((book.isbn, book.authors), ("9781804945629", ["Rob Dix", "Someone Else"]))
        self.assertEqual(self.ann.entries.get().book, book)

        self.assertContains(self.client.post(reverse("new_book"), data), "We already know this book")
        self.assertContains(self.client.post(reverse("new_book"), {**data, "isbn": "123"}), "10 or 13 digits")
        for _ in range(2):  # Many books without an ISBN can exist.
            self.client.post(reverse("new_book"), {"title": "Old book"})
        self.assertEqual(Book.objects.filter(isbn=None).count(), 2)

    def test_edit_clears_the_warning(self):
        """Saving means that a person compared the details with the book. The ISBN stays as it is."""
        book = self.give(self.ann, isbn=ISBN, needs_check=True, api_data={"source": 1})
        self.assertContains(self.client.get(reverse("edit_book", args=[book.pk])), "No author is listed")
        self.client.post(reverse("edit_book", args=[book.pk]), {"title": "Right", "isbn": "9780306406157"})
        book.refresh_from_db()
        self.assertEqual(
            (book.title, book.isbn, book.needs_check, book.api_data), ("Right", ISBN, False, {"source": 1})
        )


class CoverTest(CatalogTestCase):
    """Covers are kept as our own small JPEG files."""

    def upload(self, book, content):
        """Send a cover photo."""
        photo = SimpleUploadedFile("photo.jpg", content, "image/jpeg")
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("change_cover", args=[book.pk]), {"photo": photo}, follow=True)

    def keep_cover(self, book):
        """What the pages request in the background."""
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(reverse("complete_book", args=[book.pk]))
        book.refresh_from_db()
        return response.json()["complete"]

    def test_scanning_never_waits_for_the_cover(self):
        """The cover server can take 20 seconds to fail. The page is told to ask for the cover separately."""
        with fake_catalogs(edition=EDITION):
            book = self.scan().json()["book"]
        self.assertEqual(book["cover"], EDITION["cover"]["large"])
        self.assertEqual(book["complete_url"], reverse("complete_book", args=[Book.objects.get().pk]))
        self.download.assert_not_called()

    def test_online_cover_is_copied(self):
        """So it stays if the online catalog loses it. Until that works, the online one is shown."""
        book = self.give(self.ann, isbn=ISBN, cover_url=EDITION["cover"]["large"])
        self.assertFalse(self.keep_cover(book))
        self.assertEqual(book.cover_src, EDITION["cover"]["large"])
        self.assertContains(self.client.get(reverse("book", args=[book.pk])), "data-complete-url")

        self.download.side_effect = None
        self.download.return_value = picture()
        self.assertTrue(self.keep_cover(book))
        self.assertTrue(book.cover_src.startswith("/media/covers/"))
        self.assertNotContains(self.client.get(reverse("book", args=[book.pk])), "data-complete-url")
        self.download.reset_mock()
        self.keep_cover(book)
        self.download.assert_not_called()

    def test_photo_taken_during_the_download_wins(self):
        """A slow download must not replace the user's own photo."""
        book = self.give(self.ann, isbn=ISBN, cover_url=EDITION["cover"]["large"])

        def slow_download(_url):
            self.upload(book, picture((500, 500)))
            return picture()

        self.download.side_effect = slow_download
        self.assertTrue(self.keep_cover(book))
        self.assertEqual((book.cover.width, book.cover.height), (500, 500))

    def test_only_known_sites_are_downloaded_from(self):
        """An address in a public record must not make our server fetch just anything."""
        self.download.side_effect = download_cover
        with patch("requests.adapters.HTTPAdapter.send") as send:
            for url in ("http://169.254.169.254/opc/v2/instance/metadata/", "https://[broken/cover.jpg"):
                self.assertFalse(self.keep_cover(self.give(self.ann, cover_url=url)))
        send.assert_not_called()

    def test_editing_keeps_a_cover_saved_meanwhile(self):
        """The edit form was opened before the cover arrived."""
        book = self.give(self.ann)
        with patch.object(BookForm, "clean_isbn", autospec=True) as clean_isbn:
            clean_isbn.side_effect = lambda form: self.upload(book, picture()) and None
            self.client.post(reverse("edit_book", args=[book.pk]), {"title": "New title"})
        book.refresh_from_db()
        self.assertEqual(book.title, "New title")
        self.assertTrue(book.cover and book.cover.storage.exists(book.cover.name))

    def test_photo(self):
        """It is turned upright, shrunk, stripped of its location and replaces the old file."""
        book = self.give(self.ann)
        exif = Image.Exif()
        exif[0x0112] = 6  # Taken with the phone turned by 90 degrees.
        exif.get_ifd(0x8825)[1] = "N"  # GPS position.
        self.assertContains(self.upload(book, picture((3000, 2000), exif=exif, comment=b"At home")), "Cover saved")
        book.refresh_from_db()
        with Image.open(book.cover.path) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (800, 1200)))
            self.assertFalse(image.getexif())
            self.assertNotIn("comment", image.info)

        old_name = book.cover.name
        self.upload(book, picture(image_format="PNG"))
        book.refresh_from_db()
        self.assertNotEqual(book.cover.name, old_name)
        self.assertFalse(book.cover.storage.exists(old_name))

    def test_bad_files(self):
        """The old cover stays and the user is told what to do."""
        book = self.give(self.ann)
        self.upload(book, picture())
        book.refresh_from_db()
        for content, reason in (
            (b"<svg onload=alert(1)>", "picture we can read"),
            (picture()[:500], "picture we can read"),
            (picture((20, 20)), "too small"),
        ):
            with self.subTest(reason=reason):
                self.assertContains(self.upload(book, content), reason)
        name = book.cover.name
        book.refresh_from_db()
        self.assertEqual(book.cover.name, name)
        self.assertTrue(book.cover.storage.exists(name))
