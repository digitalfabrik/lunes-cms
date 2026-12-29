"""
URL patterns for the Lunes API
"""

from django.urls import include, path

#: The namespace for this URL config (see :attr:`django.urls.ResolverMatch.app_name`)
app_name = "api"

#: The url patterns of this module (see :doc:`django:topics/http/urls`)
urlpatterns = [
    path("v2/", include("lunes_cms.api.v2.urls", namespace="v2")),
]
