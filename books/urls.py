"""URL configuration for the books project."""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.contrib.staticfiles.views import serve
from django.urls import include, path, reverse_lazy
from django.views.generic import TemplateView
from django.views.static import serve as serve_media

from accounts.forms import LinkForm, LoginForm, SignUpForm
from accounts.views import ChangePassword, account

urlpatterns = [
    path("", include("catalog.urls")),
    path("login/", auth_views.LoginView.as_view(authentication_form=LoginForm), name="login"),
    path("signup/", auth_views.PasswordResetView.as_view(title="Create account", form_class=SignUpForm), name="signup"),
    path("forgot/", auth_views.PasswordResetView.as_view(title="Forgot password?", form_class=LinkForm), name="forgot"),
    path("sent/", auth_views.PasswordResetDoneView.as_view(), name="password_reset_done"),
    path(
        "confirm/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(post_reset_login=True, success_url=reverse_lazy("library")),
        name="password_reset_confirm",
    ),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("account/", account, name="account"),
    path("privacy/", login_not_required(TemplateView.as_view(template_name="privacy.html")), name="privacy"),
    path("password/", ChangePassword.as_view(), name="password"),
    path("admin/", admin.site.urls),
]

if settings.DEBUG:
    # nginx serves these in production, also to visitors.
    urlpatterns += static(settings.STATIC_URL, login_not_required(serve))
    urlpatterns += static(settings.MEDIA_URL, login_not_required(serve_media), document_root=settings.MEDIA_ROOT)
