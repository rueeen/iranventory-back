from itertools import chain

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import F
from django.utils import timezone

from apps.catalogo.models import TipoEquipo
from apps.inventario.kardex import (
    bloquear_tipos,
    disponibilidad_unidad,
    registrar_movimiento,
)
from apps.inventario.models import MovimientoStock, Unidad
from apps.notificaciones.models import Notificacion
from apps.notificaciones.services import notificar_prestamo, usuarios_staff

from .models import DetallePrestamo, Prestamo


@transaction.atomic
def aprobar_prestamo(prestamo: Prestamo, usuario=None) -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.Estado.SOLICITADA:
        raise ValidationError("Solo los préstamos solicitados pueden aprobarse.")
    if not prestamo.detalles.exists():
        raise ValidationError("El préstamo debe tener al menos un detalle.")

    prestamo.estado = Prestamo.Estado.APROBADA
    prestamo.aprobado_por = usuario
    prestamo.save(update_fields=["estado", "aprobado_por"])
    notificar_prestamo(
        prestamo,
        [prestamo.solicitante, prestamo.docente_responsable],
        Notificacion.Tipo.PRESTAMO_APROBADO,
        "Tu solicitud {numero} fue aprobada",
        excluir=usuario,
    )
    return prestamo


@transaction.atomic
def rechazar_prestamo(prestamo: Prestamo, usuario=None, motivo="") -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.Estado.SOLICITADA:
        raise ValidationError("Solo los préstamos solicitados pueden rechazarse.")

    prestamo.estado = Prestamo.Estado.RECHAZADA
    prestamo.aprobado_por = usuario
    prestamo.motivo_rechazo = motivo or ""
    prestamo.save(update_fields=["estado", "aprobado_por", "motivo_rechazo"])
    notificar_prestamo(
        prestamo,
        [prestamo.solicitante, prestamo.docente_responsable],
        Notificacion.Tipo.PRESTAMO_RECHAZADO,
        "Tu solicitud {numero} fue rechazada",
        mensaje=prestamo.motivo_rechazo,
        excluir=usuario,
    )
    return prestamo


@transaction.atomic
def cancelar_prestamo(prestamo: Prestamo, usuario=None, motivo="") -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado not in {Prestamo.Estado.APROBADA, Prestamo.Estado.PREPARADA}:
        raise ValidationError(
            "Solo los préstamos aprobados o preparados pueden cancelarse. "
            "Use rechazo para solicitudes y devolución para préstamos entregados."
        )

    estado_original = prestamo.estado
    detalles = _detalles_bloqueados(prestamo)
    unidades, tipos = _inventario_bloqueado(detalles)
    for detalle in detalles:
        tipo = tipos[detalle.tipo_equipo_id]
        detalle.tipo_equipo = tipo
        unidad = unidades.get(detalle.unidad_id)
        detalle.unidad = unidad
        detalle.full_clean()
        if detalle.tipo_equipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.SERIE:
            if unidad.situacion == Unidad.Situacion.RESERVADA:
                unidad.situacion = Unidad.Situacion.DISPONIBLE
                unidad.save(update_fields=["situacion"])
                registrar_movimiento(
                    tipo,
                    MovimientoStock.Tipo.LIBERACION_RESERVA,
                    1,
                    disponibilidad_unidad(unidad, tipo),
                    unidad=unidad,
                    usuario=usuario,
                    prestamo=prestamo,
                )
        elif estado_original == Prestamo.Estado.PREPARADA:
            TipoEquipo.objects.select_for_update().filter(
                pk=detalle.tipo_equipo_id
            ).update(stock_granel=F("stock_granel") + detalle.cantidad)
            registrar_movimiento(
                tipo,
                MovimientoStock.Tipo.LIBERACION_RESERVA,
                detalle.cantidad,
                detalle.cantidad,
                usuario=usuario,
                prestamo=prestamo,
            )

    prestamo.estado = Prestamo.Estado.CANCELADA
    # Se reutiliza motivo_rechazo para evitar agregar otro campo de motivo terminal.
    prestamo.motivo_rechazo = motivo or ""
    prestamo.save(update_fields=["estado", "motivo_rechazo"])
    notificar_prestamo(
        prestamo,
        [prestamo.solicitante, prestamo.docente_responsable],
        Notificacion.Tipo.PRESTAMO_CANCELADO,
        "El préstamo {numero} fue cancelado",
        mensaje=prestamo.motivo_rechazo,
        excluir=usuario,
    )
    return prestamo


