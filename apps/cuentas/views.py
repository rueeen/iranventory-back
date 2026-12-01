from django_filters import rest_framework as filters
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import mixins, viewsets
from rest_framework.filters import SearchFilter
from rest_framework.generics import CreateAPIView, ListAPIView, RetrieveUpdateAPIView
from rest_framework.permissions import (
    SAFE_METHODS,
    AllowAny,
    BasePermission,
    IsAuthenticated,
)
from rest_framework.response import Response

from .models import Usuario
from .serializers import (
    DocenteOpcionSerializer,
    RegistroSerializer,
    UsuarioAdminSerializer,
    UsuarioSerializer,
)


class MeView(RetrieveUpdateAPIView):
    serializer_class = UsuarioSerializer
    permission_classes = [IsAuthenticated]
    http_method_names = ["get", "patch", "head", "options"]

    def get_object(self):
        return self.request.user


class RegistroView(CreateAPIView):
    serializer_class = RegistroSerializer
    permission_classes = [AllowAny]


@extend_schema(summary="Buscar docentes", parameters=[OpenApiParameter("search", str)])
class DocenteListView(ListAPIView):
    serializer_class = DocenteOpcionSerializer
    permission_classes = [IsAuthenticated]
    queryset = Usuario.objects.filter(rol=Usuario.Rol.DOCENTE, is_active=True).order_by(
        "first_name", "last_name", "username"
    )
    filter_backends = [SearchFilter]
    search_fields = ["first_name", "last_name", "username"]


class UsuarioPermiso(BasePermission):
    """Lectura para PANOLERO o DIRECTOR; escritura solo para DIRECTOR."""

    def has_permission(self, request, view):
        if not (request.user and request.user.is_authenticated):
            return False

        if request.method in SAFE_METHODS:
            return request.user.rol in {Usuario.Rol.PANOLERO, Usuario.Rol.DIRECTOR}

        return request.user.rol == Usuario.Rol.DIRECTOR


class UsuarioViewSet(mixins.UpdateModelMixin, viewsets.ReadOnlyModelViewSet):
    queryset = Usuario.objects.all().order_by("username")
    permission_classes = [UsuarioPermiso]
    filter_backends = [filters.DjangoFilterBackend, SearchFilter]
    filterset_fields = ["rol"]
    search_fields = ["username", "email", "first_name", "last_name", "rut"]
    http_method_names = ["get", "patch", "head", "options"]

    def get_serializer_class(self):
        if self.action == "partial_update":
            return UsuarioAdminSerializer
        return UsuarioSerializer

    def partial_update(self, request, *args, **kwargs):
        usuario = self.get_object()
        serializer = self.get_serializer(usuario, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)
