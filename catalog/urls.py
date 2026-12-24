"""URLs for the catalog app."""

from django.urls import path

from catalog import views

urlpatterns = [
    path("", views.library, name="library"),
    path("scan/", views.scan, name="scan"),
    path("scan/isbn/", views.scan_isbn, name="scan_isbn"),
    path("books/new/", views.new_book, name="new_book"),
    path("books/<int:book_id>/", views.book_detail, name="book"),
    path("books/<int:book_id>/undo/", views.undo_scan, name="undo_scan"),
    path("books/<int:book_id>/edit/", views.edit_book, name="edit_book"),
    path("books/<int:book_id>/confirm/", views.confirm_book, name="confirm_book"),
    path("books/<int:book_id>/cover/", views.change_cover, name="change_cover"),
    path("books/<int:book_id>/complete/", views.complete_book, name="complete_book"),
    path("books/<int:book_id>/remove/", views.remove_book, name="remove_book"),
]
