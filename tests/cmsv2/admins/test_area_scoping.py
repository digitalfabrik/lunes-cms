"""
Tests for the area behaviour of the admin: which content a user sees, who may
assign an area, and the guards on the job actions.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.contrib import admin
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet, inlineformset_factory
from django.http import HttpRequest
from django.test import Client, RequestFactory

from lunes_cms.cmsv2.admins.area_admin import AreaAdmin, AreaCodeInline
from lunes_cms.cmsv2.admins.area_filters import AreaListFilter
from lunes_cms.cmsv2.admins.feedback_admin import FeedbackAdmin
from lunes_cms.cmsv2.admins.job_admin import JobAdmin, JobAdminForm
from lunes_cms.cmsv2.admins.unit_admin import (
    UnitAdmin,
    UnitAdminForm,
    UnitWordRelationAdmin,
)
from lunes_cms.cmsv2.admins.word_admin import WordAdmin, WordAdminForm
from lunes_cms.cmsv2.admins.word_inlines import UnitInlineFormSet
from lunes_cms.cmsv2.areas import administered_areas
from lunes_cms.cmsv2.models import (
    Area,
    AreaAccessToken,
    AreaCode,
    Feedback,
    Job,
    Unit,
    Word,
)
from lunes_cms.cmsv2.models.unit import UnitWordRelation


@pytest.fixture
def request_factory() -> RequestFactory:
    return RequestFactory()


@pytest.fixture
def job_admin() -> JobAdmin:
    return JobAdmin(Job, admin.site)


@pytest.fixture
def area(db: None) -> Area:
    return Area.objects.create(name="Kolping")


def _user(username: str, **kwargs: Any) -> User:
    """Create a user in a group, as ``BaseAdmin.save_model()`` expects."""
    user = get_user_model().objects.create_user(username=username, **kwargs)
    user.groups.add(Group.objects.get_or_create(name="Content managers")[0])
    return user


def _get_request(request_factory: RequestFactory, user: User) -> HttpRequest:
    request = request_factory.get("/")
    request.user = user
    return request


def _post_request(request_factory: RequestFactory, user: User) -> HttpRequest:
    request = request_factory.post("/")
    request.user = user
    request.session = {}  # type: ignore[assignment]
    request._messages = FallbackStorage(request)  # type: ignore[attr-defined]
    return request


def test_job_admin_queryset_is_scoped_to_the_area(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """
    An area administrator only sees the jobs of their own area, and a user
    who administers no area at all sees nothing (#1016).
    """
    area_job = Job.objects.create(name="Area job", area=area)
    Job.objects.create(name="Main job")
    admin_user = _user("area-admin")
    area.admins.add(admin_user)

    visible = job_admin.get_queryset(_get_request(request_factory, admin_user))

    assert set(visible) == {area_job}
    plain_visible = set(
        job_admin.get_queryset(_get_request(request_factory, _user("plain")))
    )
    assert plain_visible == set()


def test_content_admin_querysets_are_scoped_to_the_area(
    area: Area, request_factory: RequestFactory
) -> None:
    """The same scoping applies to units, words and their relations."""
    area_unit = Unit.objects.create(title="Area unit", area=area)
    area_unit.jobs.add(Job.objects.create(name="Area job", area=area))
    main_unit = Unit.objects.create(title="Main unit")
    main_unit.jobs.add(Job.objects.create(name="Main job"))
    # Only the area content is asserted exactly, the database may hold
    # fixture content of the main app as well.
    area_word = Word.objects.create(word="Bereichswort", singular_article=1, area=area)
    main_word = Word.objects.create(word="Hauptwort", singular_article=1)
    area_relation = UnitWordRelation.objects.create(unit=area_unit, word=area_word)
    main_relation = UnitWordRelation.objects.create(unit=main_unit, word=main_word)

    admin_user = _user("area-admin")
    area.admins.add(admin_user)
    request = _get_request(request_factory, admin_user)

    assert set(UnitAdmin(Unit, admin.site).get_queryset(request)) == {area_unit}
    assert set(WordAdmin(Word, admin.site).get_queryset(request)) == {area_word}
    relations = set(
        UnitWordRelationAdmin(UnitWordRelation, admin.site).get_queryset(request)
    )
    assert area_relation in relations
    assert main_relation not in relations


def test_feedback_admin_queryset_requires_area_and_creator_group(
    area: Area, request_factory: RequestFactory
) -> None:
    """
    Feedback is only visible if the viewer both administers the job's area
    AND belongs to the group that created the job, combining the legacy
    creator-group scoping with the newer area scoping.
    """
    content_managers = Group.objects.get_or_create(name="Content managers")[0]
    other_group = Group.objects.get_or_create(name="Other group")[0]

    own_group_area_job = Job.objects.create(
        name="Own group, area job", area=area, created_by=content_managers
    )
    other_group_area_job = Job.objects.create(
        name="Other group, area job", area=area, created_by=other_group
    )
    own_group_main_job = Job.objects.create(
        name="Own group, main job", created_by=content_managers
    )

    job_type = ContentType.objects.get_for_model(Job)
    own_group_area_feedback = Feedback.objects.create(
        content_type=job_type, object_id=own_group_area_job.pk, comment="a"
    )
    Feedback.objects.create(
        content_type=job_type, object_id=other_group_area_job.pk, comment="b"
    )
    Feedback.objects.create(
        content_type=job_type, object_id=own_group_main_job.pk, comment="c"
    )

    # `_user()` puts every user into "Content managers", so this admin
    # matches the group of `own_group_area_job` and `own_group_main_job`.
    admin_user = _user("area-admin")
    area.admins.add(admin_user)

    visible = set(
        FeedbackAdmin(Feedback, admin.site).get_queryset(
            _get_request(request_factory, admin_user)
        )
    )

    assert visible == {own_group_area_feedback}
    plain_visible = set(
        FeedbackAdmin(Feedback, admin.site).get_queryset(
            _get_request(request_factory, _user("plain"))
        )
    )
    assert plain_visible == set()


def test_feedback_display_methods_survive_a_deleted_content_object(
    db: None,
) -> None:
    """
    ``content_object`` is a generic foreign key, not a real one, so deleting
    the job, unit or word a feedback entry refers to neither deletes nor
    protects the entry — it just leaves ``content_object`` resolving to
    ``None``. The list display methods must say so instead of crashing the
    whole changelist for every entry or leaving the column blank.
    """
    job = Job.objects.create(name="Vanishing job")
    job_type = ContentType.objects.get_for_model(Job)
    feedback = Feedback.objects.create(
        content_type=job_type, object_id=job.pk, comment="x"
    )
    job.delete()
    feedback.refresh_from_db()

    assert feedback.content_object is None
    assert FeedbackAdmin(Feedback, admin.site).area(feedback) == "No longer available"
    assert str(feedback.content_object_link()) == "No longer available"


def test_save_model_assigns_the_area_of_the_creator(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """A job created by an area administrator lands in their area."""
    admin_user = _user("area-admin")
    area.admins.add(admin_user)
    job = Job(name="New job")

    job_admin.save_model(
        _post_request(request_factory, admin_user), job, form=None, change=False  # type: ignore[arg-type]
    )

    job.refresh_from_db()
    assert job.area == area


def test_save_model_leaves_jobs_of_other_users_without_an_area(
    db: None, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """A content manager without an area keeps creating main app jobs."""
    plain_user = _user("plain")
    job = Job(name="New job")

    job_admin.save_model(
        _post_request(request_factory, plain_user), job, form=None, change=False  # type: ignore[arg-type]
    )

    job.refresh_from_db()
    assert job.area == Area.objects.get(is_main_app=True)


CONTENT_ADMINS = [
    pytest.param(JobAdmin, Job, id="job"),
    pytest.param(UnitAdmin, Unit, id="unit"),
    pytest.param(WordAdmin, Word, id="word"),
]


@pytest.mark.parametrize(("admin_class", "model"), CONTENT_ADMINS)
def test_content_admins_restrict_the_area_field_the_same_way(
    area: Area, request_factory: RequestFactory, admin_class: Any, model: Any
) -> None:
    """
    Jobs, units and words share the rules for their area field: only
    superusers move content between areas, an administrator of several areas
    picks one of their own areas on the add form (#1061).
    """
    model_admin = admin_class(model, admin.site)
    single_area_admin = _user("single")
    area.admins.add(single_area_admin)
    multi_area_admin = _user("multi")
    area.admins.add(multi_area_admin)
    Area.objects.create(name="Second").admins.add(multi_area_admin)
    superuser = _user("root", is_superuser=True)

    assert "area" in model_admin.get_readonly_fields(
        _get_request(request_factory, single_area_admin)
    )
    multi_request = _get_request(request_factory, multi_area_admin)
    assert "area" not in model_admin.get_readonly_fields(multi_request)
    field = model_admin.formfield_for_dbfield(
        model._meta.get_field("area"), multi_request
    )
    assert list(field.queryset) == list(administered_areas(multi_area_admin))
    assert field.widget.can_add_related is False
    assert "area" not in model_admin.get_readonly_fields(
        _get_request(request_factory, superuser)
    )


@pytest.mark.parametrize(("admin_class", "model"), CONTENT_ADMINS)
def test_content_admins_preselect_the_default_area_of_the_user(
    area: Area, request_factory: RequestFactory, admin_class: Any, model: Any
) -> None:
    """
    New content is put into the only area of a single-area administrator,
    and into the main app for superusers and administrators of several areas
    that include the main app (#1061).
    """
    model_admin = admin_class(model, admin.site)
    main_app_area = Area.objects.get(is_main_app=True)
    single_area_admin = _user("single")
    area.admins.add(single_area_admin)
    multi_area_admin = _user("multi")
    area.admins.add(multi_area_admin)
    main_app_area.admins.add(multi_area_admin)
    superuser = _user("root", is_superuser=True)

    def preselected(user: User) -> Area:
        request = _get_request(request_factory, user)
        return model_admin.get_form(request, None)().instance.area

    assert preselected(single_area_admin) == area
    assert preselected(multi_area_admin) == main_app_area
    assert preselected(superuser) == main_app_area


def test_unit_and_word_of_a_single_area_admin_land_in_their_area(
    area: Area, client: Client
) -> None:
    """
    Adding a word and a unit through the admin puts them into the area of a
    single-area administrator, even though they never see the area field.
    """
    admin_user = _user("single", is_staff=True)
    admin_user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="cmsv2",
            codename__in=["add_word", "view_word", "add_unit", "view_unit"],
        )
    )
    area.admins.add(admin_user)
    area_job = Job.objects.create(name="Area job", area=area)
    client.force_login(admin_user)

    word_response = client.post(
        "/en/admin/cmsv2/word/add/",
        {
            "word": "Bereichshammer",
            "singular_article": 1,
            "word_type": "Nomen",
            "grammatical_gender": "",
            "audio_check_status": "NOT_CHECKED",
            "image_check_status": "NOT_CHECKED",
            "example_sentence_check_status": "NOT_CHECKED",
            "alternative_words-TOTAL_FORMS": "0",
            "alternative_words-INITIAL_FORMS": "0",
            "unit_word_relations-TOTAL_FORMS": "0",
            "unit_word_relations-INITIAL_FORMS": "0",
        },
    )
    unit_response = client.post(
        "/en/admin/cmsv2/unit/add/",
        {
            "title": "Bereichswerkzeug",
            "description": "",
            "jobs": [area_job.pk],
            "unit_word_relations-TOTAL_FORMS": "0",
            "unit_word_relations-INITIAL_FORMS": "0",
        },
    )

    assert word_response.status_code == 302, word_response.context[
        "adminform"
    ].form.errors
    assert unit_response.status_code == 302, unit_response.context["errors"]
    assert Word.objects.get(word="Bereichshammer").area == area
    assert Unit.objects.get(title="Bereichswerkzeug").area == area


def test_area_field_is_read_only_for_area_admins(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """
    Only superusers move a job between areas. An administrator of several
    areas still has to pick one on the add form.
    """
    single_area_admin = _user("single")
    area.admins.add(single_area_admin)
    second_area = Area.objects.create(name="Second")
    multi_area_admin = _user("multi")
    area.admins.add(multi_area_admin)
    second_area.admins.add(multi_area_admin)
    superuser = _user("root", is_superuser=True)

    single_request = _get_request(request_factory, single_area_admin)
    assert "area" in job_admin.get_readonly_fields(single_request)

    multi_request = _get_request(request_factory, multi_area_admin)
    assert "area" not in job_admin.get_readonly_fields(multi_request)
    job = Job.objects.create(name="Job", area=area)
    assert "area" in job_admin.get_readonly_fields(multi_request, job)

    assert "area" not in job_admin.get_readonly_fields(
        _get_request(request_factory, superuser)
    )


def test_area_is_preselected_on_the_add_form_for_a_single_area_admin(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """
    The area field is read-only for a single-area administrator, so its
    displayed value has to come from somewhere other than the field's own
    ``initial`` — a fresh, unsaved job otherwise defaults to the main app
    area, not the administrator's own one (#1016).
    """
    single_area_admin = _user("single")
    area.admins.add(single_area_admin)
    request = _get_request(request_factory, single_area_admin)

    form = job_admin.get_form(request, None)()

    assert form.instance.area == area


def test_area_is_not_preselected_for_a_multi_area_admin_or_on_change(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """
    The preselection is specific to the single-area, read-only case: a
    multi-area administrator still picks from their own areas via the
    editable widget (see :meth:`formfield_for_foreignkey`), and an existing
    job keeps its own area regardless of who is editing it.
    """
    second_area = Area.objects.create(name="Second area")
    multi_area_admin = _user("multi")
    area.admins.add(multi_area_admin)
    second_area.admins.add(multi_area_admin)
    add_request = _get_request(request_factory, multi_area_admin)

    add_form = job_admin.get_form(add_request, None)()
    # Neither area is the main app, so the first of their own areas is
    # preselected, see test_default_area_per_user_kind.
    assert add_form["area"].value() == area.pk

    single_area_admin = _user("single")
    area.admins.add(single_area_admin)
    job = Job.objects.create(name="Existing job", area=second_area)
    change_request = _get_request(request_factory, single_area_admin)

    change_form = job_admin.get_form(change_request, job)(instance=job)
    assert change_form.instance.area == second_area


def test_duplicate_jobs_skips_jobs_of_an_area(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """
    Duplicating a job of an area would share its units with a second job, so
    those jobs are skipped.
    """
    Job.objects.create(name="Area job", area=area)
    Job.objects.create(name="Main job")

    job_admin.duplicate_jobs(
        _post_request(request_factory, _user("root", is_superuser=True)),
        Job.objects.filter(name__in=["Area job", "Main job"]),
    )

    assert Job.objects.filter(name__startswith="Area job").count() == 1
    assert Job.objects.filter(name__startswith="Main job").count() == 2


def test_unit_admin_form_rejects_mixing_areas(area: Area) -> None:
    """The unit form refuses to assign a unit of an area to a second job."""
    area_job = Job.objects.create(name="Area job", area=area)
    main_job = Job.objects.create(name="Main job")
    unit = Unit.objects.create(title="Unit", area=area)
    unit.jobs.add(area_job)

    form = UnitAdminForm(
        data={"title": "Unit", "area": area.pk, "jobs": [area_job.pk, main_job.pk]},
        instance=unit,
    )

    assert not form.is_valid()
    assert "jobs" in form.errors


def test_unit_admin_form_rejects_a_job_of_another_area(area: Area) -> None:
    """A unit can only be assigned to jobs of its own area."""
    main_job = Job.objects.create(name="Main job")

    form = UnitAdminForm(data={"title": "Unit", "area": area.pk, "jobs": [main_job.pk]})

    assert not form.is_valid()
    assert form.errors["jobs"] == [
        f'The job "{main_job}" belongs to area "{main_job.area}", but this unit '
        f'belongs to area "{area}".'
    ]


def test_unit_admin_form_rejects_moving_a_unit_whose_word_is_shared(
    area: Area,
) -> None:
    """A unit sharing a word with another unit cannot be moved into an area."""
    unit = Unit.objects.create(title="Unit")
    word = Word.objects.create(word="Hammer", singular_article=1)
    UnitWordRelation.objects.create(unit=unit, word=word)
    UnitWordRelation.objects.create(
        unit=Unit.objects.create(title="Other unit"), word=word
    )

    form = UnitAdminForm(data={"title": "Unit", "area": area.pk}, instance=unit)

    assert not form.is_valid()
    assert "area" in form.errors


def test_word_admin_form_rejects_moving_a_word_used_in_a_unit(area: Area) -> None:
    """
    A word used in units has to stay in the area of those units, so it can
    only be moved together with them.
    """
    word = Word.objects.create(word="Hammer", singular_article=1)
    UnitWordRelation.objects.create(unit=Unit.objects.create(title="Unit"), word=word)
    form = WordAdminForm(instance=word)

    form.cleaned_data = {"area": area}
    with pytest.raises(ValidationError):
        form.clean_area()

    form.cleaned_data = {"area": word.area}
    assert form.clean_area() == word.area


def test_moving_a_unit_moves_its_words_along(area: Area, client: Client) -> None:
    """
    Saving a unit with a new area, and jobs of that area, takes its words into
    that area.
    """
    superuser = get_user_model().objects.create_superuser(
        username="root-move-unit", email="root@example.com", password="secret"
    )
    client.force_login(superuser)
    area_job = Job.objects.create(name="Area job", area=area)
    unit = Unit.objects.create(title="Unit")
    unit.jobs.add(Job.objects.create(name="Main job"))
    word = Word.objects.create(word="Hammer", singular_article=1)
    relation = UnitWordRelation.objects.create(unit=unit, word=word)

    response = client.post(
        f"/en/admin/cmsv2/unit/{unit.pk}/change/",
        {
            "title": "Unit",
            "area": area.pk,
            "description": "",
            "jobs": [area_job.pk],
            "unit_word_relations-TOTAL_FORMS": "1",
            "unit_word_relations-INITIAL_FORMS": "1",
            "unit_word_relations-MIN_NUM_FORMS": "0",
            "unit_word_relations-MAX_NUM_FORMS": "1000",
            "unit_word_relations-0-id": str(relation.pk),
            "unit_word_relations-0-unit": str(unit.pk),
            "unit_word_relations-0-word": str(word.pk),
            "unit_word_relations-0-example_sentence": "",
            "unit_word_relations-0-example_sentence_check_status": "NOT_CHECKED",
        },
    )

    assert response.status_code == 302, response.context["errors"]
    unit.refresh_from_db()
    word.refresh_from_db()
    assert unit.area == area
    assert word.area == area


def test_moving_a_job_moves_its_units_and_words_along(
    area: Area, client: Client
) -> None:
    """Saving a job with a new area takes its units and words into that area."""
    superuser = get_user_model().objects.create_superuser(
        username="root-move-job", email="root@example.com", password="secret"
    )
    client.force_login(superuser)
    job = Job.objects.create(name="Job")
    unit = Unit.objects.create(title="Unit")
    link = Unit.jobs.through.objects.create(unit=unit, job=job)
    word = Word.objects.create(word="Hammer", singular_article=1)
    UnitWordRelation.objects.create(unit=unit, word=word)

    response = client.post(
        f"/en/admin/cmsv2/job/{job.pk}/change/",
        {
            "name": "Job",
            "area": area.pk,
            "Unit_jobs-TOTAL_FORMS": "1",
            "Unit_jobs-INITIAL_FORMS": "1",
            "Unit_jobs-MIN_NUM_FORMS": "0",
            "Unit_jobs-MAX_NUM_FORMS": "1000",
            "Unit_jobs-0-id": str(link.pk),
            "Unit_jobs-0-job": str(job.pk),
            "Unit_jobs-0-unit": str(unit.pk),
        },
    )

    assert response.status_code == 302, response.status_code
    unit.refresh_from_db()
    word.refresh_from_db()
    assert unit.area == area
    assert word.area == area


def test_codes_are_managed_on_the_area_page(area: Area, client: Client) -> None:
    """
    The codes of an area are added, changed and removed on its change page,
    and an invalid code is refused there.
    """
    superuser = get_user_model().objects.create_superuser(
        username="root-codes", email="root@example.com", password="secret"
    )
    client.force_login(superuser)
    url = f"/en/admin/cmsv2/area/{area.pk}/change/"
    response = client.get(url)
    assert response.status_code == 200
    assert b"codes-TOTAL_FORMS" in response.content
    assert b"access_tokens-" not in response.content

    form_data = {
        "name": area.name,
        "admins": [],
        "codes-TOTAL_FORMS": "1",
        "codes-INITIAL_FORMS": "0",
        "codes-MIN_NUM_FORMS": "0",
        "codes-MAX_NUM_FORMS": "1000",
        "codes-0-id": "",
        "codes-0-area": str(area.pk),
    }

    rejected = client.post(url, {**form_data, "codes-0-code": "short"})
    assert rejected.status_code == 200
    assert not AreaCode.objects.exists()

    accepted = client.post(url, {**form_data, "codes-0-code": "KOLPING1"})
    assert accepted.status_code == 302
    assert list(area.codes.values_list("code", flat=True)) == ["KOLPING1"]


def test_admin_change_lists_render_with_the_area_column(
    area: Area, client: Client
) -> None:
    """
    Render the job, unit and word lists once to make sure the admin
    configuration of their area column and filter holds together.
    """
    superuser = get_user_model().objects.create_superuser(
        username="root-render", email="root@example.com", password="secret"
    )
    client.force_login(superuser)
    unit = Unit.objects.create(title="Area unit", area=area)
    unit.jobs.add(Job.objects.create(name="Area job", area=area))
    word = Word.objects.create(word="Bereichswort", singular_article=1, area=area)
    UnitWordRelation.objects.create(unit=unit, word=word)

    for url in (
        "/en/admin/cmsv2/area/",
        "/en/admin/cmsv2/job/",
        "/en/admin/cmsv2/unit/",
        "/en/admin/cmsv2/word/",
    ):
        assert client.get(url).status_code == 200, url


def test_job_form_refuses_an_area_for_a_job_with_shared_units(area: Area) -> None:
    """
    Moving a job whose units are shared with other jobs into an area is
    refused, because its content would not belong to the area alone.
    """
    job = Job.objects.create(name="Job")
    unit = Unit.objects.create(title="Shared unit")
    unit.jobs.add(job, Job.objects.create(name="Other job"))

    form = JobAdminForm(data={"name": "Job", "area": area.pk}, instance=job)

    assert not form.is_valid()
    assert "area" in form.errors


def test_job_form_accepts_an_area_for_a_job_that_owns_its_units(area: Area) -> None:
    """A job whose units belong to it alone may be moved into an area."""
    job = Job.objects.create(name="Job")
    unit = Unit.objects.create(title="Own unit")
    unit.jobs.add(job)

    form = JobAdminForm(data={"name": "Job", "area": area.pk}, instance=job)

    assert form.is_valid(), form.errors


def test_area_is_preselected_and_required_for_area_admins(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """
    An area administrator cannot leave the area of a new job empty and can
    only pick one of their own areas.
    """
    second_area = Area.objects.create(name="Second area")
    user = _user("multi")
    area.admins.add(user)
    second_area.admins.add(user)

    field = job_admin.formfield_for_foreignkey(
        Job._meta.get_field("area"), _get_request(request_factory, user)
    )

    assert field is not None and field.queryset is not None
    assert field.required is True
    assert list(field.queryset) == [area, second_area]


def test_area_field_offers_no_related_object_shortcuts(
    area: Area, job_admin: JobAdmin, request_factory: RequestFactory
) -> None:
    """
    A job's area field must not offer to add, change, view or delete an area
    from its own edit form: a superuser holds all four permissions on
    ``Area``, so Django would otherwise wrap the field with those icons by
    default — a confusing (in the delete case, dangerous) shortcut nobody
    needs here, and one whose "Löschen" icon title also broke the e2e suite
    by giving the page a second element matching that name. The area's own
    change and list pages are one click away regardless.
    """
    superuser = _user("root", is_superuser=True)
    field = job_admin.formfield_for_dbfield(
        Job._meta.get_field("area"), _get_request(request_factory, superuser)
    )

    assert field.widget.can_add_related is False
    assert field.widget.can_change_related is False
    assert field.widget.can_delete_related is False
    assert field.widget.can_view_related is False


def test_area_admin_can_add_a_unit_with_a_word_of_the_own_area(
    area: Area, client: Client
) -> None:
    """
    Adding a unit of the own area together with a word that is already used in
    that area must work: the unit is not saved yet while the inline is
    validated, so the area comes from the form.
    """
    admin_user = get_user_model().objects.create_superuser(
        username="root-add", email="root@example.com", password="secret"
    )
    client.force_login(admin_user)
    area_job = Job.objects.create(name="Area job", area=area)
    existing_unit = Unit.objects.create(title="Existing unit", area=area)
    existing_unit.jobs.add(area_job)
    word = Word.objects.create(word="Hammer", singular_article=1, area=area)
    UnitWordRelation.objects.create(unit=existing_unit, word=word)

    response = client.post(
        "/en/admin/cmsv2/unit/add/",
        {
            "title": "New unit",
            "area": area.pk,
            "description": "",
            "jobs": [area_job.pk],
            "unit_word_relations-TOTAL_FORMS": "1",
            "unit_word_relations-INITIAL_FORMS": "0",
            "unit_word_relations-MIN_NUM_FORMS": "0",
            "unit_word_relations-MAX_NUM_FORMS": "1000",
            "unit_word_relations-0-word": str(word.pk),
            "unit_word_relations-0-example_sentence": "",
            "unit_word_relations-0-example_sentence_check_status": "NOT_CHECKED",
        },
    )

    assert response.status_code == 302, response.status_code
    assert Unit.objects.filter(title="New unit", jobs=area_job).exists()


def test_area_admin_denies_users_without_area_or_permission(
    db: None, request_factory: RequestFactory
) -> None:
    """A user who administers no area gets nothing, a superuser gets everything."""
    area_admin = AreaAdmin(Area, admin.site)
    plain_request = _get_request(request_factory, _user("plain"))
    superuser_request = _get_request(request_factory, _user("root", is_superuser=True))

    assert area_admin.has_module_permission(plain_request) is False
    assert area_admin.has_view_permission(plain_request) is False
    assert area_admin.has_add_permission(plain_request) is False
    assert area_admin.has_change_permission(plain_request) is False
    assert area_admin.has_delete_permission(plain_request) is False
    assert area_admin.has_module_permission(superuser_request) is True
    assert area_admin.has_change_permission(superuser_request) is True


def _area_manager(username: str, *areas: Area, codenames: tuple[str, ...]) -> User:
    """An administrator of the given areas holding the given area permissions."""
    user = _user(username, is_staff=True, password="secret")
    for area in areas:
        area.admins.add(user)
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="cmsv2", codename__in=codenames
        )
    )
    return user


def _area_form_data(**overrides: str) -> dict[str, str]:
    """The POST data of an area change form with every inline left untouched."""
    return {
        "primary_color": "",
        "learning_color": "",
        "training_color": "",
        "landing_page_logo_color": "",
        "welcome_title": "",
        "welcome_subtitle": "",
        "additional_information_title": "",
        "additional_information": "",
        "additional_information_url": "",
        "additional_information_url_label": "",
        "codes-TOTAL_FORMS": "0",
        "codes-INITIAL_FORMS": "0",
        "codes-MIN_NUM_FORMS": "0",
        "codes-MAX_NUM_FORMS": "1000",
        **overrides,
    }


def test_area_admin_with_permission_manages_only_their_own_area(
    area: Area, request_factory: RequestFactory
) -> None:
    """The permission alone is not enough, the user has to administer the area too."""
    other = Area.objects.create(name="Telc")
    area_admin = AreaAdmin(Area, admin.site)
    manager = _area_manager("manager", area, codenames=("view_area", "change_area"))
    request = _get_request(request_factory, manager)

    assert area_admin.has_module_permission(request) is True
    assert area_admin.has_view_permission(request, area) is True
    assert area_admin.has_change_permission(request, area) is True
    assert area_admin.has_view_permission(request, other) is False
    assert area_admin.has_change_permission(request, other) is False
    assert set(area_admin.get_queryset(request)) == {area}


def test_area_admin_without_permission_sees_no_area(area: Area, client: Client) -> None:
    """Administering an area grants no permission on the areas by itself."""
    client.force_login(_area_manager("bare", area, codenames=()))

    assert client.get("/en/admin/cmsv2/area/").status_code == 403
    assert client.get(f"/en/admin/cmsv2/area/{area.pk}/change/").status_code == 403


def test_user_with_permission_but_no_area_sees_no_area(
    area: Area, client: Client
) -> None:
    """The permission without an area to administer shows nothing."""
    client.force_login(_area_manager("nowhere", codenames=("view_area", "change_area")))

    assert client.get("/en/admin/cmsv2/area/").status_code == 403
    assert client.get(f"/en/admin/cmsv2/area/{area.pk}/change/").status_code == 403


def test_area_admin_cannot_add_or_delete_areas(
    area: Area, request_factory: RequestFactory
) -> None:
    """Creating and deleting areas stays with the superusers."""
    area_admin = AreaAdmin(Area, admin.site)
    manager = _area_manager(
        "manager",
        area,
        codenames=("view_area", "change_area", "add_area", "delete_area"),
    )
    request = _get_request(request_factory, manager)

    assert area_admin.has_add_permission(request) is False
    assert area_admin.has_delete_permission(request, area) is False


def test_area_admin_cannot_change_name_or_administrators(
    area: Area, request_factory: RequestFactory
) -> None:
    """Both stay with the superusers, everything else is open to the area admin."""
    area_admin = AreaAdmin(Area, admin.site)
    manager = _area_manager("manager", area, codenames=("view_area", "change_area"))
    superuser = _user("root", is_superuser=True)

    readonly = area_admin.get_readonly_fields(
        _get_request(request_factory, manager), area
    )
    assert {"name", "admins"} <= set(readonly)
    assert "primary_color" not in readonly
    assert "name" not in area_admin.get_readonly_fields(
        _get_request(request_factory, superuser), area
    )


def test_area_admin_edits_their_own_area_through_the_admin(
    area: Area, client: Client
) -> None:
    """Colors and codes are saved, the name and the administrators are not."""
    other = Area.objects.create(name="Telc")
    manager = _area_manager(
        "manager",
        area,
        codenames=(
            "view_area",
            "change_area",
            "view_areacode",
            "add_areacode",
            "change_areacode",
            "delete_areacode",
            "view_areaaccesstoken",
        ),
    )
    client.force_login(manager)
    url = f"/en/admin/cmsv2/area/{area.pk}/change/"

    assert client.get(url).status_code == 200
    assert client.get(f"/en/admin/cmsv2/area/{other.pk}/change/").status_code == 302

    response = client.post(
        url,
        _area_form_data(
            name="Hijacked",
            primary_color="#112233",
            **{
                "codes-TOTAL_FORMS": "1",
                "codes-0-id": "",
                "codes-0-area": str(area.pk),
                "codes-0-code": "KOLPING9",
            },
        ),
    )

    assert response.status_code == 302, response.content
    area.refresh_from_db()
    assert area.name == "Kolping"
    assert area.primary_color == "#112233"
    assert list(area.admins.all()) == [manager]
    assert AreaCode.objects.filter(area=area, code="KOLPING9").exists()


TOKEN_LIST_URL = "/en/admin/cmsv2/areaaccesstoken/"


@pytest.fixture
def token(area: Area) -> AreaAccessToken:
    code = AreaCode.objects.create(area=area, code="OWNCODE1")
    return AreaAccessToken.issue(code, installation_id="device")[0]


def test_token_list_is_scoped_and_paginated(
    area: Area, token: AreaAccessToken, client: Client
) -> None:
    other = Area.objects.create(name="Telc")
    foreign, _ = AreaAccessToken.issue(
        AreaCode.objects.create(area=other, code="OTHERCODE1")
    )
    manager = _area_manager(
        "manager", area, codenames=("view_area", "view_areaaccesstoken")
    )
    client.force_login(manager)
    response = client.get(TOKEN_LIST_URL)
    assert response.status_code == 200
    assert token.token_prefix.encode() in response.content
    assert foreign.token_prefix.encode() not in response.content
    assert token.token_hash.encode() not in response.content

    client.force_login(_user("root", is_staff=True, is_superuser=True))
    response = client.get(TOKEN_LIST_URL)
    assert list(response.context["cl"].result_list) == [foreign, token]
    assert foreign.token_hash.encode() not in response.content
    for _ in range(24):
        AreaAccessToken.issue(token.code)
    response = client.get(TOKEN_LIST_URL)
    assert len(response.context["cl"].result_list) == 25
    response = client.get(TOKEN_LIST_URL, {"p": 2})
    assert list(response.context["cl"].result_list) == [token]


def test_area_admin_revokes_tokens_of_their_own_area_only(
    area: Area, token: AreaAccessToken, client: Client
) -> None:
    other = Area.objects.create(name="Telc")
    foreign, _ = AreaAccessToken.issue(
        AreaCode.objects.create(area=other, code="OTHERCODE1")
    )
    manager = _area_manager(
        "manager", area, codenames=("change_area", "change_areaaccesstoken")
    )
    client.force_login(manager)
    foreign_url = f"{TOKEN_LIST_URL}{foreign.pk}/change/"
    assert client.get(foreign_url).status_code == 302
    client.post(foreign_url, {"revoked": "on"})
    foreign.refresh_from_db()
    assert not foreign.revoked

    url = f"{TOKEN_LIST_URL}{token.pk}/change/"
    response = client.get(url)
    assert response.status_code == 200
    assert token.token_hash.encode() not in response.content
    assert list(response.context["adminform"].form.fields) == ["revoked"]
    response = client.post(
        url,
        {
            "revoked": "on",
            "area": other.pk,
            "code": foreign.code_id,
            "installation_id": "changed",
            "token_hash": "changed",
            "token_prefix": "changed",
        },
    )
    assert response.status_code == 302
    saved = AreaAccessToken.objects.get(pk=token.pk)
    assert saved.revoked
    assert saved.area == area
    assert saved.code == token.code
    assert saved.installation_id == token.installation_id
    assert saved.token_hash == token.token_hash
    assert saved.token_prefix == token.token_prefix


@pytest.mark.parametrize(
    "codenames",
    [
        ("view_area", "view_areaaccesstoken"),
        ("change_area", "view_areaaccesstoken"),
        ("view_area", "change_areaaccesstoken"),
    ],
)
def test_token_viewer_cannot_revoke(
    area: Area, token: AreaAccessToken, client: Client, codenames: tuple[str, ...]
) -> None:
    client.force_login(_area_manager("viewer", area, codenames=codenames))
    url = f"{TOKEN_LIST_URL}{token.pk}/change/"
    response = client.get(url)
    assert response.status_code == 200
    assert token.token_hash.encode() not in response.content
    assert client.post(url, {"revoked": "on"}).status_code == 403
    token.refresh_from_db()
    assert not token.revoked


@pytest.mark.parametrize("codenames", [("change_area",), ("change_areaaccesstoken",)])
def test_token_admin_requires_both_permissions(
    area: Area, token: AreaAccessToken, client: Client, codenames: tuple[str, ...]
) -> None:
    client.force_login(_area_manager("manager", area, codenames=codenames))
    assert client.get(TOKEN_LIST_URL).status_code == 403
    url = f"{TOKEN_LIST_URL}{token.pk}/change/"
    assert client.get(url).status_code == 403
    assert client.post(url, {"revoked": "on"}).status_code == 403


def test_token_admin_requires_an_administered_area(
    token: AreaAccessToken, client: Client
) -> None:
    manager = _area_manager(
        "manager", codenames=("change_area", "change_areaaccesstoken")
    )
    client.force_login(manager)
    assert client.get(TOKEN_LIST_URL).status_code == 403
    url = f"{TOKEN_LIST_URL}{token.pk}/change/"
    assert client.get(url).status_code == 403
    assert client.post(url, {"revoked": "on"}).status_code == 403
    token.refresh_from_db()
    assert not token.revoked


def test_superuser_cannot_add_or_delete_tokens(
    token: AreaAccessToken, client: Client
) -> None:
    client.force_login(_user("root", is_staff=True, is_superuser=True))
    assert client.post(f"{TOKEN_LIST_URL}add/").status_code == 403
    url = f"{TOKEN_LIST_URL}{token.pk}/delete/"
    assert client.post(url, {"post": "yes"}).status_code == 403
    assert list(AreaAccessToken.objects.all()) == [token]


def test_area_list_shows_an_area_admin_only_their_own_areas(
    area: Area, client: Client
) -> None:
    """The list is the same page for everybody, narrowed to the user's areas."""
    Area.objects.create(name="Telc")
    manager = _area_manager("manager", area, codenames=("view_area",))
    client.force_login(manager)

    response = client.get("/en/admin/cmsv2/area/")

    assert response.status_code == 200
    assert set(response.context["cl"].queryset) == {area}


def test_main_app_area_cannot_be_deleted_even_by_a_superuser(
    db: None, request_factory: RequestFactory
) -> None:
    """
    Deleting the main app area would break area scoping for everybody who
    relies on it, so it is protected even from a superuser (#1016).
    """
    area_admin = AreaAdmin(Area, admin.site)
    main_app_area = Area.objects.get(is_main_app=True)
    superuser_request = _get_request(request_factory, _user("root", is_superuser=True))

    assert area_admin.has_delete_permission(superuser_request, main_app_area) is False


def test_a_regular_area_can_still_be_deleted_by_a_superuser(
    area: Area, request_factory: RequestFactory
) -> None:
    """The delete protection is specific to the main app area."""
    area_admin = AreaAdmin(Area, admin.site)
    superuser_request = _get_request(request_factory, _user("root", is_superuser=True))

    assert area_admin.has_delete_permission(superuser_request, area) is True


def test_main_app_area_cannot_be_given_a_code(db: None) -> None:
    """The main app is free to use without a code, so it must not get one."""
    inline = AreaCodeInline(Area, admin.site)
    main_app_area = Area.objects.get(is_main_app=True)
    regular_area = Area.objects.create(name="Kolping")

    assert inline.has_add_permission(HttpRequest(), main_app_area) is False
    assert inline.has_add_permission(HttpRequest(), regular_area) is True
    assert inline.has_add_permission(HttpRequest(), None) is True


def test_main_app_area_has_no_welcome_texts(
    db: None, request_factory: RequestFactory
) -> None:
    """The app never shows welcome texts of the main app, so they are not offered."""
    area_admin = AreaAdmin(Area, admin.site)
    superuser_request = _get_request(request_factory, _user("root", is_superuser=True))
    main_app_area = Area.objects.get(is_main_app=True)
    regular_area = Area.objects.create(name="Kolping")

    main_app_fields = area_admin.get_fields(superuser_request, main_app_area)
    regular_fields = area_admin.get_fields(superuser_request, regular_area)
    add_fields = area_admin.get_fields(superuser_request)

    assert "welcome_title" not in main_app_fields
    assert "welcome_subtitle" not in main_app_fields
    assert {"welcome_title", "welcome_subtitle"} <= set(regular_fields)
    assert {"welcome_title", "welcome_subtitle"} <= set(add_fields)


def test_the_job_count_of_the_main_app_area_counts_its_jobs(
    db: None, request_factory: RequestFactory
) -> None:
    """
    The main app area owns its jobs by foreign key like any other area, so
    its job count comes from the same ``job_count`` annotation the other
    rows use (#1016).
    """
    main_app_area = Area.objects.get(is_main_app=True)
    Job.objects.create(name="Main job", area=main_app_area)
    area_admin = AreaAdmin(Area, admin.site)
    superuser_request = _get_request(request_factory, _user("root", is_superuser=True))
    main_app_area = area_admin.get_queryset(superuser_request).get(is_main_app=True)

    assert area_admin.number_jobs(main_app_area) == 1


def test_additional_information_url_field_is_full_width(
    db: None, request_factory: RequestFactory
) -> None:
    """The link is long, so its field must not shrink to the default size."""
    area_admin = AreaAdmin(Area, admin.site)
    superuser_request = _get_request(request_factory, _user("root", is_superuser=True))

    form_class = area_admin.get_form(superuser_request)

    widget = form_class.base_fields["additional_information_url"].widget
    assert "width: 100%" in widget.attrs.get("style", "")


def _rendered_codes(response: Any) -> list[str]:
    """The codes the rendered code inline of the given response shows."""
    return re.findall(
        r'name="codes-\d+-code"[^>]*value="([^"]*)"', response.content.decode()
    )


def test_the_code_of_a_saved_area_stays_the_same_on_every_visit(
    area: Area, client: Client
) -> None:
    """
    The code inline of an existing area shows the stored codes and nothing
    else, so a reload never looks as if a code had changed.
    """
    superuser = get_user_model().objects.create_superuser(
        username="root-stable", email="root@example.com", password="secret"
    )
    client.force_login(superuser)
    AreaCode.objects.create(area=area, code="KOLPING1")
    url = f"/en/admin/cmsv2/area/{area.pk}/change/"

    assert _rendered_codes(client.get(url)) == ["KOLPING1"]
    assert _rendered_codes(client.get(url)) == ["KOLPING1"]


@pytest.mark.django_db
def test_a_new_area_is_saved_with_the_typed_code(client: Client) -> None:
    """
    The add page of an area suggests no code, and the code that is typed into
    the empty row is the one that is stored.
    """
    superuser = get_user_model().objects.create_superuser(
        username="root-typed", email="root@example.com", password="secret"
    )
    client.force_login(superuser)

    assert _rendered_codes(client.get("/en/admin/cmsv2/area/add/")) == []

    response = client.post(
        "/en/admin/cmsv2/area/add/",
        {
            "name": "Typed",
            "admins": [],
            "codes-TOTAL_FORMS": "1",
            "codes-INITIAL_FORMS": "0",
            "codes-MIN_NUM_FORMS": "0",
            "codes-MAX_NUM_FORMS": "1000",
            "codes-0-id": "",
            "codes-0-code": "TESTKURS2026",
        },
    )

    assert response.status_code == 302
    saved_area = Area.objects.get(name="Typed")
    assert list(saved_area.codes.values_list("code", flat=True)) == ["TESTKURS2026"]


def test_the_code_count_of_the_area_list_counts_the_stored_codes(
    area: Area, client: Client
) -> None:
    """The codes column of the area list shows how many codes are stored."""
    superuser = get_user_model().objects.create_superuser(
        username="root-count", email="root@example.com", password="secret"
    )
    client.force_login(superuser)
    AreaCode.objects.create(area=area, code="KOLPING1")
    AreaCode.objects.create(area=area, code="KOLPING2")

    response = client.get("/en/admin/cmsv2/area/")

    assert b'<td class="field-number_codes">2</td>' in response.content


def _unit_inline_formset(word: Word, units: list[Unit]) -> BaseInlineFormSet:
    """Build the same inline formset class the word admin page uses (#1007)."""
    formset_class = inlineformset_factory(
        Word, UnitWordRelation, formset=UnitInlineFormSet, fields=["unit"], extra=0
    )
    data = {
        "unit_word_relations-TOTAL_FORMS": str(len(units)),
        "unit_word_relations-INITIAL_FORMS": "0",
        "unit_word_relations-MIN_NUM_FORMS": "0",
        "unit_word_relations-MAX_NUM_FORMS": "1000",
    }
    for index, unit in enumerate(units):
        data[f"unit_word_relations-{index}-id"] = ""
        data[f"unit_word_relations-{index}-word"] = str(word.pk) if word.pk else ""
        data[f"unit_word_relations-{index}-unit"] = str(unit.pk)
    return formset_class(data=data, instance=word, prefix="unit_word_relations")


def test_unit_inline_formset_rejects_a_unit_of_another_area_while_adding_a_word(
    area: Area,
) -> None:
    """
    While a word is being added, its rows have no word yet, so the formset
    checks every unit against the area of the new word and attaches the error
    to the row of the conflicting unit.
    """
    other_area = Area.objects.create(name="Other area")
    area_unit = Unit.objects.create(title="Area unit", area=area)
    other_area_unit = Unit.objects.create(title="Other area unit", area=other_area)
    word = Word(word="Newword", singular_article=1, area=area)

    formset = _unit_inline_formset(word, [area_unit, other_area_unit])

    assert not formset.is_valid()
    assert not formset.non_form_errors()
    assert formset.errors == [
        {},
        {
            "unit": [
                f'The word "{word}" already belongs to area "{area}" and cannot '
                f'also be used in area "{other_area}".'
            ]
        },
    ]


def test_unit_inline_formset_accepts_units_of_the_same_area(area: Area) -> None:
    """Adding two units of the area of a new word in a single save works."""
    unit_one = Unit.objects.create(title="Unit one", area=area)
    unit_two = Unit.objects.create(title="Unit two", area=area)
    word = Word(word="Sameareaword", singular_article=1, area=area)

    formset = _unit_inline_formset(word, [unit_one, unit_two])

    assert formset.is_valid(), formset.errors + [formset.non_form_errors()]


def test_unit_inline_formset_flags_only_the_new_row_of_a_saved_word(
    area: Area,
) -> None:
    """
    Adding one new conflicting unit to a word that already has saved units
    must raise a single error, attached to the new row, not one per
    already-saved row (#1007).
    """
    other_area = Area.objects.create(name="Other area")
    saved_unit_one = Unit.objects.create(title="Saved unit one", area=area)
    saved_unit_two = Unit.objects.create(title="Saved unit two", area=area)
    new_unit = Unit.objects.create(title="New unit", area=other_area)
    word = Word.objects.create(word="Establishedword", singular_article=1, area=area)
    UnitWordRelation.objects.create(unit=saved_unit_one, word=word)
    UnitWordRelation.objects.create(unit=saved_unit_two, word=word)

    formset_class = inlineformset_factory(
        Word, UnitWordRelation, formset=UnitInlineFormSet, fields=["unit"], extra=0
    )
    data = {
        "unit_word_relations-TOTAL_FORMS": "3",
        "unit_word_relations-INITIAL_FORMS": "2",
        "unit_word_relations-MIN_NUM_FORMS": "0",
        "unit_word_relations-MAX_NUM_FORMS": "1000",
        "unit_word_relations-0-id": str(
            word.unit_word_relations.get(unit=saved_unit_one).pk
        ),
        "unit_word_relations-0-word": str(word.pk),
        "unit_word_relations-0-unit": str(saved_unit_one.pk),
        "unit_word_relations-1-id": str(
            word.unit_word_relations.get(unit=saved_unit_two).pk
        ),
        "unit_word_relations-1-word": str(word.pk),
        "unit_word_relations-1-unit": str(saved_unit_two.pk),
        "unit_word_relations-2-id": "",
        "unit_word_relations-2-word": str(word.pk),
        "unit_word_relations-2-unit": str(new_unit.pk),
    }
    formset = formset_class(data=data, instance=word, prefix="unit_word_relations")

    assert not formset.is_valid()
    assert not formset.non_form_errors()
    assert formset.errors == [
        {},
        {},
        {
            "__all__": [
                f'The word "{word}" already belongs to area "{area}" and cannot '
                f'also be used in area "{other_area}".'
            ]
        },
    ]
