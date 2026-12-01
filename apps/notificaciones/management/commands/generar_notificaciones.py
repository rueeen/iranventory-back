from datetime import timedelta
from itertools import chain

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.mantencion.models import PlanMantencion
from apps.notificaciones.models import ClaveNotificacionEliminada, Notificacion
from apps.notificaciones.services import TIPOS_PERIODICOS, notificar, usuarios_staff
from apps.prestamos.models import Prestamo


class Command(BaseCommand):
    help = "Genera avisos de préstamos atrasados y mantenciones vencidas."

    def handle(self, *args, **options):
        ahora = timezone.now()
        borradas = self._limpiar(ahora - timedelta(days=90))
        avisos = Notificacion.objects.filter(tipo__in=TIPOS_PERIODICOS)
        anteriores = avisos.count()
        staff = list(usuarios_staff())
        atrasados = Prestamo.objects.atrasados(ahora).select_related(
            "solicitante", "docente_responsable"
        )
        for prestamo in atrasados.iterator():
            notificar(
                chain((prestamo.solicitante, prestamo.docente_responsable), staff),
                Notificacion.Tipo.PRESTAMO_ATRASADO,
                f"Préstamo #{prestamo.pk:06d} atrasado",
                url=f"/prestamos?prestamo={prestamo.pk}",
                clave=f"atraso:{prestamo.pk}",
            )

        vencidas = PlanMantencion.objects.vencidos(timezone.localdate(ahora))
        for plan in vencidas.iterator():
            vencimiento = plan.fecha_proxima_mantencion
            notificar(
                staff,
                Notificacion.Tipo.MANTENCION_VENCIDA,
                f"Mantención vencida: {plan.actividad}",
                clave=f"mantencion:{plan.pk}:{vencimiento}",
            )

        def informar():
            creadas = avisos.count() - anteriores
            self.stdout.write(
                f"Notificaciones creadas: {creadas}; borradas: {borradas}."
            )

        transaction.on_commit(informar)

    @transaction.atomic
    def _limpiar(self, limite):
        antiguas = Notificacion.objects.filter(leida=True, fecha__lt=limite)
        periodicas = antiguas.filter(tipo__in=TIPOS_PERIODICOS).exclude(clave="")
        claves = periodicas.values_list("usuario_id", "clave").iterator(chunk_size=500)
        lote = []
        for usuario_id, clave in claves:
            lote.append(ClaveNotificacionEliminada(usuario_id=usuario_id, clave=clave))
            if len(lote) == 500:
                ClaveNotificacionEliminada.objects.bulk_create(
                    lote, ignore_conflicts=True
                )
                lote.clear()
        ClaveNotificacionEliminada.objects.bulk_create(lote, ignore_conflicts=True)
        borradas, _ = antiguas.delete()
        return borradas