@transaction.atomic
def preparar_prestamo(prestamo: Prestamo, usuario=None) -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.Estado.APROBADA:
        raise ValidationError("Solo los préstamos aprobados pueden prepararse.")

    detalles = _detalles_bloqueados(prestamo)
    unidades, tipos = _inventario_bloqueado(detalles)
    if not detalles:
        raise ValidationError("El préstamo debe tener al menos un detalle.")

    for detalle in detalles:
        tipo = tipos[detalle.tipo_equipo_id]
        detalle.tipo_equipo = tipo
        unidad = unidades.get(detalle.unidad_id)
        detalle.unidad = unidad
        detalle.full_clean()
        if detalle.tipo_equipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.SERIE:
            if (
                unidad.situacion != Unidad.Situacion.DISPONIBLE
                or unidad.estado != Unidad.Estado.BUENO
                or unidad.requiere_revision
            ):
                raise ValidationError(
                    "No se puede preparar el préstamo porque la unidad "
                    f"{unidad} de {detalle.tipo_equipo} no está disponible "
                    f"(situación: {unidad.get_situacion_display()}, "
                    f"estado: {unidad.get_estado_display()}, "
                    f"requiere revisión: {'sí' if unidad.requiere_revision else 'no'})."
                )
            unidad.situacion = Unidad.Situacion.RESERVADA
            unidad.save(update_fields=["situacion"])
        else:
            actualizadas = (
                TipoEquipo.objects.select_for_update()
                .filter(
                    pk=detalle.tipo_equipo_id,
                    stock_granel__gte=detalle.cantidad,
                )
                .update(stock_granel=F("stock_granel") - detalle.cantidad)
            )
            if actualizadas != 1:
                tipo_equipo = TipoEquipo.objects.get(pk=detalle.tipo_equipo_id)
                raise ValidationError(
                    "No se puede preparar el préstamo porque no hay stock suficiente "
                    f"para {tipo_equipo}: solicitado {detalle.cantidad}, "
                    f"disponible {tipo_equipo.stock_granel}."
                )

        registrar_movimiento(
            tipo,
            MovimientoStock.Tipo.RESERVA_PRESTAMO,
            detalle.cantidad,
            -detalle.cantidad,
            unidad=unidad,
            usuario=usuario,
            prestamo=prestamo,
        )

    prestamo.estado = Prestamo.Estado.PREPARADA
    prestamo.preparado_por = usuario
    prestamo.save(update_fields=["estado", "preparado_por"])
    notificar_prestamo(
        prestamo,
        [prestamo.solicitante],
        Notificacion.Tipo.PRESTAMO_LISTO,
        "Tu préstamo {numero} está listo para retirar en pañol",
        excluir=usuario,
    )
    return prestamo


