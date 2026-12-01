from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django_filters import rest_framework as filters
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from rest_framework import decorators, response, serializers, status, viewsets
from rest_framework.filters import OrderingFilter, SearchFilter

from apps.cuentas.models import Usuario
from apps.cuentas.permissions import PrestamoPermiso
from apps.documentos.pdf import PdfNoDisponible, convertir_a_pdf

from .filters import PrestamoFilter
from .models import Prestamo
from .serializers import (
    PrestamoSerializer,
    RegistrarDevolucionSerializer,
    ResumenAtrasosSerializer,
)
from .services import (
    aprobar_prestamo,
    cancelar_prestamo,
    cerrar_prestamo,
    entregar_prestamo,
    iniciar_devolucion,
    preparar_prestamo,
    rechazar_prestamo,
)
from .services import (
    registrar_devolucion as registrar_devolucion_prestamo,
)
from .solicitud_docx import generar_solicitud_docx

DOCX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


class PrestamoViewSet(viewsets.ModelViewSet):
    queryset = Prestamo.objects.select_related(
        "solicitante",
        "docente_responsable",
        "asignatura",
        "aprobado_por",
        "preparado_por",
        "entregado_por",
        "cerrado_por",
    ).prefetch_related("detalles", "detalles__tipo_equipo", "detalles__unidad")
    serializer_class = PrestamoSerializer
    permission_classes = [PrestamoPermiso]
    filter_backends = [filters.DjangoFilterBackend, SearchFilter, OrderingFilter]
    filterset_class = PrestamoFilter
    ordering_fields = ["fecha_solicitud", "fecha_devolucion_comprometida"]
    search_fields = ["solicitante__username", "observaciones"]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.request.user.rol in {Usuario.Rol.PANOLERO, Usuario.Rol.DIRECTOR}:
            return queryset
        propios = Q(solicitante=self.request.user)
        if self.action == "solicitud" and self.request.user.rol == Usuario.Rol.DOCENTE:
            propios |= Q(docente_responsable=self.request.user)
        return queryset.filter(propios)

    @extend_schema(
        parameters=[OpenApiParameter("formato", type=str, enum=["docx", "pdf"])],
        responses={
            (200, DOCX_CONTENT_TYPE): OpenApiTypes.BINARY,
            (200, "application/pdf"): OpenApiTypes.BINARY,
        },
        filters=False,
    )
    @decorators.action(detail=True, methods=["get"])
    def solicitud(self, request, pk=None):
        prestamo = self.get_object()
        formato = request.query_params.get("formato", "docx")
        if formato not in {"docx", "pdf"}:
            return response.Response(
                {"detail": "Formato inválido. Usa docx o pdf."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        contenido = generar_solicitud_docx(prestamo)
        tipo_contenido = DOCX_CONTENT_TYPE
        if formato == "pdf":
            try:
                contenido = convertir_a_pdf(contenido)
            except PdfNoDisponible:
                return response.Response(
                    {
                        "detail": (
                            "La conversión a PDF no está disponible en este servidor. "
                            "Descarga la solicitud en Word."
                        ),
                        "code": "pdf_no_disponible",
                    },
                    status=status.HTTP_503_SERVICE_UNAVAILABLE,
                )
            tipo_contenido = "application/pdf"

        archivo = f"Solicitud_EFC_{prestamo.pk:06d}.{formato}"
        descarga = HttpResponse(contenido, content_type=tipo_contenido)
        descarga["Content-Disposition"] = content_disposition_header(True, archivo)
        return descarga

    @extend_schema(responses=ResumenAtrasosSerializer, filters=False)
    @decorators.action(detail=False, methods=["get"], url_path="resumen-atrasos")
    def resumen_atrasos(self, request):
        ahora = timezone.now()
        queryset = self.get_queryset()
        atrasados = queryset.atrasados(ahora)
        primero = atrasados.order_by("fecha_devolucion_comprometida", "pk").first()
        mas_antiguo = None
        if primero is not None:
            mas_antiguo = {
                "id": primero.pk,
                "fecha_devolucion_comprometida": primero.fecha_devolucion_comprometida,
                "dias_atraso": primero.dias_atraso(ahora),
            }
        serializer = ResumenAtrasosSerializer(
            {
                "atrasados": atrasados.count(),
                "vencen_hoy": queryset.vencen_hoy(ahora).count(),
                "mas_antiguo": mas_antiguo,
            }
        )
        return response.Response(serializer.data)

    @decorators.action(detail=True, methods=["post"])
    def aprobar(self, request, pk=None):
        prestamo = _ejecutar_transicion(
            aprobar_prestamo, self.get_object(), request.user
        )
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )

    @decorators.action(detail=True, methods=["post"])
    def rechazar(self, request, pk=None):
        prestamo = _ejecutar_transicion(
            rechazar_prestamo,
            self.get_object(),
            request.user,
            request.data.get("motivo", request.data.get("motivo_rechazo", "")),
        )
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )

    @decorators.action(detail=True, methods=["post"])
    def cancelar(self, request, pk=None):
        prestamo = _ejecutar_transicion(
            cancelar_prestamo,
            self.get_object(),
            request.user,
            request.data.get("motivo", request.data.get("motivo_rechazo", "")),
        )
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )

    @decorators.action(detail=True, methods=["post"])
    def preparar(self, request, pk=None):
        prestamo = _ejecutar_transicion(
            preparar_prestamo, self.get_object(), request.user
        )
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )

    @decorators.action(detail=True, methods=["post"])
    def entregar(self, request, pk=None):
        prestamo = _ejecutar_transicion(
            entregar_prestamo, self.get_object(), request.user
        )
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )

    @decorators.action(detail=True, methods=["post"], url_path="iniciar-devolucion")
    def iniciar_devolucion(self, request, pk=None):
        prestamo = _ejecutar_transicion(iniciar_devolucion, self.get_object())
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )

    @decorators.action(detail=True, methods=["post"], url_path="registrar-devolucion")
    def registrar_devolucion(self, request, pk=None):
        serializer = RegistrarDevolucionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        prestamo = _ejecutar_transicion(
            registrar_devolucion_prestamo,
            self.get_object(),
            serializer.validated_data["detalles"],
        )
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )

    @decorators.action(detail=True, methods=["post"])
    def cerrar(self, request, pk=None):
        prestamo = _ejecutar_transicion(
            cerrar_prestamo, self.get_object(), request.user
        )
        return response.Response(
            self.get_serializer(prestamo).data, status=status.HTTP_200_OK
        )


def _ejecutar_transicion(funcion, *args, **kwargs):
    try:
        return funcion(*args, **kwargs)
    except DjangoValidationError as exc:
        if hasattr(exc, "message_dict"):
            raise serializers.ValidationError(exc.message_dict) from exc
        raise serializers.ValidationError(exc.messages) from exc
