from io import BytesIO

from django.http import HttpResponse
from django.utils import timezone
from django.utils.http import content_disposition_header
from django_filters import rest_framework as filters
from drf_spectacular.utils import OpenApiTypes, extend_schema
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from rest_framework import decorators, serializers, viewsets
from rest_framework.filters import SearchFilter

from apps.cuentas.permissions import SoloPanoleroODirector

from .exportacion_oficial import XLSX_CONTENT_TYPE
from .models import MovimientoStock


class MovimientoStockFilter(filters.FilterSet):
    tipo = filters.MultipleChoiceFilter(
        choices=MovimientoStock.Tipo.choices, distinct=False
    )
    desde = filters.IsoDateTimeFilter(field_name="fecha", lookup_expr="gte")
    hasta = filters.IsoDateTimeFilter(field_name="fecha", lookup_expr="lte")

    class Meta:
        model = MovimientoStock
        fields = [
            "tipo_equipo",
            "unidad",
            "tipo",
            "prestamo",
            "orden_compra",
            "usuario",
        ]


class MovimientoStockSerializer(serializers.ModelSerializer):
    tipo_display = serializers.CharField(source="get_tipo_display", read_only=True)
    tipo_equipo_nombre = serializers.CharField(
        source="tipo_equipo.nombre", read_only=True
    )
    unidad_codigo = serializers.CharField(
        source="unidad.codigo_activo", read_only=True, allow_null=True
    )
    usuario_nombre = serializers.SerializerMethodField()
    prestamo_numero = serializers.SerializerMethodField()
    orden_compra_numero = serializers.CharField(
        source="orden_compra.numero", read_only=True, allow_null=True
    )

    class Meta:
        model = MovimientoStock
        fields = [
            "id",
            "fecha",
            "tipo",
            "tipo_display",
            "tipo_equipo",
            "tipo_equipo_nombre",
            "unidad",
            "unidad_codigo",
            "cantidad",
            "variacion",
            "saldo_disponible",
            "saldo_total",
            "usuario",
            "usuario_nombre",
            "prestamo",
            "prestamo_numero",
            "orden_compra",
            "orden_compra_numero",
            "registro_mantencion",
            "observacion",
        ]

    def get_usuario_nombre(self, obj) -> str | None:
        if obj.usuario is None:
            return None
        return obj.usuario.get_full_name() or obj.usuario.username

    def get_prestamo_numero(self, obj) -> str | None:
        return f"{obj.prestamo_id:06d}" if obj.prestamo_id is not None else None


class MovimientoStockViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = MovimientoStock.objects.select_related(
        "tipo_equipo",
        "unidad",
        "usuario",
        "prestamo",
        "orden_compra",
        "registro_mantencion",
    )
    serializer_class = MovimientoStockSerializer
    permission_classes = [SoloPanoleroODirector]
    filter_backends = [filters.DjangoFilterBackend, SearchFilter]
    filterset_class = MovimientoStockFilter
    search_fields = ["tipo_equipo__nombre", "unidad__codigo_activo", "observacion"]

    @extend_schema(responses={(200, XLSX_CONTENT_TYPE): OpenApiTypes.BINARY})
    @decorators.action(detail=False, methods=["get"], pagination_class=None)
    def exportar(self, request):
        movimientos = self.filter_queryset(self.get_queryset())
        contenido = _exportar_movimientos(movimientos)
        descarga = HttpResponse(contenido, content_type=XLSX_CONTENT_TYPE)
        descarga["Content-Disposition"] = content_disposition_header(
            True, "Movimientos_Stock.xlsx"
        )
        return descarga


def _exportar_movimientos(movimientos):
    encabezados = [
        "Fecha",
        "Tipo de equipo",
        "Unidad",
        "Movimiento",
        "Cantidad",
        "Variación",
        "Saldo disponible",
        "Saldo total",
        "Usuario",
        "Referencia",
        "Observación",
    ]
    libro = Workbook()
    try:
        hoja = libro.active
        hoja.title = "Movimientos de stock"
        hoja.append(encabezados)
        anchos = [len(texto) for texto in encabezados]
        for celda in hoja[1]:
            celda.font = Font(bold=True)
        serializer = MovimientoStockSerializer()
        for numero, movimiento in enumerate(movimientos.iterator(chunk_size=1000), 2):
            datos = serializer.to_representation(movimiento)
            referencia = (
                f"Préstamo {datos['prestamo_numero']}"
                if movimiento.prestamo_id
                else datos["orden_compra_numero"]
                if movimiento.orden_compra_id
                else f"Mantención {movimiento.registro_mantencion_id}"
                if movimiento.registro_mantencion_id
                else ""
            )
            hoja.append(
                [
                    timezone.localtime(movimiento.fecha).replace(tzinfo=None),
                    datos["tipo_equipo_nombre"],
                    datos["unidad_codigo"],
                    datos["tipo_display"],
                    movimiento.cantidad,
                    movimiento.variacion,
                    movimiento.saldo_disponible,
                    movimiento.saldo_total,
                    datos["usuario_nombre"],
                    referencia,
                    movimiento.observacion,
                ]
            )
            fila = next(hoja.iter_rows(numero, numero, 1, len(encabezados)))
            fila[0].number_format = "dd/mm/yyyy hh:mm:ss"
            for indice, celda in enumerate(fila):
                if isinstance(celda.value, str):
                    celda.data_type = "s"
                anchos[indice] = max(anchos[indice], len(str(celda.value or "")))
        hoja.auto_filter.ref = hoja.dimensions
        for indice, ancho in enumerate(anchos, start=1):
            hoja.column_dimensions[get_column_letter(indice)].width = min(60, ancho + 2)
        with BytesIO() as salida:
            libro.save(salida)
            return salida.getvalue()
    finally:
        libro.close()
