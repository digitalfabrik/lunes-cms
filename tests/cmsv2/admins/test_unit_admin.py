"""
Tests for the ``assign_to_user`` bulk action on UnitAdmin (#644).

Covers the refactor that moved review assignment from the Unit level to the
unit-word level: a word shared by several selected units is reviewed once per
unit it belongs to, already-assigned unit-word relations must be skipped, and
the action requires the ``can_assign_reviews`` permission and is limited to the area
of the user.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from django.contrib import admin
from django.contrib.admin.utils import flatten_fieldsets
from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser, Permission
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import PermissionDenied
from django.forms import BaseInlineFormSet, inlineformset_factory
from django.http import HttpRequest
from django.test import Client, RequestFactory

from lunes_cms.cmsv2.admins.unit_admin import (
    UnitAdmin,
    UnitWordRelationForm,
    WordInlineFormSet,
)
from lunes_cms.cmsv2.admins.word_admin import WordAdmin
from lunes_cms.cmsv2.admins.word_inlines import UnitInline as WordUnitInline
from lunes_cms.cmsv2.models import Area, Job, Review, Unit, UnitWordRelation, Word
from tests.cmsv2.helpers import PermissionClient


@pytest.fixture
def request_factory() -> RequestFactory:
    return RequestFactory()


@pytest.fixture
def unit_admin() -> UnitAdmin:
    return UnitAdmin(Unit, admin.site)


def _post_request(request_factory: RequestFactory, data: dict) -> HttpRequest:
    """Build a POST request with a working messages store for admin actions."""
    request = request_factory.post("/", data)
    request.session = {}  # type: ignore[assignment]
    request._messages = FallbackStorage(request)  # type: ignore[attr-defined]
    return request


def test_assign_to_user_creates_one_review_per_unit_word_relation(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    """A word shared by several selected units gets one Review per unit, because
    reviews are assigned per unit-word relation."""
    shared_word = Word.objects.create(word="Hammer", singular_article=1)
    unit_a = Unit.objects.create(title="Unit A")
    unit_b = Unit.objects.create(title="Unit B")
    unit_a.words.add(shared_word)
    unit_b.words.add(shared_word)
    target_user = get_user_model().objects.create_user(username="reviewer")
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )

    request = _post_request(request_factory, {"apply": "1", "user": target_user.pk})
    request.user = admin_user

    unit_admin.assign_to_user(
        request, Unit.objects.filter(pk__in=[unit_a.pk, unit_b.pk])
    )

    assert (
        Review.objects.filter(unit_word__word=shared_word, reviewer=target_user).count()
        == 2
    )


def test_assign_to_user_skips_already_assigned_unit_words(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    word = Word.objects.create(word="Hammer", singular_article=1)
    unit = Unit.objects.create(title="Unit A")
    unit_word = UnitWordRelation.objects.create(unit=unit, word=word)
    target_user = get_user_model().objects.create_user(username="reviewer")
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )
    Review.objects.create(unit_word=unit_word, reviewer=target_user)

    request = _post_request(request_factory, {"apply": "1", "user": target_user.pk})
    request.user = admin_user

    unit_admin.assign_to_user(request, Unit.objects.filter(pk=unit.pk))

    assert Review.objects.filter(unit_word=unit_word, reviewer=target_user).count() == 1


def test_assign_to_user_sets_assigned_by_to_acting_admin(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    word = Word.objects.create(word="Hammer", singular_article=1)
    unit = Unit.objects.create(title="Unit A")
    unit.words.add(word)
    target_user = get_user_model().objects.create_user(username="reviewer")
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )

    request = _post_request(request_factory, {"apply": "1", "user": target_user.pk})
    request.user = admin_user

    unit_admin.assign_to_user(request, Unit.objects.filter(pk=unit.pk))

    review = Review.objects.get(unit_word__word=word, reviewer=target_user)
    assert review.assigned_by == admin_user


def test_assign_to_user_is_hidden_from_an_anonymous_user(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    request = request_factory.get("/")
    request.user = AnonymousUser()

    assert "assign_to_user" not in unit_admin.get_actions(request)


def test_assign_to_user_is_offered_to_a_user_who_may_assign(
    unit_admin: UnitAdmin,
    request_factory: RequestFactory,
    client_with_permissions: Callable[..., PermissionClient],
) -> None:
    request = request_factory.get("/")
    request.user = client_with_permissions("can_assign_reviews").user

    assert "assign_to_user" in unit_admin.get_actions(request)


def test_assign_to_user_only_assigns_units_of_the_area_of_the_user(
    unit_admin: UnitAdmin,
    request_factory: RequestFactory,
    client_with_permissions: Callable[..., PermissionClient],
    main_app_area: Area,
) -> None:
    other_area = Area.objects.create(name="Area B")
    own_unit = Unit.objects.create(title="Unit A", area=main_app_area)
    foreign_unit = Unit.objects.create(title="Unit B", area=other_area)
    own_unit_word = UnitWordRelation.objects.create(
        unit=own_unit,
        word=Word.objects.create(word="Hammer", singular_article=1, area=main_app_area),
    )
    UnitWordRelation.objects.create(
        unit=foreign_unit,
        word=Word.objects.create(word="Zange", singular_article=2, area=other_area),
    )
    target_user = get_user_model().objects.create_user(username="reviewer")

    request = _post_request(request_factory, {"apply": "1", "user": target_user.pk})
    request.user = client_with_permissions("can_assign_reviews").user

    unit_admin.assign_to_user(
        request, Unit.objects.filter(pk__in=[own_unit.pk, foreign_unit.pk])
    )

    assert [review.unit_word for review in Review.objects.all()] == [own_unit_word]


def test_bulk_release_allows_a_superuser(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    unit = Unit.objects.create(title="Unit A", released=False)
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )

    request = _post_request(request_factory, {})
    request.user = admin_user

    unit_admin.bulk_release(request, Unit.objects.filter(pk=unit.pk))

    unit.refresh_from_db()
    assert unit.released is True


def test_bulk_release_skips_already_released_units(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    released = Unit.objects.create(title="Unit A", released=True)
    draft = Unit.objects.create(title="Unit B", released=False)
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )

    request = _post_request(request_factory, {})
    request.user = admin_user

    unit_admin.bulk_release(
        request, Unit.objects.filter(pk__in=[released.pk, draft.pk])
    )

    draft.refresh_from_db()
    assert draft.released is True


def test_bulk_actions_are_hidden_from_a_non_superuser(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    editor = get_user_model().objects.create_user(username="editor")
    request = request_factory.get("/")
    request.user = editor

    actions = unit_admin.get_actions(request)

    assert "bulk_release" not in actions
    assert "assign_to_user" not in actions


def test_bulk_release_is_offered_to_a_user_who_may_change_units(
    unit_admin: UnitAdmin,
    request_factory: RequestFactory,
    client_with_permissions: Callable[..., PermissionClient],
) -> None:
    request = request_factory.get("/")
    request.user = client_with_permissions("change_unit").user

    actions = unit_admin.get_actions(request)

    assert "bulk_release" in actions
    assert "assign_to_user" not in actions


def test_bulk_release_allows_an_area_admin_within_their_area(
    unit_admin: UnitAdmin,
    request_factory: RequestFactory,
    client_with_permissions: Callable[..., PermissionClient],
    main_app_area: Area,
) -> None:
    other_area = Area.objects.create(name="Area B")
    own_unit = Unit.objects.create(title="Unit A", area=main_app_area, released=False)
    foreign_unit = Unit.objects.create(title="Unit B", area=other_area, released=False)

    request = _post_request(request_factory, {})
    request.user = client_with_permissions("change_unit").user

    unit_admin.bulk_release(
        request, Unit.objects.filter(pk__in=[own_unit.pk, foreign_unit.pk])
    )

    own_unit.refresh_from_db()
    foreign_unit.refresh_from_db()
    assert own_unit.released is True
    assert foreign_unit.released is False


def test_bulk_release_denies_an_area_admin_without_change_permission(
    unit_admin: UnitAdmin,
    request_factory: RequestFactory,
    client_with_permissions: Callable[..., PermissionClient],
    main_app_area: Area,
) -> None:
    unit = Unit.objects.create(title="Unit A", area=main_app_area, released=False)
    request = _post_request(request_factory, {})
    request.user = client_with_permissions().user

    with pytest.raises(PermissionDenied):
        unit_admin.bulk_release(request, Unit.objects.filter(pk=unit.pk))

    unit.refresh_from_db()
    assert unit.released is False


def test_bulk_release_releases_nothing_for_a_user_without_an_area(
    db: None,
    unit_admin: UnitAdmin,
    request_factory: RequestFactory,
    main_app_area: Area,
) -> None:
    unit = Unit.objects.create(title="Unit A", area=main_app_area, released=False)
    user = get_user_model().objects.create_user(username="no_area")
    user.user_permissions.add(Permission.objects.get(codename="change_unit"))
    request = _post_request(request_factory, {})
    request.user = get_user_model().objects.get(pk=user.pk)

    unit_admin.bulk_release(request, Unit.objects.filter(pk=unit.pk))

    unit.refresh_from_db()
    assert unit.released is False


def test_bulk_actions_are_offered_to_a_superuser(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )
    request = request_factory.get("/")
    request.user = admin_user

    actions = unit_admin.get_actions(request)

    assert "bulk_release" in actions
    assert "assign_to_user" in actions


def test_popup_add_form_leaves_out_the_jobs_and_the_area(
    db: None, unit_admin: UnitAdmin, request_factory: RequestFactory
) -> None:
    """The popup of the job inline only creates the unit, the job saves the
    relation and moves the unit into its area."""
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )
    popup_request = request_factory.get("/", {"_popup": "1"})
    popup_request.user = admin_user
    plain_request = request_factory.get("/")
    plain_request.user = admin_user

    assert "jobs" not in unit_admin.get_fields(popup_request)
    assert "area" not in unit_admin.get_fields(popup_request)
    assert "jobs" in unit_admin.get_fields(plain_request)
    assert "area" in unit_admin.get_fields(plain_request)


def test_saving_the_popup_form_creates_no_job_relation(
    db: None, client: Client
) -> None:
    """Saving a unit from the popup leaves the relation to the job to the job."""
    get_user_model().objects.create_superuser(username="admin", password="password")
    client.login(username="admin", password="password")
    area = Area.objects.create(name="Kolping")
    job = Job.objects.create(name="Baker", area=area)

    response = client.post(
        "/en/admin/cmsv2/unit/add/?_popup=1",
        {
            "title": "Dough",
            "area": area.pk,
            "jobs": [job.pk],
            "description": "",
            "_popup": "1",
            "unit_word_relations-TOTAL_FORMS": "0",
            "unit_word_relations-INITIAL_FORMS": "0",
        },
    )

    assert response.status_code == 200
    unit = Unit.objects.get(title="Dough")
    assert not unit.jobs.exists()


def _word_inline_formset(
    unit: Unit, word: Word
) -> BaseInlineFormSet[UnitWordRelation, Unit, UnitWordRelationForm]:
    """Build the word inline of the unit with one new row that links the word."""
    formset_class = inlineformset_factory(
        Unit,
        UnitWordRelation,
        form=UnitWordRelationForm,
        formset=WordInlineFormSet,
        fields=["word"],
        extra=0,
    )
    return formset_class(
        {
            "words-TOTAL_FORMS": "1",
            "words-INITIAL_FORMS": "0",
            "words-0-word": str(word.pk),
        },
        instance=unit,
        prefix="words",
    )


def test_word_without_units_is_moved_into_the_area_of_the_unit(
    db: None, main_app_area: Area
) -> None:
    """A word created from the popup of the inline ends up in the unit's area."""
    area = Area.objects.create(name="Kolping")
    unit = Unit.objects.create(title="Dough", area=area)
    word = Word.objects.create(word="Mehl", singular_article=1, area=main_app_area)

    formset = _word_inline_formset(unit, word)
    assert formset.is_valid(), (formset.errors, formset.non_form_errors())
    formset.save()

    word.refresh_from_db()
    assert word.area == area
    assert list(unit.words.all()) == [word]


