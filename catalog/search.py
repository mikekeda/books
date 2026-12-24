"""Searching and sorting a library."""

import re
import unicodedata

from django.db.models import F, Func, Q, QuerySet, TextField, Value
from django.db.models.functions import Collate, Trim

from catalog.isbn import normalize_isbn

# Ukrainian and English titles are printed with any of these, and phones type yet another one.
APOSTROPHES = "\u2019\u02bc\u2018\u0060\u00b4"

# Orders both alphabets properly and ignores case, whatever the database's own rules are.
ALPHABETICAL = "und-x-icu"
_TITLE = Collate("book__title", ALPHABETICAL)
_SURNAME = Func(Trim("book__authors__0"), Value(" "), Value(-1), function="split_part", output_field=TextField())

# What the address says: what the page says, and the order.
SORTS = {
    "added": ("Recently added", ("-added_at", "-pk")),
    "title": ("Title", (_TITLE, "-pk")),
    "author": ("Author's surname", (Collate(_SURNAME, ALPHABETICAL).asc(nulls_last=True), _TITLE, "-pk")),
}


def _searchable_text() -> Func:
    """Title, subtitle and authors as one text with uniform letters and apostrophes, and with "J. R. R." as "JRR"."""
    authors = Func(F("book__authors"), Value(" "), function="array_to_string", output_field=TextField())
    parts = (Value(" "), F("book__title"), F("book__subtitle"), authors)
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
