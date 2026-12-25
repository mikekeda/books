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

from catalog.lookup import lookup
from catalog.models import Book, LibraryEntry
from catalog.tests.fakes import DETAILS, EDITION, GOOGLE, ISBN, SPAM_EDITION, WORK, fake_catalogs


def picture(size=(600, 900), image_format="JPEG", **options) -> bytes:
    """An image file."""
    output = io.BytesIO()
    Image.new("RGB", size, "#1f5f4a").save(output, image_format, **options)
    return output.getvalue()


@override_settings(GOOGLE_BOOKS_API_KEY="")
class CatalogTestCase(TestCase):
    """Two users with separate libraries. Ann is logged in."""

    def setUp(self):
        logging.disable(logging.WARNING)
        self.addCleanup(logging.disable, logging.NOTSET)
        media = self.enterContext(tempfile.TemporaryDirectory())  # pylint: disable=consider-using-with
        self.enterContext(override_settings(MEDIA_ROOT=media))
        # No cover is ever downloaded, unless a test says what the download returns.
        offline = requests.exceptions.ConnectionError("no internet in tests")
        self.download = self.enterContext(patch("catalog.covers.download_cover", side_effect=offline))

        self.ann = get_user_model().objects.create_user("ann")
        self.bob = get_user_model().objects.create_user("bob")
        self.admin = get_user_model().objects.create_superuser("root")
        self.client.force_login(self.ann)

    def scan(self, isbn=ISBN):
        """Scan a barcode."""
        return self.client.post(reverse("scan_isbn"), {"isbn": isbn})

    def give(self, user, **details):
        """Put a new book into a user's library."""
        book = Book.objects.create(**{"title": "A book", "isbn": f"{Book.objects.count():013}", **details})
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
        self.assertEqual((book.full_title, book.details), ("Clean Code", "Prentice Hall · 2008 · 431 pages"))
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

    def test_subtitle_is_shown_once(self):
        """Also if the catalog wrote it into the title."""
        for title, subtitle, expected in (("A", "B", "A: B"), ("A: b", "B", "A: b"), ("B", "B", "B"), ("A", "", "A")):
            self.assertEqual(Book(title=title, subtitle=subtitle).full_title, expected)

    def test_known_book_needs_no_request(self):
        """Not for the same user, and not for anyone else."""
        with fake_catalogs(edition=EDITION):
            self.scan()
        with fake_catalogs(edition=EDITION) as get_json:
            self.assertEqual(self.scan().json()["book"]["title"], "Clean Code")
            self.client.force_login(self.bob)
            self.assertEqual(self.scan().json()["book"]["title"], "Clean Code")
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

    def test_no_cover_of_another_edition_after_an_outage(self):
        """While only the general record is known, its cover is shown but not kept."""
        self.download.side_effect = None
        self.download.return_value = picture()
        with fake_catalogs(edition=requests.exceptions.ConnectionError(), works=[WORK]):
            book = self.scan().json()["book"]
            self.assertIn("another edition", book["warning"])
            url = book["complete_url"]
            self.client.post(url)
        self.assertFalse(Book.objects.get().cover)
        self.assertTrue(Book.objects.get().cover_src)
        Book.objects.update(api_fetched_at=timezone.now() - timedelta(hours=1))
        with fake_catalogs(edition=EDITION, works=[WORK]):
            self.client.post(url)
        book = Book.objects.get()
        self.assertEqual((book.title, book.needs_check), ("Clean Code", False))
        self.assertTrue(book.cover)
        self.download.assert_called_once_with(book.cover_url)

    def test_book_added_during_a_lookup_stays(self):
        """An admin adds the book before the lookup of the same book ends."""

        def added_meanwhile(isbn):
            self.give(self.bob, isbn=isbn, title="From the admin")
            return lookup(isbn)

        with fake_catalogs(edition=EDITION), patch("catalog.services.lookup", side_effect=added_meanwhile):
            self.assertEqual(self.scan().json()["book"]["title"], "From the admin")

    def test_record_without_author_is_flagged(self):
        """It may be spam."""
        with fake_catalogs(edition=SPAM_EDITION):
            self.assertIn("No author", self.scan().json()["book"]["warning"])

    def test_google_credit_is_shown(self):
        """On the scan page and on the book's own page, but not for books that Google doesn't know."""
        with override_settings(GOOGLE_BOOKS_API_KEY="test-key"), fake_catalogs(google=[GOOGLE]):
            self.assertEqual(self.scan().json()["book"]["google_url"], "https://books.google.com/books?id=abc")
        book = self.ann.entries.get().book
        self.assertContains(self.client.get(reverse("book", args=[book.isbn])), "Powered by Google")
        other = self.give(self.ann)
        self.assertNotContains(self.client.get(reverse("book", args=[other.isbn])), "Powered by Google")

    def test_description(self):
        """With the link to Google even if the other details came from elsewhere."""
        google = {"id": "abc", "volumeInfo": {"description": "<b> A story"}}
        book = self.give(self.ann, api_data={"google_books": google})
        page = self.client.get(reverse("book", args=[book.isbn]))
        self.assertContains(page, "&lt;b&gt; A story")
        self.assertContains(page, "https://books.google.com/books?id=abc")

    def test_missing_book(self):
        """Nothing is saved, and an outage is told apart from a book that doesn't exist."""
        with patch("catalog.services.logger") as logger:
            with fake_catalogs():
                answer = self.scan().json()
            self.assertEqual((answer["book"], answer["unavailable"]), (None, []))
            with fake_catalogs(edition=requests.exceptions.ConnectionError()):
                self.assertEqual(self.scan().json()["unavailable"], ["Open Library"])
        logger.warning.assert_called_once()  # Not for the outage.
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
        """Pages come back after the login. Addresses that only accept forms don't, because they'd show an error."""
        book = self.give(self.ann)
        self.client.logout()
        for page in (reverse("scan"), reverse("password")):
            self.assertRedirects(self.client.get(page), f"{reverse('login')}?next={page}")
        for name in ("add_book", "undo_scan", "complete_book", "remove_book"):
            self.assertRedirects(self.client.post(reverse(name, args=[book.isbn])), reverse("login"))
        self.assertRedirects(self.scan(), reverse("login"))
        self.assertEqual(self.client.get(reverse("login")).status_code, 200)
        self.assertEqual(LibraryEntry.objects.count(), 1)

    def test_homepage(self):
        """Visitors see what the app is at the address where users see their books."""
        book = self.give(self.ann)
        self.assertContains(self.client.get(reverse("library")), f'href="{reverse("book", args=[book.isbn])}"')
        self.client.logout()
        page = self.client.get(reverse("library"))
        self.assertContains(page, reverse("signup"))
        self.assertNotContains(page, book.title)
        self.assertEqual(self.client.head(reverse("library")).status_code, 200)

    def test_other_libraries_are_out_of_reach(self):
        """Ann can't find, change or remove what only Bob has."""
        book = self.give(self.bob, title="Bob's secret book")
        self.assertNotContains(self.client.get(reverse("library")), "secret")
        self.assertNotContains(self.client.get(reverse("library"), {"q": "secret"}), "Bob&#x27;s")
        for name in ("undo_scan", "complete_book", "remove_book"):
            self.assertEqual(self.client.post(reverse(name, args=[book.isbn])).status_code, 404)
        self.assertTrue(LibraryEntry.objects.filter(user=self.bob, book=book).exists())

    def test_shared_link(self):
        """Everybody can open it, and add the book after logging in."""
        book = self.give(self.bob, title="Clean Code", cover="covers/a.jpg")
        address = reverse("book", args=[book.isbn])
        add = reverse("add_book", args=[book.isbn])
        form = rf'<form method="post" action="{add}">\s*<input type="hidden" name="csrfmiddlewaretoken"'
        self.assertRegex(self.client.get(address).content.decode(), form)
        self.assertEqual(self.client.get(add).status_code, 405)
        for _ in range(2):
            self.assertRedirects(self.client.post(add), address)
        self.assertEqual((self.ann.entries.get().book, self.bob.entries.count()), (book, 1))
        self.assertContains(self.client.get(address), "Remove from my books")

        self.client.logout()
        page = self.client.get(address)
        self.assertContains(page, f'name="next" value="{address}"')
        self.assertContains(page, 'content="http://testserver/media/covers/a.jpg"')
        LibraryEntry.objects.all().delete()
        self.assertEqual(self.client.get(address).content, page.content, "The page tells whether anybody has the book.")

    def test_remove(self):
        """It leaves the other library and the shared details alone."""
        book = self.give(self.bob, isbn=ISBN)
        self.scan()
        response = self.client.post(reverse("remove_book", args=[book.isbn]), follow=True)
        self.assertRedirects(response, reverse("book", args=[book.isbn]))
        self.assertContains(response, "Removed “")
        self.assertEqual((self.ann.entries.count(), self.bob.entries.count()), (0, 1))

    def test_search(self):
        """By title, author or ISBN, in any order and case, also in Ukrainian."""
        self.give(self.ann, title="Solo Leveling, Vol. 2")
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
            ("solo volume 2", ["Solo Leveling, Vol. 2"]),
            ("", ["Clean Code", "Гобіт, або Туди і звідти", "Solo Leveling, Vol. 2"]),
        ):
            with self.subTest(query=query):
                self.assertEqual(self.titles(q=query), expected)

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
                self.assertEqual(len(self.titles(q=query)), 1)

    def titles(self, **params):
        """What the library page lists, in order."""
        return [entry.book.title for entry in self.client.get(reverse("library"), params).context["entries"]]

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

    def test_sorting_the_way_people_expect(self):
        """Volumes by number, "The" ignored, and authors with the same surname apart."""
        for title, author in (
            ("Saga, Vol. 10", "Іван Франко"),
            ("THE Saga, Vol. 2", "Андрій Франко"),
            ("Theory", "Іван Франко"),
            ("Saga, Vol. 1", "Іван Франко"),
        ):
            self.give(self.ann, title=title, authors=[author])
        self.assertEqual(self.titles(sort="title"), ["Saga, Vol. 1", "THE Saga, Vol. 2", "Saga, Vol. 10", "Theory"])
        self.assertEqual(self.titles(sort="author"), ["THE Saga, Vol. 2", "Saga, Vol. 1", "Saga, Vol. 10", "Theory"])

    def test_search_by_genre(self):
        """As Google names it."""
        genre = {"google_books": {"volumeInfo": {"categories": ["Comics & Graphic Novels"]}}}
        self.give(self.ann, title="Death Note", api_data=genre)
        self.give(self.ann, title="Budmo!", api_data={"google_books": {"volumeInfo": {"description": "No comics"}}})
        self.assertEqual(self.titles(q="comics"), ["Death Note"])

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
        self.assertContains(self.client.get(reverse("scan")), "Type the ISBN")
        self.assertContains(self.client.get(reverse("account")), "ann")
        self.assertContains(self.client.get(f"/books/{ISBN}/"), "find this page or book", status_code=404)

    def test_password_change_is_confirmed(self):
        """Django's own view says nothing."""
        self.ann.set_password("old-Pass-93")
        self.ann.save()
        self.client.force_login(self.ann)
        data = {"old_password": "old-Pass-93", "new_password1": "new-Pass-47", "new_password2": "new-Pass-47"}
        self.assertContains(self.client.post(reverse("password"), data, follow=True), "Password changed.")

    def test_admin_follows_the_same_rules(self):
        """Names with a comma stay whole and ISBNs are stored in one form."""
        self.client.force_login(self.admin)
        data = {"title": "Strength to Love", "authors": "Martin Luther King, Jr.", "isbn": "0-306-40615-2"}
        self.client.post(reverse("admin:catalog_book_add"), data)
        book = Book.objects.get()
        self.assertEqual((book.authors, book.isbn), (["Martin Luther King, Jr."], "9780306406157"))
        self.assertContains(self.client.get(reverse("admin:catalog_book_change", args=[book.pk])), "Strength to Love")
        for isbn, problem in ((data["isbn"], "already exists"), ("123", "10 or 13 digits"), ("", "required")):
            response = self.client.post(reverse("admin:catalog_book_add"), {**data, "isbn": isbn})
            self.assertContains(response, problem)