def test_word_used_in_a_unit_of_another_area_is_rejected(
    db: None, main_app_area: Area
) -> None:
    area = Area.objects.create(name="Kolping")
    unit = Unit.objects.create(title="Dough", area=area)
    other_unit = Unit.objects.create(title="Bread", area=main_app_area)
    word = Word.objects.create(word="Mehl", singular_article=1, area=main_app_area)
    other_unit.words.add(word)

    formset = _word_inline_formset(unit, word)

    assert not formset.is_valid()
    word.refresh_from_db()
    assert word.area == main_app_area


def test_word_popup_leaves_out_the_area_and_the_units(
    db: None, request_factory: RequestFactory
) -> None:
    """The popup of the word inline only creates the word, the unit saves the
    relation and moves the word into its area."""
    word_admin = WordAdmin(Word, admin.site)
    admin_user = get_user_model().objects.create_superuser(
        username="admin", password="password"
    )
    popup_request = request_factory.get("/", {"_popup": "1"})
    popup_request.user = admin_user
    plain_request = request_factory.get("/")
    plain_request.user = admin_user

    assert "area" not in flatten_fieldsets(word_admin.get_fieldsets(popup_request))
    assert "area" in flatten_fieldsets(word_admin.get_fieldsets(plain_request))
    assert WordUnitInline not in word_admin.get_inlines(popup_request, None)
    assert WordUnitInline in word_admin.get_inlines(plain_request, None)
