"""Turning downloaded or photographed covers into files we are happy to keep."""

import io
import logging
import struct
import threading
from typing import BinaryIO

import requests
from django.core.files.base import ContentFile
from django.db import transaction
from PIL import Image, ImageOps

from catalog.lookup import download_cover
from catalog.models import Book

logger = logging.getLogger(__name__)

MAX_SIZE = (800, 1200)
# Pillow refuses twice this. Phones take up to 48 megapixels, and small files can unpack into gigabytes.
Image.MAX_IMAGE_PIXELS = 25_000_000

MIN_SIDE = 50

# One picture at a time in each worker. Even a small file can need a gigabyte of memory while it is unpacked.
_PREPARING = threading.Lock()


def _prepare(image_file: BinaryIO) -> ContentFile:
    """
    Write the image anew as a small upright JPEG, or raise ValueError if it isn't a usable picture.

    That also drops hidden data, such as the place where a photo was taken.
    """
    try:
        with Image.open(image_file, formats=("JPEG", "PNG", "WEBP", "GIF")) as image:
            too_small = min(image.size) < MIN_SIDE
            # Shrink before turning. A 48 megapixel photo would need hundreds of megabytes of memory otherwise.
            image.thumbnail((max(MAX_SIZE), max(MAX_SIZE)))
            picture = ImageOps.exif_transpose(image).convert("RGB")
    except (OSError, ValueError, TypeError, SyntaxError, struct.error, Image.DecompressionBombError) as error:
        raise ValueError("That file isn't a picture we can read. Please use a JPEG or PNG photo.") from error
    if too_small:
        raise ValueError("That picture is too small.")

    picture.thumbnail(MAX_SIZE)
    output = io.BytesIO()
    picture.save(output, "JPEG", quality=85, optimize=True, comment=b"")
    return ContentFile(output.getvalue())


def save_cover(book: Book, image_file: BinaryIO, replace: bool = True) -> None:
    """Make this image the book's cover and delete the old file. Raises ValueError if it isn't a usable picture."""
    with _PREPARING:
        content = _prepare(image_file)
    with transaction.atomic():
        # Locked, so that a photo and a download that finish at the same moment can't undo each other.
        current = Book.objects.select_for_update().get(pk=book.pk)
        if replace or not current.cover:
            storage, old_name = current.cover.storage, current.cover.name
            current.cover.save("cover.jpg", content, save=False)
            current.save(update_fields=("cover", "updated_at"))
            if old_name:
                transaction.on_commit(lambda: storage.delete(old_name))
    book.cover = current.cover


def keep_online_cover(book: Book) -> None:
    """
    Save our own copy of the online catalog's cover. If that fails, the page keeps using the online one.

    This can take many seconds when the cover server is struggling, so never make a person wait for it.
    """
    if book.cover or not book.cover_url:
        return
    if book.needs_check and book.unavailable_sources:
        return  # Probably another edition's cover. The right one may come once every catalog has answered.
    try:
        # Somebody may take a photo during the download. That one stays.
        save_cover(book, io.BytesIO(download_cover(book.cover_url)), replace=False)
    except (requests.exceptions.RequestException, ValueError) as error:
        logger.warning("No cover saved for %s: %s", book.isbn, error)
