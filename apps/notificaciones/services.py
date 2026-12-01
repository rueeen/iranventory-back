from django.db import transaction

from apps.cuentas.models import Usuario

from .models import ClaveNotificacionEliminada, Notificacion

ROLES_STAFF = (Usuario.Rol.PANOLERO, Usuario.Rol.DIRECTOR)
TIPOS_PERIODICOS = (
    Notificacion.Tipo.PRESTAMO_ATRASADO,
    Notificacion.Tipo.MANTENCION_VENCIDA,
)


def usuarios_staff():
    return Usuario.objects.filter(is_active=True, rol__in=ROLES_STAFF)


def notificar(usuarios, tipo, titulo, mensaje="", url="", clave="", *, excluir=None):
    excluido = excluir.pk if excluir is not None else None
    ids = {usuario.pk for usuario in usuarios if usuario is not None}
    ids.discard(excluido)
    ids.discard(None)
    if not ids:
        return

    def crear():
        # Revalidar la existencia por si un destinatario fue eliminado en la operación.
        destinatarios = Usuario.objects.filter(pk__in=ids)
        if clave and tipo in TIPOS_PERIODICOS:
            archivados = ClaveNotificacionEliminada.objects.filter(clave=clave)
            destinatarios = destinatarios.exclude(
                pk__in=archivados.values("usuario_id")
            )
        Notificacion.objects.bulk_create(
            [
                Notificacion(
                    usuario_id=usuario_id,
                    tipo=tipo,
                    titulo=titulo[:120],
                    mensaje=mensaje[:300],
                    url=url,
                    clave=clave,
                )
                for usuario_id in destinatarios.values_list("pk", flat=True)
            ],
            ignore_conflicts=True,
        )

    transaction.on_commit(crear)


def notificar_prestamo(prestamo, usuarios, tipo, titulo, mensaje="", *, excluir=None):
    notificar(
        usuarios,
        tipo,
        titulo.format(numero=f"#{prestamo.pk:06d}"),
        mensaje,
        url=f"/prestamos?prestamo={prestamo.pk}",
        excluir=excluir,
    )
