"""
Tests for the group scoping of the ``document_by_id`` endpoint
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import Client

from lunes_cms.cms.models import Document


# pylint: disable=unused-argument
@pytest.fixture(name="group_documents")
def fixture_group_documents(db: None) -> dict[str, Document]:
    """
    Create one document of the admins and one for each of two groups

    :param db: The fixture providing database access
    :type db: :fixture:`db`

    :return: The documents by the name of their owner
    :rtype: dict
    """
    own_group = Group.objects.create(name="own-group")
    foreign_group = Group.objects.create(name="foreign-group")
    return {
        "admin": Document.objects.create(
            word="Hammer", singular_article=1, creator_is_admin=True
        ),
        "own": Document.objects.create(
            word="Zange",
            singular_article=2,
            creator_is_admin=False,
            created_by=own_group,
        ),
        "foreign": Document.objects.create(
            word="Säge",
            singular_article=2,
            creator_is_admin=False,
            created_by=foreign_group,
        ),
    }


def get_client(*, is_superuser: bool = False) -> Client:
    """
    Get a client that is logged in as a member of the group ``own-group``

    :param is_superuser: Whether the user should be a superuser
    :type is_superuser: bool

    :return: The logged in client
    :rtype: ~django.test.Client
    """
    user = get_user_model().objects.create_user(
        username="document-tester", password="secret", is_superuser=is_superuser
    )
    user.groups.add(Group.objects.get(name="own-group"))
    client = Client()
    client.force_login(user)
    return client


@pytest.mark.parametrize(
    "owner,expected_count", [("admin", 1), ("own", 1), ("foreign", 0)]
)
def test_document_by_id_group_scoping(
    group_documents: dict[str, Document], owner: str, expected_count: int
) -> None:
    """
    Check that group members only get admin documents and those of their group

    :param group_documents: The documents by the name of their owner
    :type group_documents: dict

    :param owner: The owner of the requested document
    :type owner: str

    :param expected_count: The number of documents the list should contain
    :type expected_count: int
    """
    document = group_documents[owner]
    client = get_client()

    response = client.get(f"/api/document_by_id/{document.id}/")
    assert response.status_code == 200
    assert [entry["id"] for entry in response.json()] == [document.id][:expected_count]

    response = client.get(f"/api/document_by_id/{document.id}/{document.id}/")
    assert response.status_code == (200 if expected_count else 404)


def test_document_by_id_superuser(group_documents: dict[str, Document]) -> None:
    """
    Check that superusers get the documents of every group

    :param group_documents: The documents by the name of their owner
    :type group_documents: dict
    """
    client = get_client(is_superuser=True)
    for document in group_documents.values():
        response = client.get(f"/api/document_by_id/{document.id}/{document.id}/")
        assert response.status_code == 200
        assert response.json()["id"] == document.id
