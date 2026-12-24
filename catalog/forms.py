"""Forms for the catalog app."""

from django import forms
from django.core.files.uploadedfile import UploadedFile
from django.urls import reverse
from django.utils.html import format_html

from catalog.covers import prepare_cover
from catalog.isbn import normalize_isbn
from catalog.models import Book


class LinesField(forms.CharField):
    """A list of texts, typed one per line. Blank lines are ignored."""

    def prepare_value(self, value):
        """Show a saved list as lines, and a rejected form just as it was typed."""
        return "\n".join(value) if isinstance(value, list) else value

    def to_python(self, value) -> list[str]:
        """Turn the typed lines into a list."""
        return [line.strip() for line in super().to_python(value).splitlines() if line.strip()]


class BookForm(forms.ModelForm):
    """Add a book by hand or, in the admin, correct its details."""

    authors = LinesField(required=False, widget=forms.Textarea(attrs={"rows": 2}), help_text="One per line.")

    class Meta:
        """The details a person can read off the book."""

        model = Book
        fields = ("title", "subtitle", "authors", "publisher", "published", "pages", "isbn", "cover")
        labels = {"published": "Year or date"}
        widgets = {
            "title": forms.TextInput(attrs={"size": 60}),
            "subtitle": forms.TextInput(attrs={"size": 60}),
            "publisher": forms.TextInput,
            "published": forms.TextInput,
            "isbn": forms.TextInput(attrs={"autocomplete": "off"}),
            # These types make iPhones send a JPEG instead of their own format, which we can't read.
            "cover": forms.ClearableFileInput(attrs={"accept": "image/jpeg,image/png,image/webp"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Long enough for an ISBN typed with hyphens. clean_isbn() reduces it to 13 digits.
        self.fields["isbn"] = forms.CharField(
            label="ISBN",
            required=False,
            empty_value=None,
            max_length=30,
            widget=self.fields["isbn"].widget,
            error_messages={"unique": "We already have a book with this ISBN."},
        )
        if self.instance.isbn:
            self.fields["isbn"].disabled = True

    def clean_cover(self):
        """Shrink a new cover, which also removes the place where the photo was taken."""
        cover = self.cleaned_data["cover"]
        if cover is False:  # "Clear" was ticked in the admin. The online cover would come back otherwise.
            self.instance.cover_url = ""
        try:
            return prepare_cover(cover) if isinstance(cover, UploadedFile) else cover
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error

    def clean_isbn(self) -> str | None:
        """Store every ISBN in the same 13-digit form."""
        isbn = self.cleaned_data["isbn"]
        if not isbn:
            return None
        try:
            isbn = normalize_isbn(isbn)
        except ValueError as error:
            raise forms.ValidationError(str(error)) from error
        if Book.objects.filter(isbn=isbn).exclude(pk=self.instance.pk).exists():
            link = format_html('<a href="{}?isbn={}">Add it by its ISBN</a>', reverse("scan"), isbn)
            raise forms.ValidationError(format_html("We already know this book. {} instead.", link))
        return isbn
