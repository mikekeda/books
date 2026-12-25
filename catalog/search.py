"""Searching and sorting a library."""

import re
import unicodedata

from django.db.models import F, Func, Q, QuerySet, TextField, Value
from django.db.models.functions import Collate, Trim

from catalog.isbn import normalize_isbn

# Ukrainian and English titles are printed with any of these, and phones type yet another one.
APOSTROPHES = "\u2019\u02bc\u2018\u0060\u00b4"

# Orders both alphabets properly, ignores case and puts volume 2 before volume 10. A migration creates it.
ALPHABETICAL = "natural_order"
_WITHOUT_THE = Func("book__title", Value("(?i)^the "), Value(""), function="regexp_replace", output_field=TextField())
_TITLE = Collate(_WITHOUT_THE, ALPHABETICAL)
_SURNAME = Func(Trim("book__authors__0"), Value(" "), Value(-1), function="split_part", output_field=TextField())
_AUTHOR = Collate("book__authors__0", ALPHABETICAL)

# What the address says: what the page says, and the order.
SORTS = {
    "added": ("Recently added", ("-added_at", "-pk")),
    "title": ("Title", (_TITLE, "-pk")),
    "author": (
        "Author's surname",
        (Collate(_SURNAME, ALPHABETICAL).asc(nulls_last=True), _AUTHOR, _TITLE, "-pk"),
    ),
}


def _searchable_text() -> Func:
    """All that is searched as one text, with uniform letters and apostrophes, and with "J. R. R." as "JRR"."""
    authors = Func(F("book__authors"), Value(" "), function="array_to_string", output_field=TextField())
    genre = F("book__api_data__google_books__volumeInfo__categories")  # Such as ["Cooking"].
    parts = (Value(" "), F("book__title"), F("book__subtitle"), authors, genre)
    text = Func(*parts, function="concat_ws", output_field=TextField())
    composed = Func(text, function="normalize", output_field=TextField())
    straight = Value("'" * len(APOSTROPHES))
    uniform = Func(composed, Value(APOSTROPHES), straight, function="translate", output_field=TextField())
    dots = Value(r"\.\s*")
    return Func(uniform, dots, Value(""), Value("g"), function="regexp_replace", output_field=TextField())


def search(entries: QuerySet, query: str) -> QuerySet:
    """Keep the library entries that match an ISBN, or every word of the query in any order."""
    try:
        return entries.filter(book__isbn=normalize_isbn(query))
    except ValueError:
        pass  # Not a complete ISBN, so these are words or the beginning of one.

    query = re.sub(r"(?i)\bvolume\b", "vol", query)  # Titles have either, and "vol" finds both.
    query = unicodedata.normalize("NFC", query).translate(str.maketrans(APOSTROPHES, "'" * len(APOSTROPHES)))
    entries = entries.annotate(searchable=_searchable_text())
    for word in query.replace(".", "").split():
        # Punctuation around a word and the hyphens in it are often typed differently from the book.
        matches = Q()
        for part in re.split("[-–—]", word.strip(',:;!?()«»“”"')):
            matches &= Q(searchable__icontains=part)
        if digits := word.replace("-", ""):
            matches |= Q(book__isbn__startswith=digits)
        entries = entries.filter(matches)
    return entries