@transaction.atomic
def entregar_prestamo(prestamo: Prestamo, usuario=None) -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.Estado.PREPARADA:
        raise ValidationError("Solo los préstamos preparados pueden entregarse.")

    detalles = _detalles_bloqueados(prestamo)
    unidades, tipos = _inventario_bloqueado(detalles)
    for detalle in detalles:
        tipo = tipos[detalle.tipo_equipo_id]
        detalle.tipo_equipo = tipo
        unidad = unidades.get(detalle.unidad_id)
        detalle.unidad = unidad
        detalle.full_clean()
        if detalle.tipo_equipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.SERIE:
            if (
                unidad.situacion != Unidad.Situacion.RESERVADA
                or unidad.estado != Unidad.Estado.BUENO
                or unidad.requiere_revision
            ):
                raise ValidationError(
                    f"La unidad {unidad} ya no está reservada y disponible "
                    "para entrega."
                )
            unidad.situacion = Unidad.Situacion.PRESTADA
            unidad.save(update_fields=["situacion"])

        registrar_movimiento(
            tipo,
            MovimientoStock.Tipo.ENTREGA_PRESTAMO,
            detalle.cantidad,
            0,
            unidad=unidad,
            usuario=usuario,
            prestamo=prestamo,
        )

    prestamo.estado = Prestamo.Estado.ENTREGADA
    prestamo.entregado_por = usuario
    prestamo.fecha_entrega = timezone.now()
    prestamo.save(update_fields=["estado", "entregado_por", "fecha_entrega"])
    return prestamo


@transaction.atomic
def iniciar_devolucion(prestamo: Prestamo) -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.Estado.ENTREGADA:
        raise ValidationError(
            "Solo los préstamos entregados pueden entrar a devolución."
        )

    prestamo.estado = Prestamo.Estado.DEVOLUCION
    prestamo.save(update_fields=["estado"])
    return prestamo


@transaction.atomic
def registrar_devolucion(prestamo: Prestamo, detalles: list[dict]) -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.Estado.DEVOLUCION:
        raise ValidationError(
            "Solo se puede registrar devolución en préstamos en estado devolución."
        )

    detalles_por_id = {
        detalle.id: detalle for detalle in _detalles_bloqueados(prestamo)
    }
    for detalle_data in detalles:
        detalle_id = detalle_data["id"]
        detalle = detalles_por_id.get(detalle_id)
        if detalle is None:
            raise ValidationError(
                f"El detalle {detalle_id} no pertenece al préstamo indicado."
            )

        cantidad_devuelta = detalle_data["cantidad_devuelta"]
        cantidad_no_devuelta = detalle_data["cantidad_no_devuelta"]
        condicion = detalle_data.get("condicion", Unidad.Estado.BUENO)
        if cantidad_devuelta + cantidad_no_devuelta > detalle.cantidad:
            raise ValidationError(
                "La suma devuelta y no devuelta no puede superar "
                f"la cantidad prestada del detalle {detalle_id}."
            )

        detalle.cantidad_devuelta = cantidad_devuelta
        detalle.cantidad_no_devuelta = cantidad_no_devuelta
        detalle.condicion_devolucion = condicion
        detalle.full_clean()
        detalle.save(
            update_fields=[
                "cantidad_devuelta",
                "cantidad_no_devuelta",
                "condicion_devolucion",
            ]
        )

    return prestamo