class CoverTest(CatalogTestCase):
    """Covers are kept as our own small JPEG files."""

    def upload(self, book, content):
        """Change the cover in the admin."""
        admin = self.client_class()
        admin.force_login(self.admin)
        data = {"title": book.title, "isbn": ISBN, "cover": SimpleUploadedFile("photo.jpg", content, "image/jpeg")}
        return admin.post(reverse("admin:catalog_book_change", args=[book.pk]), data, follow=True)

    def keep_cover(self, book):
        """What the pages request in the background."""
        response = self.client.post(reverse("complete_book", args=[book.isbn]))
        book.refresh_from_db()
        return response.json()["complete"]

    def test_scanning_never_waits_for_the_cover(self):
        """The cover server can take 20 seconds to fail. The page is told to ask for the cover separately."""
        with fake_catalogs(edition=EDITION):
            book = self.scan().json()["book"]
        self.assertEqual(book["cover"], EDITION["cover"]["large"])
        self.assertEqual(book["complete_url"], reverse("complete_book", args=[Book.objects.get().isbn]))
        self.download.assert_not_called()

    def test_online_cover_is_copied(self):
        """So it stays if the online catalog loses it. Until that works, the online one is shown."""
        book = self.give(self.ann, isbn=ISBN, cover_url=EDITION["cover"]["large"])
        self.assertFalse(self.keep_cover(book))
        self.assertEqual(book.cover_src, EDITION["cover"]["large"])
        self.assertContains(self.client.get(reverse("book", args=[book.isbn])), "data-complete-url")

        self.download.side_effect = None
        self.download.return_value = picture()
        self.assertTrue(self.keep_cover(book))
        self.assertTrue(book.cover_src.startswith("/media/covers/"))
        self.assertNotContains(self.client.get(reverse("book", args=[book.isbn])), "data-complete-url")
        self.download.reset_mock()
        self.keep_cover(book)
        self.download.assert_not_called()

    def test_photo_taken_during_the_download_wins(self):
        """A slow download must not replace an admin's photo."""
        book = self.give(self.ann, isbn=ISBN, cover_url=EDITION["cover"]["large"])

        def slow_download(_url):
            self.upload(book, picture((500, 500)))
            return picture()

        self.download.side_effect = slow_download
        self.assertTrue(self.keep_cover(book))
        self.assertEqual((book.cover.width, book.cover.height), (500, 500))

    def test_photo(self):
        """It is turned upright, shrunk and stripped of its location."""
        book = self.give(self.ann)
        exif = Image.Exif()
        exif[0x0112] = 6  # Taken with the phone turned by 90 degrees.
        exif.get_ifd(0x8825)[1] = "N"  # GPS position.
        self.assertContains(
            self.upload(book, picture((3000, 2000), exif=exif, comment=b"At home")), "changed successfully"
        )
        book.refresh_from_db()
        with Image.open(book.cover.path) as image:
            self.assertEqual((image.format, image.size), ("JPEG", (800, 1200)))
            self.assertFalse(image.getexif())
            self.assertNotIn("comment", image.info)

        old_name = book.cover.name
        self.upload(book, picture(image_format="PNG"))
        book.refresh_from_db()
        self.assertNotEqual(book.cover.name, old_name)

    def test_removing_a_cover(self):
        """The online one must not come back by itself."""
        book = self.give(self.ann, isbn=ISBN, cover_url=EDITION["cover"]["large"])
        self.upload(book, picture())
        self.client.force_login(self.admin)
        url = reverse("admin:catalog_book_change", args=[book.pk])
        self.client.post(url, {"title": book.title, "isbn": book.isbn, "cover-clear": "on"})
        book.refresh_from_db()
        self.assertEqual((book.cover_src, book.is_incomplete), ("", False))

    def test_bad_files(self):
        """The old cover stays and the admin is told what to do."""
        book = self.give(self.ann)
        self.upload(book, picture())
        book.refresh_from_db()
        for content, reason in (
            (b"<svg onload=alert(1)>", "Upload a valid image"),
            (picture()[:500], "Upload a valid image"),
            (picture((20, 20)), "too small"),
        ):
            with self.subTest(reason=reason):
                self.assertContains(self.upload(book, content), reason)
        name = book.cover.name
        book.refresh_from_db()
        self.assertEqual(book.cover.name, name)
        self.assertTrue(book.cover.storage.exists(name))
