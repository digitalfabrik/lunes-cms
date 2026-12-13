"""
Tests that experts can only decide and reorder their own pending reviews
in the expert review view.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.test import Client
from django.urls import reverse

from lunes_cms.cmsv2.models import Review, Unit, UnitWordRelation, Word
from lunes_cms.cmsv2.models.static import ReviewStatus

pytestmark = pytest.mark.django_db

REVIEW_URL = reverse("expert_access:review")


def create_expert(username: str) -> User:
    expert = User.objects.create_user(username=username)
    expert.user_permissions.add(Permission.objects.get(codename="can_review"))
    return expert


@pytest.fixture
def expert() -> User:
    return create_expert("expert")


@pytest.fixture
def other_expert() -> User:
    return create_expert("other_expert")


@pytest.fixture
def client(expert: User) -> Client:
    client = Client()
    client.force_login(expert)
    return client


def create_review(reviewer: User) -> Review:
    unit = Unit.objects.create(title="Werkzeug")
    word = Word.objects.create(word=f"Wort {reviewer.username}", singular_article=1)
    unit_word = UnitWordRelation.objects.create(unit=unit, word=word)
    return Review.objects.create(unit_word=unit_word, reviewer=reviewer)


def test_own_pending_review_can_be_decided(client: Client, expert: User) -> None:
    review = create_review(expert)

    response = client.post(
        REVIEW_URL, {"review_id": review.pk, "review_status": ReviewStatus.APPROVED}
    )

    assert response.status_code == 302
    review.refresh_from_db()
    assert review.review_status == ReviewStatus.APPROVED


def test_review_of_other_expert_cannot_be_decided(
    client: Client, other_expert: User
) -> None:
    review = create_review(other_expert)

    response = client.post(
        REVIEW_URL, {"review_id": review.pk, "review_status": ReviewStatus.APPROVED}
    )

    assert response.status_code == 302
    assert response["Location"] == REVIEW_URL
    review.refresh_from_db()
    assert review.review_status == ReviewStatus.PENDING


def test_decided_review_cannot_be_changed(client: Client, expert: User) -> None:
    review = create_review(expert)
    review.review_status = ReviewStatus.APPROVED
    review.save()

    response = client.post(
        REVIEW_URL,
        {
            "review_id": review.pk,
            "review_status": ReviewStatus.REJECTED,
            "reason": "",
            "comment": "",
        },
    )

    assert response.status_code == 302
    assert response["Location"] == REVIEW_URL
    review.refresh_from_db()
    assert review.review_status == ReviewStatus.APPROVED


def test_review_of_other_expert_cannot_be_skipped(
    client: Client, other_expert: User
) -> None:
    review = create_review(other_expert)
    priority = review.review_priority

    response = client.post(REVIEW_URL, {"review_id": review.pk, "skip": "skip"})

    assert response.status_code == 302
    assert response["Location"] == REVIEW_URL
    review.refresh_from_db()
    assert review.review_priority == priority


@pytest.mark.parametrize("review_id", ["abc", ""])
def test_invalid_review_id_returns_not_found(client: Client, review_id: str) -> None:
    response = client.post(
        REVIEW_URL, {"review_id": review_id, "review_status": ReviewStatus.APPROVED}
    )

    assert response.status_code == 404


def test_double_submission_redirects_back_to_queue(
    client: Client, expert: User
) -> None:
    review = create_review(expert)
    data = {"review_id": review.pk, "review_status": ReviewStatus.APPROVED}

    client.post(REVIEW_URL, data)
    response = client.post(REVIEW_URL, data, follow=True)

    assert response.redirect_chain == [(REVIEW_URL, 302)]
    assert "This review is no longer in your queue" in response.content.decode()
    review.refresh_from_db()
    assert review.review_status == ReviewStatus.APPROVED
