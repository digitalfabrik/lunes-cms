"""
A collection of helper methods and classes
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rest_framework import routers

if TYPE_CHECKING:
    from rest_framework.request import Request


class OptionalSlashRouter(routers.DefaultRouter):
    """
    Custom router to allow routes with and without trailing slash to work without redirects
    """

    def __init__(self) -> None:
        super().__init__()
        self.trailing_slash = "/?"


def get_key(request: Request, keyword: str = "Api-Key") -> str | None:
    """Retrieve API Key from Authorization header of http request.
    Optionally, a custom keyword can be specified. The function
    expects the key to be delivered as follows:
    {"Authorization": "<keyword> <api-key>"}

    The header is split at the first space and the part in front of it has to
    be the keyword, compared without case. A header that uses another keyword
    is treated as if no key was sent at all, rather than as a key that happens
    to have a prefix.

    :param request: get request
    :type request: HttpRequest
    :param keyword: keyword for api key in authorization header, defaults to "Api-Key"
    :type keyword: str, optional
    :return: api key in authorization header
    :rtype: str
    """
    authorization = request.META.get("HTTP_AUTHORIZATION")
    if not authorization:
        return None
    prefix, _separator, key = authorization.strip().partition(" ")
    if prefix.lower() != keyword.lower():
        return None
    return key.strip() or None


def build_absolute_url(context: dict, url: str | None) -> str | None:
    """
    Convert a relative URL to an absolute URL using the request from serializer context.

    :param context: Serializer context dict (typically self.context)
    :param url: Relative URL string or None
    :return: Absolute URL if request available, otherwise the original URL
    """
    if url and (request := context.get("request")):
        return request.build_absolute_uri(url)
    return url
