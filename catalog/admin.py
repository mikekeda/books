"""Admin for the catalog app."""

from django.contrib import admin

from catalog.forms import BookForm
from catalog.models import Book, LibraryEntry


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    """Fix book details and see what the online catalogs answered."""

    list_display = ("title", "authors", "isbn", "needs_check", "created_at")
    list_filter = ("needs_check",)
    search_fields = ("title", "isbn")
    # The same rules as in the app: one author per line and ISBNs in one form. Covers are changed in the app, which
    # shrinks them and removes the place where a photo was taken.
    form = BookForm
    fields = (*BookForm.Meta.fields, "needs_check", "cover", "cover_url", "google_url")
    fields += ("unavailable_sources", "api_data", "api_fetched_at", "created_at", "updated_at")
    readonly_fields = fields[fields.index("cover") :]


@admin.register(LibraryEntry)
class LibraryEntryAdmin(admin.ModelAdmin):
    """See who has which book."""

    list_display = ("book", "user", "added_at")
    list_filter = ("user",)
    autocomplete_fields = ("book",)
