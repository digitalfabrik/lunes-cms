"""
Configuration of the filter bar on the change lists of the cmsv2 admin.

The filter bar replaces Jazzmin's row of unlabeled filter dropdowns: a labeled
search field and the most important filters come first, the other filters sit
in labeled groups behind "More filters", and the active filters are listed as
removable chips. Every change applies immediately, see ``filter_bar.ts``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar, TYPE_CHECKING

from django.contrib import admin
from django.utils.translation import gettext_lazy as _

if TYPE_CHECKING:
    # Both types only exist in django-stubs, not at runtime.
    from django.template.response import _TemplateForResponseT
    from django.utils.functional import _StrOrPromise


@dataclass(frozen=True)
class FilterGroup:
    """
    A labeled group of filters in the "More filters" panel.

    :param title: The heading of the group
    :param filters: The ids of the filters in this group, which are the
        ``parameter_name`` of a :class:`~django.contrib.admin.SimpleListFilter`
        or the field path of a field filter
    """

    title: _StrOrPromise
    filters: tuple[str, ...]


@dataclass(frozen=True)
class QuickView:
    """
    A preset combination of filters for a recurring task.

    :param label: The label of the link
    :param params: The query parameters the quick view sets
    """

    label: _StrOrPromise
    params: dict[str, str] = field(default_factory=dict)


class FilterBarMixin:
    """
    Render the change list of a model admin with the filter bar.

    Filters listed neither in :attr:`primary_filters` nor in
    :attr:`filter_groups` are put in a group of their own, so no filter of
    ``list_filter`` gets lost.
    """

    change_list_template: ClassVar[_TemplateForResponseT | None] = (
        "admin/cmsv2/filter_bar/change_list.html"
    )

    #: The ids of the filters that are always visible next to the search field
    primary_filters: ClassVar[tuple[str, ...]] = ()
    #: The groups of the other filters in the "More filters" panel
    filter_groups: ClassVar[tuple[FilterGroup, ...]] = ()
    #: The preset filter combinations offered below the filters
    quick_views: ClassVar[tuple[QuickView, ...]] = ()


class OwnerGroupFilter(admin.RelatedFieldListFilter):
    """
    Filter for the group that created the content.

    The field is called ``created_by``, whose verbose name "group" does not
    tell that this is the group the content belongs to.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.title = _("Owner group")
