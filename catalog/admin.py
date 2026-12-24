"""Admin for the catalog app."""

from django import forms
from django.contrib import admin
from django.contrib.postgres.forms import SimpleArrayField
from django.core.files.uploadedfile import UploadedFile

from catalog.covers import prepare_cover
from catalog.isbn import normalize_isbn
from catalog.models import Book, LibraryEntry


class BookForm(forms.ModelForm):
    """One author per line, ISBNs in one form and small covers."""

    authors = SimpleArrayField(
        forms.CharField(), delimiter="\n", required=False, widget=forms.Textarea({"rows": 2}), help_text="One per line."
    )
    # Long enough for an ISBN typed with hyphens.
    isbn = forms.CharField(label="ISBN", max_length=30)

    class Meta:
        """How the fields look."""

        labels = {"published": "Year or date"}
        widgets = {
            "title": forms.TextInput(attrs={"size": 60}),
            "subtitle": forms.TextInput(attrs={"size": 60}),
            "publisher": forms.TextInput,
            "published": forms.TextInput,
            # These types make iPhones send a JPEG instead of their own format, which we can't read.
            "cover": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }

    def clean_cover(self):
        """Shrink a new cover, which also removes the place where the photo was taken."""
        cover = self.cleaned_data["cover"]
        if cover is False:  # "Clear" was ticked in the admin. The online cover would come back otherwise.
            self.instance.cover_url = ""
        try:
            return prepare_cover(cover) if isinstance(cover, UploadedFile) else cover
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error

    def clean_isbn(self) -> str:
        """Store every ISBN in the same 13-digit form."""
        try:
            return normalize_isbn(self.cleaned_data["isbn"])
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    """The only place to change books, because all users share them."""

    list_display = ("title", "authors", "isbn", "needs_check", "created_at")
    list_filter = ("needs_check",)
    search_fields = ("title", "isbn")
    form = BookForm
    readonly_fields = ("cover_url", "google_url", "unavailable_sources", "api_data", "api_fetched_at")
    readonly_fields += ("created_at", "updated_at")
    fields = ("title", "subtitle", "authors", "publisher", "published", "pages", "isbn", "cover", "needs_check")
    fields += readonly_fields


@admin.register(LibraryEntry)
class LibraryEntryAdmin(admin.ModelAdmin):
    """See who has which book."""

    list_display = ("book", "user", "added_at")
    list_filter = ("user",)
    autocomplete_fields = ("book",)
