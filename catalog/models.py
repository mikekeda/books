"""Models for the catalog app."""

from uuid import uuid4

from django.conf import settings
from django.contrib.postgres.fields import ArrayField
from django.db import models


def cover_path(_book: "Book", _filename: str) -> str:
    """A new random name each time, so phones never show a replaced cover from their cache."""
    return f"covers/{uuid4().hex}.jpg"


class Book(models.Model):
    """
    One edition of a book.

    Books are shared by all users, so each ISBN has to be looked up online only once. Who owns a book is
    recorded in LibraryEntry.
    """

    isbn = models.CharField("ISBN", max_length=13, unique=True)
    title = models.TextField()
    subtitle = models.TextField(blank=True)
    authors = ArrayField(models.TextField(), default=list, blank=True)
    publisher = models.TextField(blank=True)
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    pages = models.PositiveIntegerField(null=True, blank=True)
    cover = models.ImageField(upload_to=cover_path, blank=True)
    cover_url = models.URLField(max_length=1000, blank=True, help_text="Where the online catalog keeps the cover.")
    google_url = models.URLField(
        "Google Books page",
        blank=True,
        help_text="Set if details came from Google Books. Its rules require this link and a credit next to them.",
    )
    needs_check = models.BooleanField(
        default=False, help_text="The online catalogs had no author, or only another edition of this book."
    )
    api_data = models.JSONField(
        "API data", default=dict, blank=True, help_text="Everything the online catalogs answered, by source."
    )
    unavailable_sources = ArrayField(
        models.TextField(),
        default=list,
        blank=True,
        help_text="Online catalogs that didn't answer last time. They are asked again later.",
    )
    api_fetched_at = models.DateTimeField("API data fetched at", null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return self.title

    @property
    def full_title(self) -> str:
        """Title and subtitle on one line. Some catalogs write the subtitle into the title too."""
        repeated = self.title.casefold().endswith(self.subtitle.casefold())
        return self.title if repeated else f"{self.title}: {self.subtitle}"

    @property
    def details(self) -> str:
        """Publisher, year and length on one line, leaving out what is unknown."""
        return " · ".join(filter(None, (self.publisher, str(self.year or ""), self.pages and f"{self.pages} pages")))

    @property
    def cover_src(self) -> str:
        """Our own copy of the cover, or the online catalog's while we have none."""
        return self.cover.url if self.cover else self.cover_url

    @property
    def is_incomplete(self) -> bool:
        """Whether an online catalog still has to be asked again, or its cover copied."""
        return bool(self.unavailable_sources or (self.cover_url and not self.cover))

    @property
    def warning(self) -> str:
        """Why the details may be wrong, or an empty string."""
        if not self.needs_check:
            return ""
        if not self.authors:
            return "No author is listed, so these details may be of another book."
        return "These details may be from another edition or translation."


class LibraryEntry(models.Model):
    """A book in one user's library."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="entries")
    book = models.ForeignKey(Book, on_delete=models.PROTECT, related_name="entries")
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Newest books first, each at most once per user."""

        ordering = ("-added_at", "-pk")
        verbose_name_plural = "library entries"
        constraints = [models.UniqueConstraint(fields=("user", "book"), name="one_entry_per_user_and_book")]

    def __str__(self) -> str:
        return f"{self.user}: {self.book}"
