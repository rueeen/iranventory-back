from zipfile import BadZipFile

from django.db.models import Count, F, Q
from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django.utils.text import get_valid_filename
from django_filters import rest_framework as filters
from drf_spectacular.utils import OpenApiParameter, OpenApiTypes, extend_schema
from openpyxl.utils.exceptions import InvalidFileException
from rest_framework import (
    decorators,
    parsers,
    response,
    serializers,
    status,
    views,
    viewsets,
)
from rest_framework.filters import SearchFilter

from apps.cuentas.permissions import SoloLecturaOPanolero, SoloPanoleroODirector
from apps.inventario.exportacion_oficial import (
    XLSX_CONTENT_TYPE,
    exportar_inventario_oficial,
)

from .importacion_estandar import importar_estandar
from .models import Asignatura, Carrera, Categoria, TipoEquipo, Ubicacion
from .serializers import (
    AsignaturaSerializer,
    CarreraSerializer,
    CategoriaSerializer,
    TipoEquipoSerializer,
    UbicacionSerializer,
)


class TipoEquipoFilter(filters.FilterSet):
    carrera = filters.ModelChoiceFilter(
        field_name="carreras",
        queryset=Carrera.objects.all(),
    )
    asignatura = filters.ModelChoiceFilter(
        field_name="asignaturas",
        queryset=Asignatura.objects.all(),
    )
    con_brecha = filters.BooleanFilter(method="filter_con_brecha")

    class Meta:
        model = TipoEquipo
        fields = ["categoria", "tipo_seguimiento", "carrera", "asignatura"]

    def filter_con_brecha(self, queryset, name, value):
        queryset = queryset.annotate(
            unidades_activas=Count(
                "unidades",
                filter=~Q(unidades__situacion="BAJA"),
                distinct=True,
            ),
        )
        granel = Q(tipo_seguimiento=TipoEquipo.TipoSeguimiento.GRANEL)
        con_brecha = (granel & Q(cantidad_necesaria__gt=F("stock_granel"))) | (
            ~granel & Q(cantidad_necesaria__gt=F("unidades_activas"))
        )

        if value:
            return queryset.filter(con_brecha).distinct()
        return queryset.exclude(con_brecha).distinct()


class CategoriaViewSet(viewsets.ModelViewSet):
    queryset = Categoria.objects.all()
    serializer_class = CategoriaSerializer
    permission_classes = [SoloLecturaOPanolero]
    search_fields = ["nombre"]
    filter_backends = [filters.DjangoFilterBackend, SearchFilter]


class CarreraViewSet(viewsets.ModelViewSet):
    queryset = Carrera.objects.all()
    serializer_class = CarreraSerializer
    permission_classes = [SoloLecturaOPanolero]
    search_fields = ["nombre"]
    filter_backends = [filters.DjangoFilterBackend, SearchFilter]


class AsignaturaViewSet(viewsets.ModelViewSet):
    queryset = Asignatura.objects.all()
    serializer_class = AsignaturaSerializer
    permission_classes = [SoloLecturaOPanolero]
    search_fields = ["codigo", "nombre"]
    filter_backends = [filters.DjangoFilterBackend, SearchFilter]


class UbicacionViewSet(viewsets.ModelViewSet):
    queryset = Ubicacion.objects.all()
    serializer_class = UbicacionSerializer
    permission_classes = [SoloLecturaOPanolero]
    search_fields = ["nombre", "sede"]
    filter_backends = [filters.DjangoFilterBackend, SearchFilter]


class TipoEquipoViewSet(viewsets.ModelViewSet):
    queryset = TipoEquipo.objects.prefetch_related(
        "carreras",
        "asignaturas",
    ).select_related("categoria", "ubicacion_default")
    serializer_class = TipoEquipoSerializer
    permission_classes = [SoloLecturaOPanolero]
    filterset_class = TipoEquipoFilter
    filter_backends = [filters.DjangoFilterBackend, SearchFilter]
    search_fields = ["nombre"]

    @extend_schema(
        parameters=[
            OpenApiParameter("ubicacion", type=int, description="ID de la ubicación."),
            OpenApiParameter("categoria", type=int, description="ID de la categoría."),
        ],
        responses={(200, XLSX_CONTENT_TYPE): OpenApiTypes.BINARY},
    )
    @decorators.action(
        detail=False,
        methods=["get"],
        url_path="exportar-inventario",
        pagination_class=None,
        permission_classes=[SoloPanoleroODirector],
    )
    def exportar_inventario(self, request):
        ubicacion = None
        ubicacion_id = request.query_params.get("ubicacion")
        if ubicacion_id is not None:
            try:
                ubicacion_id = serializers.IntegerField(min_value=1).run_validation(
                    ubicacion_id
                )
                ubicacion = Ubicacion.objects.filter(pk=ubicacion_id).first()
            except serializers.ValidationError:
                pass
            if ubicacion is None:
                return response.Response(
                    {"detail": "Ubicación no encontrada."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        categoria = request.query_params.get("categoria")
        if categoria is not None:
            categoria = serializers.IntegerField(min_value=1).run_validation(categoria)

        contenido = exportar_inventario_oficial(
            ubicacion=ubicacion, categoria=categoria
        )
        nombre = ubicacion.nombre if ubicacion else "General"
        fecha = timezone.localdate().isoformat()
        archivo = get_valid_filename(f"Inventario_Laboratorio_{nombre}_{fecha}.xlsx")
        descarga = HttpResponse(contenido, content_type=XLSX_CONTENT_TYPE)
        descarga["Content-Disposition"] = content_disposition_header(True, archivo)
        return descarga


class ImportarEstandarCatalogoView(views.APIView):
    """Carga en memoria una planilla .xlsx del estándar de equipamiento."""

    permission_classes = [SoloLecturaOPanolero]
    parser_classes = [parsers.MultiPartParser, parsers.FormParser]
    max_upload_size = 10 * 1024 * 1024

    def post(self, request):
        archivo = request.FILES.get("archivo")
        if archivo is None:
            raise serializers.ValidationError(
                {"archivo": "Debe enviar un archivo .xlsx en el campo 'archivo'."}
            )

        nombre = archivo.name or ""
        if not nombre.lower().endswith(".xlsx"):
            raise serializers.ValidationError(
                {"archivo": "El archivo debe tener extensión .xlsx."}
            )
        if archivo.size > self.max_upload_size:
            raise serializers.ValidationError(
                {"archivo": "El archivo no puede superar 10 MB."}
            )

        try:
            resumen = importar_estandar(archivo)
        except (BadZipFile, InvalidFileException, OSError, ValueError) as exc:
            raise serializers.ValidationError(
                {
                    "archivo": "No se pudo leer el archivo .xlsx. "
                    "Verifique que no esté corrupto."
                }
            ) from exc

        return response.Response(resumen.to_dict(), status=status.HTTP_200_OK)
