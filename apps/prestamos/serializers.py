from django.db import transaction
from rest_framework import serializers

from apps.catalogo.models import Asignatura, TipoEquipo
from apps.catalogo.serializers import AsignaturaSerializer, TipoEquipoSerializer
from apps.cuentas.models import Usuario
from apps.inventario.models import Unidad
from apps.inventario.serializers import UnidadSerializer
from apps.notificaciones.models import Notificacion
from apps.notificaciones.services import notificar, usuarios_staff

from .models import DetallePrestamo, Prestamo


class DetallePrestamoSerializer(serializers.ModelSerializer):
    tipo_equipo = TipoEquipoSerializer(read_only=True)
    tipo_equipo_id = serializers.PrimaryKeyRelatedField(
        queryset=TipoEquipo.objects.all(),
        source="tipo_equipo",
        write_only=True,
    )
    unidad = UnidadSerializer(read_only=True)
    unidad_id = serializers.PrimaryKeyRelatedField(
        allow_null=True,
        queryset=Unidad.objects.all(),
        required=False,
        source="unidad",
        write_only=True,
    )

    class Meta:
        model = DetallePrestamo
        fields = [
            "id",
            "tipo_equipo",
            "tipo_equipo_id",
            "unidad",
            "unidad_id",
            "cantidad",
            "cantidad_devuelta",
            "cantidad_no_devuelta",
            "condicion_devolucion",
            "observaciones",
        ]
        read_only_fields = [
            "cantidad_devuelta",
            "cantidad_no_devuelta",
            "condicion_devolucion",
        ]


class RegistrarDevolucionDetalleSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    cantidad_devuelta = serializers.IntegerField(min_value=0)
    cantidad_no_devuelta = serializers.IntegerField(min_value=0)
    condicion = serializers.ChoiceField(
        choices=Unidad.Estado.choices,
        default=Unidad.Estado.BUENO,
    )


class RegistrarDevolucionSerializer(serializers.Serializer):
    detalles = RegistrarDevolucionDetalleSerializer(many=True, allow_empty=False)

    def validate_detalles(self, detalles):
        ids = [detalle["id"] for detalle in detalles]
        if len(ids) != len(set(ids)):
            raise serializers.ValidationError(
                "No se puede informar el mismo detalle más de una vez."
            )
        return detalles


class PrestamoSerializer(serializers.ModelSerializer):
    esta_atrasado = serializers.SerializerMethodField()
    dias_atraso = serializers.SerializerMethodField()
    asignatura = AsignaturaSerializer(read_only=True)
    asignatura_id = serializers.PrimaryKeyRelatedField(
        allow_null=True,
        queryset=Asignatura.objects.all(),
        required=False,
        source="asignatura",
        write_only=True,
    )
    docente_responsable = serializers.SerializerMethodField()

    docente_responsable_id = serializers.PrimaryKeyRelatedField(
        source="docente_responsable",
        queryset=Usuario.objects.filter(rol=Usuario.Rol.DOCENTE),
        allow_null=True,
        required=False,
        write_only=True,
    )
    detalles = DetallePrestamoSerializer(many=True, required=False)

    class Meta:
        model = Prestamo
        fields = [
            "id",
            "solicitante",
            "numero_grupos",
            "docente_responsable",
            "docente_responsable_id",
            "fecha_entrega",
            "fecha_recepcion",
            "asignatura",
            "asignatura_id",
            "estado",
            "fecha_solicitud",
            "fecha_requerida",
            "fecha_devolucion_comprometida",
            "esta_atrasado",
            "dias_atraso",
            "aprobado_por",
            "preparado_por",
            "entregado_por",
            "cerrado_por",
            "motivo_rechazo",
            "observaciones",
            "detalles",
        ]
        read_only_fields = [
            "solicitante",
            "estado",
            "fecha_solicitud",
            "fecha_entrega",
            "fecha_recepcion",
            "aprobado_por",
            "preparado_por",
            "entregado_por",
            "cerrado_por",
            "motivo_rechazo",
        ]

    def get_docente_responsable(self, obj) -> str | None:
        docente = obj.docente_responsable
        if docente is None:
            return None
        return docente.get_full_name() or docente.username

    def get_esta_atrasado(self, obj) -> bool:
        return obj.esta_atrasado()

    def get_dias_atraso(self, obj) -> int | None:
        return obj.dias_atraso()

    def validate(self, attrs):
        fecha_requerida = attrs.get(
            "fecha_requerida",
            getattr(self.instance, "fecha_requerida", None),
        )
        fecha_devolucion_comprometida = attrs.get(
            "fecha_devolucion_comprometida",
            getattr(self.instance, "fecha_devolucion_comprometida", None),
        )

        if (
            fecha_requerida
            and fecha_devolucion_comprometida
            and fecha_devolucion_comprometida < fecha_requerida
        ):
            raise serializers.ValidationError(
                {
                    "fecha_devolucion_comprometida": (
                        "La fecha de devolución comprometida no puede ser anterior "
                        "a la fecha requerida."
                    )
                }
            )

        return attrs

    @transaction.atomic
    def create(self, validated_data):
        detalles_data = validated_data.pop("detalles", [])
        prestamo = Prestamo.objects.create(
            solicitante=self.context["request"].user,
            **validated_data,
        )
        for detalle_data in detalles_data:
            DetallePrestamo.objects.create(prestamo=prestamo, **detalle_data)
        solicitante = prestamo.solicitante
        nombre = solicitante.get_full_name() or solicitante.username
        notificar(
            usuarios_staff(),
            Notificacion.Tipo.SOLICITUD_NUEVA,
            f"Nueva solicitud #{prestamo.pk:06d} de {nombre}",
            url=f"/prestamos?prestamo={prestamo.pk}",
            excluir=solicitante,
        )
        return prestamo

    def update(self, instance, validated_data):
        detalles_data = validated_data.pop("detalles", None)
        if detalles_data is not None and instance.estado != Prestamo.Estado.SOLICITADA:
            raise serializers.ValidationError(
                {
                    "detalles": (
                        "Los detalles del préstamo solo pueden modificarse cuando "
                        "el préstamo está en estado SOLICITADA."
                    )
                }
            )

        instance = super().update(instance, validated_data)
        if detalles_data is not None:
            instance.detalles.all().delete()
            for detalle_data in detalles_data:
                DetallePrestamo.objects.create(prestamo=instance, **detalle_data)
        return instance


class PrestamoAtrasadoResumenSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    fecha_devolucion_comprometida = serializers.DateTimeField()
    dias_atraso = serializers.IntegerField()


class ResumenAtrasosSerializer(serializers.Serializer):
    atrasados = serializers.IntegerField()
    vencen_hoy = serializers.IntegerField()
    mas_antiguo = PrestamoAtrasadoResumenSerializer(allow_null=True)
