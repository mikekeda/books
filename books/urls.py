"""URL configuration for the books project."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.contrib.staticfiles.views import serve
from django.urls import include, path, re_path

from accounts.views import ChangePassword, account

urlpatterns = [
    path("", include("catalog.urls")),
    path("login/", auth_views.LoginView.as_view(template_name="accounts/login.html"), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("account/", account, name="account"),
    path("password/", ChangePassword.as_view(), name="password"),
    path("admin/", admin.site.urls),
]

if settings.DEBUG:
    # nginx serves these in production. The login page needs its styles before anyone is logged in.
    urlpatterns.append(re_path(r"^static/(?P<path>.*)$", login_not_required(serve)))
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
