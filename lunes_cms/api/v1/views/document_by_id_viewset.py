from __future__ import annotations

from django.db.models import Q, QuerySet
from rest_framework import viewsets
from rest_framework.authentication import BasicAuthentication, SessionAuthentication
from rest_framework.permissions import IsAuthenticated

from ....cms.models import Document
from ..serializers import DocumentSerializer


class DocumentByIdViewSet(viewsets.ModelViewSet):
    """
    Defines a view set for the Document module of a given id.
    Inherits from `viewsets.ModelViewSet` and defines queryset
    and serializers.

    Superusers can retrieve every document. All other users only get the
    documents created by admins and the ones created by their own groups.
    """

    serializer_class = DocumentSerializer
    http_method_names = ["get"]
    authentication_classes = [SessionAuthentication, BasicAuthentication]
    permission_classes = [IsAuthenticated]

    def get_queryset(self) -> QuerySet[Document]:
        """
        Defining custom queryset

        :param self: A handle to the :class:`DocumentViewSet`
        :type self: class

        :return: (filtered) queryset
        :rtype: QuerySet
        """
        if getattr(self, "swagger_fake_view", False):
            return Document.objects.none()
        queryset = Document.objects.filter(id=self.kwargs["document_id"])
        user = self.request.user
        if user.is_superuser:
            return queryset
        # Documents of other groups must not be exposed, see DocumentAdmin
        return queryset.filter(
            Q(creator_is_admin=True) | Q(created_by__in=user.groups.all())
        )
