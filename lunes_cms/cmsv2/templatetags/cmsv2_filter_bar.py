"""
Template tags that build the filter bar of a change list, see
:mod:`lunes_cms.cmsv2.admins.filter_bar`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING
from urllib.parse import urlencode

from django import template
from django.contrib.admin.options import IS_FACETS_VAR, IS_POPUP_VAR, TO_FIELD_VAR
from django.contrib.admin.views.main import ORDER_VAR, SEARCH_VAR
from django.utils.formats import number_format
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy as _

from lunes_cms.cmsv2.admins.filter_bar import FilterGroup, QuickView

if TYPE_CHECKING:
    from django.contrib.admin import ListFilter
    from django.contrib.admin.views.main import ChangeList

register = template.Library()

#: Query parameters that are not filters and survive "Clear all"
KEPT_PARAMS = (ORDER_VAR, IS_POPUP_VAR, TO_FIELD_VAR)
#: Query parameters that are neither filters nor the search
NON_FILTER_PARAMS = (*KEPT_PARAMS, SEARCH_VAR, IS_FACETS_VAR)


@dataclass(frozen=True)
class FilterOption:
    """An option of a filter, its value is the URL of the filtered list"""

    label: str
    url: str
    selected: bool


@dataclass(frozen=True)
class BarFilter:
    """A filter of the filter bar"""

    id: str
    title: str
    options: list[FilterOption]
    active_label: str | None
    clear_url: str

    @property
    def dom_id(self) -> str:
        """The id of the select element of this filter"""
        return "filter-bar-" + re.sub(r"[^a-zA-Z0-9]+", "-", self.id)

    @property
    def active(self) -> bool:
        """Whether a value other than "Any" is selected"""
        return self.active_label is not None


@dataclass(frozen=True)
class Chip:
    """An active filter or search that can be removed"""

    title: str
    value: str
    remove_url: str


def get_filter_id(spec: ListFilter) -> str:
    """
    The id of a filter: the field path of a field filter or the parameter name
    of a simple filter, the same as Jazzmin uses.
    """
    return str(getattr(spec, "field_path", getattr(spec, "parameter_name", spec.title)))


def is_ignored(spec: ListFilter) -> bool:
    """
    Whether the filter ignores its current value, see
    :meth:`~lunes_cms.cmsv2.admins.word_filters.UnitDropdownFilter.is_ignored`
    """
    return bool(getattr(spec, "is_ignored", lambda: False)())


def ignored_params(cl: ChangeList) -> set[str]:
    """The query parameters of the filters that ignore their current value"""
    return {
        param
        for spec in cl.filter_specs
        if is_ignored(spec)
        for param in spec.expected_parameters()
        if param is not None
    }


def used_values(spec: ListFilter) -> list[str]:
    """The values the filter is currently applied with"""
    if is_ignored(spec):
        return []
    values: list[str] = []
    for value in getattr(spec, "used_parameters", {}).values():
        values.extend(
            str(item) for item in (value if isinstance(value, list) else [value])
        )
    return [value for value in values if value]


def build_filter(cl: ChangeList, spec: ListFilter) -> BarFilter:
    """
    Turn a list filter into a filter of the filter bar.

    The first choice of every Django list filter is "All", which is offered as
    "Any" and removes the filter.
    """
    choices = list(spec.choices(cl))
    options = [
        FilterOption(
            label=str(_("Any") if index == 0 else choice["display"]),
            url=str(choice["query_string"]),
            selected=bool(choice["selected"]),
        )
        for index, choice in enumerate(choices)
    ]
    active = next((option for option in options[1:] if option.selected), None)
    if active is None and (raw_values := used_values(spec)):
        # The filter is applied with a value none of its choices matches, e.g.
        # a job that was deleted. Show that value instead of a wrong "Any".
        active = FilterOption(", ".join(raw_values), cl.get_query_string(), True)
        options = [
            FilterOption(option.label, option.url, False) for option in options
        ] + [active]
    return BarFilter(
        id=get_filter_id(spec),
        title=capfirst(str(spec.title)),
        options=options,
        active_label=active.label if active else None,
        clear_url=options[0].url if options else "?",
    )


def kept_query_string(cl: ChangeList, params: dict[str, str] | None = None) -> str:
    """
    The query string with the given filters, keeping the order and the popup
    parameters of the current list.
    """
    query = {key: cl.params[key] for key in KEPT_PARAMS if key in cl.params}
    query.update(params or {})
    return "?" + urlencode(query)


def active_filter_params(cl: ChangeList) -> dict[str, str]:
    """The filter parameters of the current list"""
    ignored = ignored_params(cl)
    return {
        key: str(value)
        for key, value in cl.params.items()
        if key not in NON_FILTER_PARAMS and key not in ignored
    }


def count_text(cl: ChangeList, filtered: bool) -> str:
    """The number of results, out of how many when the list is filtered"""
    count = cl.result_count
    if filtered and cl.full_result_count is not None:
        name = (
            cl.opts.verbose_name
            if cl.full_result_count == 1
            else cl.opts.verbose_name_plural
        )
        return str(
            _("%(count)s of %(total)s %(name)s")
            % {
                "count": number_format(count, force_grouping=True),
                "total": number_format(cl.full_result_count, force_grouping=True),
                "name": name,
            }
        )
    name = cl.opts.verbose_name if count == 1 else cl.opts.verbose_name_plural
    return str(
        _("%(count)s %(name)s")
        % {"count": number_format(count, force_grouping=True), "name": name}
    )


def group_filters(
    cl: ChangeList, filters: dict[str, BarFilter]
) -> tuple[list[BarFilter], list[dict[str, Any]]]:
    """
    Split the filters into the primary ones and the groups of the panel, as
    configured on the model admin.
    """
    model_admin = cl.model_admin
    primary_ids: tuple[str, ...] = getattr(model_admin, "primary_filters", ())
    filter_groups: tuple[FilterGroup, ...] = getattr(model_admin, "filter_groups", ())
    if not primary_ids and not filter_groups:
        return list(filters.values()), []

    primary = [filters[key] for key in primary_ids if key in filters]
    placed = {bar_filter.id for bar_filter in primary}
    groups = []
    for group in filter_groups:
        members = [
            filters[key]
            for key in group.filters
            if key in filters and key not in placed
        ]
        placed.update(member.id for member in members)
        if members:
            groups.append({"title": group.title, "filters": members})
    rest = [bar_filter for key, bar_filter in filters.items() if key not in placed]
    if rest:
        groups.append({"title": _("Other filters"), "filters": rest})
    return primary, groups


@register.inclusion_tag("admin/cmsv2/filter_bar/filter_bar.html")
def filter_bar(cl: ChangeList) -> dict[str, Any]:
    """
    Render the search field, the filters, the active filters and the quick
    views of a change list.

    :param cl: The change list
    :return: The context of the filter bar template
    """
    filters = {
        bar_filter.id: bar_filter
        for bar_filter in (build_filter(cl, spec) for spec in cl.filter_specs)
    }
    primary, groups = group_filters(cl, filters)

    chips = [
        Chip(bar_filter.title, str(bar_filter.active_label), bar_filter.clear_url)
        for bar_filter in [*primary, *(f for g in groups for f in g["filters"])]
        if bar_filter.active
    ]
    if cl.query:
        chips.append(
            Chip(
                str(_("Search term")),
                cl.query,
                cl.get_query_string(remove=[SEARCH_VAR]),
            )
        )

    current = active_filter_params(cl)
    quick_views: tuple[QuickView, ...] = getattr(cl.model_admin, "quick_views", ())
    more_count = sum(1 for g in groups for f in g["filters"] if f.active)

    return {
        "cl": cl,
        "primary": primary,
        "groups": groups,
        "panel_open": more_count > 0,
        "more_count": more_count,
        "chips": chips,
        "clear_url": kept_query_string(cl),
        "quick_views": [
            {
                "label": view.label,
                "url": kept_query_string(cl, view.params),
                "active": not cl.query and current == view.params,
            }
            for view in quick_views
        ],
        # An ignored value must not be submitted with the next search, where
        # it would apply again once it matches, see #1068.
        "hidden_params": [
            (key, value)
            for key, value in cl.params.items()
            if key != SEARCH_VAR and key not in ignored_params(cl)
        ],
        "count_text": count_text(cl, filtered=bool(chips)),
    }


@register.simple_tag
def filter_bar_clear_url(cl: ChangeList) -> str:
    """
    The URL of the list without any filter or search.

    :param cl: The change list
    :return: The query string that keeps only the order and popup parameters
    """
    return kept_query_string(cl)
