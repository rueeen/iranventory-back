from django.db.models import Count, Q
from django_filters.rest_framework import DjangoFilterBackend
from drf_spectacular.utils import extend_schema
from rest_framework import decorators, response, serializers, status, viewsets
from rest_framework.generics import get_object_or_404
from rest_framework.permissions import IsAuthenticated

from apps.catalogo.models import TipoEquipo
from apps.cuentas.models import Usuario
from apps.inventario.models import Unidad
from apps.mantencion.models import PlanMantencion
from apps.prestamos.models import Prestamo

from .models import Notificacion
from .services import ROLES_STAFF


class NotificacionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Notificacion
        fields = ["id", "tipo", "titulo", "mensaje", "url", "leida", "fecha"]


class ContadoresSerializer(serializers.Serializer):
    prestamos_atrasados = serializers.IntegerField()
    solicitudes_pendientes = serializers.IntegerField()
    por_preparar = serializers.IntegerField()
    mantenciones_vencidas = serializers.IntegerField()
    stock_bajo = serializers.IntegerField()
    requieren_revision = serializers.IntegerField()


class ResumenNotificacionesSerializer(serializers.Serializer):
    no_leidas = serializers.IntegerField()
    contadores = ContadoresSerializer()


class NotificacionesActualizadasSerializer(serializers.Serializer):
    actualizadas = serializers.IntegerField()


class NotificacionViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = Notificacion.objects.all()
    serializer_class = NotificacionSerializer
    permission_classes = [IsAuthenticated]
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["leida"]

    def get_queryset(self):
        return super().get_queryset().filter(usuario_id=self.request.user.pk)

    @extend_schema(request=None, responses={204: None}, filters=False)
    @decorators.action(detail=True, methods=["post"], url_path="marcar-leida")
    def marcar_leida(self, request, pk=None):
        notificacion = get_object_or_404(self.get_queryset(), pk=pk)
        self.get_queryset().filter(pk=notificacion.pk, leida=False).update(leida=True)
        return response.Response(status=status.HTTP_204_NO_CONTENT)

    @extend_schema(request=None, responses=NotificacionesActualizadasSerializer)
    @decorators.action(detail=False, methods=["post"], url_path="marcar-todas-leidas")
    def marcar_todas_leidas(self, request):
        actualizadas = self.get_queryset().filter(leida=False).update(leida=True)
        return response.Response({"actualizadas": actualizadas})

    @extend_schema(responses=ResumenNotificacionesSerializer, filters=False)
    @decorators.action(detail=False, methods=["get"], pagination_class=None)
    def resumen(self, request):
        usuario = request.user
        es_staff = usuario.rol in ROLES_STAFF
        prestamos = Prestamo.objects.all()
        if not es_staff:
            alcance = Q(solicitante_id=usuario.pk)
            if usuario.rol == Usuario.Rol.DOCENTE:
                alcance |= Q(docente_responsable_id=usuario.pk)
            prestamos = prestamos.filter(alcance)

        contadores = {
            "prestamos_atrasados": prestamos.atrasados().count(),
            "solicitudes_pendientes": 0,
            "por_preparar": 0,
            "mantenciones_vencidas": 0,
            "stock_bajo": 0,
            "requieren_revision": 0,
        }
        if es_staff:
            contadores.update(
                prestamos.aggregate(
                    solicitudes_pendientes=Count(
                        "pk", filter=Q(estado=Prestamo.Estado.SOLICITADA)
                    ),
                    por_preparar=Count("pk", filter=Q(estado=Prestamo.Estado.APROBADA)),
                )
            )
            contadores["mantenciones_vencidas"] = (
                PlanMantencion.objects.vencidos().count()
            )
            contadores["stock_bajo"] = TipoEquipo.objects.con_brecha().count()
            contadores["requieren_revision"] = (
                Unidad.objects.filter(requiere_revision=True)
                .exclude(situacion=Unidad.Situacion.BAJA)
                .count()
            )

        return response.Response(
            {
                "no_leidas": self.get_queryset().filter(leida=False).count(),
                "contadores": contadores,
            }
        )
