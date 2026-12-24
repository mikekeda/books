"""URLs for the catalog app."""

from django.urls import path

from catalog import views

urlpatterns = [
    path("", views.library, name="library"),
    path("scan/", views.scan, name="scan"),
    path("scan/isbn/", views.scan_isbn, name="scan_isbn"),
    path("books/<slug:isbn>/", views.book_detail, name="book"),
    path("books/<slug:isbn>/add/", views.add_book, name="add_book"),
    path("books/<slug:isbn>/undo/", views.undo_scan, name="undo_scan"),
    path("books/<slug:isbn>/complete/", views.complete_book, name="complete_book"),
    path("books/<slug:isbn>/remove/", views.remove_book, name="remove_book"),
]
