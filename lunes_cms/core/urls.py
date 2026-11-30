"""
Lunes CMS URL Configuration

The `urlpatterns` list routes URLs to views. For more information please see:
https://docs.djangoproject.com/en/2.2/topics/http/urls/

Examples:

Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')

Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')

Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))

"""

from typing import Any

from django.conf import settings
from django.conf.urls.i18n import i18n_patterns
from django.conf.urls.static import static
from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.contrib.auth.views import redirect_to_login
from django.templatetags.static import static as get_static_url
from django.urls import include, path, re_path, reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic.base import RedirectView
from django.views.i18n import JavaScriptCatalog

from ..cmsv2.models.static import is_reviewer
from .views import android_asset_links, apple_app_site_association


class MainRedirectView(RedirectView):
    """
    Sends users to the entry point matching their role: experts to their review
    view, everyone else to the admin. Anonymous users are sent to the login
    screen and back here afterwards.
    """

    permanent = False

    def get_redirect_url(self, *args: Any, **kwargs: Any) -> str:
        """
        :param args: positional arguments captured from the URL
        :param kwargs: keyword arguments captured from the URL

        :return: the URL to redirect the current user to
        """
        if not self.request.user.is_authenticated:
            return redirect_to_login(self.request.get_full_path()).url
        if not self.request.user.is_superuser and is_reviewer(self.request.user):
            return reverse("expert_access:index")
        return reverse("admin:index")


#: The url patterns of this module (see :doc:`django:topics/http/urls`)
urlpatterns = [
    # Deep linking / Universal Links (iOS) and App Links (Android)
    path(
        ".well-known/apple-app-site-association",
        apple_app_site_association,
        name="apple-app-site-association",
    ),
    path(
        ".well-known/assetlinks.json",
        android_asset_links,
        name="android-asset-links",
    ),
    path("", MainRedirectView.as_view()),
    path(
        "favicon.ico",
        RedirectView.as_view(url=get_static_url("images/logo.svg")),
    ),
    path("api/", include("lunes_cms.api.urls", namespace="api")),
    path("bildschatz/", include("lunes_cms.bildschatz.urls", namespace="bildschatz")),
    path("", include("lunes_cms.activation.urls")),
    re_path(r"^i18n/", include("django.conf.urls.i18n")),
    path("qr_code/", include("qr_code.urls", namespace="qr_code")),
    path("expert/", include("lunes_cms.expert_access.urls", namespace="expert_access")),
]

urlpatterns += i18n_patterns(
    path("admin/cmsv2/", include("lunes_cms.cmsv2.urls", namespace="cmsv2")),
    path(
        "admin/password_reset/",
        auth_views.PasswordResetView.as_view(),
        name="admin_password_reset",
    ),
    path(
        "admin/password_reset/done/",
        auth_views.PasswordResetDoneView.as_view(),
        name="password_reset_done",
    ),
    path(
        "reset/<uidb64>/<token>/",
        auth_views.PasswordResetConfirmView.as_view(),
        name="password_reset_confirm",
    ),
    path(
        "reset/done/",
        auth_views.PasswordResetCompleteView.as_view(),
        name="password_reset_complete",
    ),
    path("admin/", admin.site.urls),
    path("i18n.js", JavaScriptCatalog.as_view(), name="javascript-translations"),
)

# Set dashboard title
admin.site.index_title = _("Dashboard")

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

if getattr(settings, "DEBUG_TOOLBAR_ENABLED", False):
    urlpatterns += [path("__debug__/", include("debug_toolbar.urls"))]
