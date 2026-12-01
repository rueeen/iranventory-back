from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from apps.catalogo.models import TipoEquipo, Ubicacion
from apps.catalogo.serializers import TipoEquipoSerializer, UbicacionSerializer
from apps.mantencion.ficha import campos_ficha_faltantes

from .models import Unidad


class UnidadSerializer(serializers.ModelSerializer):
    tipo_equipo = TipoEquipoSerializer(read_only=True)
    tipo_equipo_id = serializers.PrimaryKeyRelatedField(
        queryset=TipoEquipo.objects.all(),
        source="tipo_equipo",
        write_only=True,
    )
    ubicacion = UbicacionSerializer(read_only=True)
    ubicacion_id = serializers.PrimaryKeyRelatedField(
        allow_null=True,
        queryset=Ubicacion.objects.all(),
        required=False,
        source="ubicacion",
        write_only=True,
    )

    campos_ficha_faltantes = serializers.SerializerMethodField()

    @extend_schema_field(serializers.ListField(child=serializers.CharField()))
    def get_campos_ficha_faltantes(self, unidad) -> list[str]:
        return campos_ficha_faltantes(unidad)

    class Meta:
        model = Unidad
        fields = [
            "id",
            "tipo_equipo",
            "tipo_equipo_id",
            "codigo_activo",
            "codigo_peoplesoft",
            "marca",
            "modelo",
            "numero_serie",
            "codigo_proyecto",
            "periodo_calibracion",
            "estado",
            "situacion",
            "ubicacion",
            "campos_ficha_faltantes",
            "ubicacion_id",
            "requiere_revision",
        ]