@transaction.atomic
def cerrar_prestamo(prestamo: Prestamo, usuario=None) -> Prestamo:
    prestamo = Prestamo.objects.select_for_update().get(pk=prestamo.pk)
    if prestamo.estado != Prestamo.Estado.DEVOLUCION:
        raise ValidationError("Solo los préstamos en devolución pueden cerrarse.")

    detalles = _detalles_bloqueados(prestamo)
    unidades, tipos = _inventario_bloqueado(detalles)
    hay_faltantes = False
    hay_danos = False
    for detalle in detalles:
        tipo = tipos[detalle.tipo_equipo_id]
        detalle.tipo_equipo = tipo
        unidad = unidades.get(detalle.unidad_id)
        detalle.unidad = unidad
        detalle.full_clean()
        if detalle.cantidad_devuelta + detalle.cantidad_no_devuelta != detalle.cantidad:
            raise ValidationError(
                "Cada detalle debe quedar completamente devuelto "
                "o marcado como no devuelto."
            )
        hay_faltantes |= detalle.cantidad_no_devuelta > 0
        hay_danos |= detalle.cantidad_devuelta > 0 and detalle.condicion_devolucion in {
            Unidad.Estado.MALO,
            Unidad.Estado.REPARABLE,
        }
        if detalle.tipo_equipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.SERIE:
            disponible_antes = disponibilidad_unidad(unidad, tipo)
            if detalle.cantidad_no_devuelta:
                unidad.situacion = Unidad.Situacion.BAJA
            elif detalle.condicion_devolucion == Unidad.Estado.REPARABLE:
                unidad.estado = Unidad.Estado.REPARABLE
                unidad.situacion = Unidad.Situacion.REPARACION
                unidad.requiere_revision = True
            elif detalle.condicion_devolucion == Unidad.Estado.MALO:
                unidad.estado = Unidad.Estado.MALO
                unidad.situacion = Unidad.Situacion.BAJA
                unidad.requiere_revision = True
            else:
                unidad.estado = Unidad.Estado.BUENO
                unidad.situacion = Unidad.Situacion.DISPONIBLE
                unidad.requiere_revision = False
            unidad.save(update_fields=["estado", "situacion", "requiere_revision"])
            movimiento = (
                MovimientoStock.Tipo.BAJA
                if unidad.situacion == Unidad.Situacion.BAJA
                else MovimientoStock.Tipo.DEVOLUCION_PRESTAMO
            )
            registrar_movimiento(
                tipo,
                movimiento,
                1,
                disponibilidad_unidad(unidad, tipo) - disponible_antes,
                unidad=unidad,
                usuario=usuario,
                prestamo=prestamo,
                observacion=(
                    "Devuelta para reparación"
                    if unidad.situacion == Unidad.Situacion.REPARACION
                    else ""
                ),
            )
        else:
            if detalle.cantidad_devuelta:
                TipoEquipo.objects.filter(pk=tipo.pk).update(
                    stock_granel=F("stock_granel") + detalle.cantidad_devuelta,
                )
                registrar_movimiento(
                    tipo,
                    MovimientoStock.Tipo.DEVOLUCION_PRESTAMO,
                    detalle.cantidad_devuelta,
                    detalle.cantidad_devuelta,
                    usuario=usuario,
                    prestamo=prestamo,
                )
            registrar_movimiento(
                tipo,
                MovimientoStock.Tipo.PERDIDA_PRESTAMO,
                detalle.cantidad_no_devuelta,
                0,
                usuario=usuario,
                prestamo=prestamo,
            )

    prestamo.estado = Prestamo.Estado.CERRADA
    prestamo.cerrado_por = usuario
    prestamo.fecha_recepcion = timezone.now()
    prestamo.save(update_fields=["estado", "cerrado_por", "fecha_recepcion"])
    destinatarios = [prestamo.solicitante]
    titulo = "Préstamo {numero} cerrado"
    if hay_faltantes or hay_danos:
        destinatarios = chain(destinatarios, usuarios_staff())
        titulo += " con faltantes" if hay_faltantes else " con daños"
    notificar_prestamo(
        prestamo,
        destinatarios,
        Notificacion.Tipo.PRESTAMO_CERRADO,
        titulo,
        excluir=usuario,
    )
    return prestamo


def _detalles_bloqueados(prestamo: Prestamo) -> list[DetallePrestamo]:
    return list(
        DetallePrestamo.objects.select_related("tipo_equipo", "unidad")
        .select_for_update(of=("self",))
        .filter(prestamo=prestamo)
    )


def _inventario_bloqueado(detalles):
    unidades = {
        unidad.pk: unidad
        for unidad in Unidad.objects.select_for_update()
        .filter(pk__in=[detalle.unidad_id for detalle in detalles if detalle.unidad_id])
        .order_by("pk")
    }
    tipos = bloquear_tipos(detalle.tipo_equipo_id for detalle in detalles)
    return unidades, tipos
