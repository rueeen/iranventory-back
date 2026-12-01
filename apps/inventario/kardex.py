from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from apps.catalogo.models import TipoEquipo
from apps.notificaciones.models import Notificacion
from apps.notificaciones.services import notificar, usuarios_staff

from .models import MovimientoStock, Unidad


def bloquear_tipos(ids):
    """Serializa los cambios y la lectura de saldos de cada tipo en la transacción."""
    return {
        tipo.pk: tipo
        for tipo in TipoEquipo.objects.select_for_update()
        .filter(pk__in=ids)
        .order_by("pk")
    }


def disponibilidad_unidad(unidad, tipo_equipo):
    return int(
        tipo_equipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.SERIE
        and unidad.situacion == Unidad.Situacion.DISPONIBLE
        and unidad.estado == Unidad.Estado.BUENO
        and not unidad.requiere_revision
    )


def registrar_movimiento(
    tipo_equipo,
    tipo,
    cantidad,
    variacion,
    *,
    unidad=None,
    usuario=None,
    prestamo=None,
    orden_compra=None,
    registro_mantencion=None,
    observacion="",
) -> MovimientoStock | None:
    if cantidad == 0:
        return None
    if cantidad < 0:
        raise ValueError("La cantidad del movimiento debe ser positiva.")
    tipo_equipo.refresh_from_db(
        fields=["nombre", "stock_granel", "tipo_seguimiento", "cantidad_necesaria"]
    )
    total_despues = tipo_equipo.stock_total
    umbral = tipo_equipo.cantidad_necesaria
    total_antes = None
    if umbral > 0 and total_despues < umbral:
        total_antes = tipo_equipo.movimientos.values_list(
            "saldo_total", flat=True
        ).first()

    movimiento = MovimientoStock.objects.create(
        tipo_equipo=tipo_equipo,
        tipo=tipo,
        cantidad=cantidad,
        variacion=variacion,
        saldo_disponible=tipo_equipo.stock_disponible,
        saldo_total=total_despues,
        unidad=unidad,
        usuario=usuario,
        prestamo=prestamo,
        orden_compra=orden_compra,
        registro_mantencion=registro_mantencion,
        observacion=observacion,
    )
    if total_antes is not None and umbral <= total_antes:
        fecha = timezone.localdate(movimiento.fecha)
        notificar(
            usuarios_staff(),
            Notificacion.Tipo.STOCK_BAJO,
            f"Stock bajo: {tipo_equipo.nombre} ({total_despues} de {umbral})",
            clave=f"stock_bajo:{tipo_equipo.pk}:{fecha}",
            excluir=usuario,
        )
    return movimiento


@dataclass
class CambioUnidad:
    unidad: Unidad | None


@contextmanager
def auditar_unidad(tipo_id, usuario, *, unidad_id=None) -> Iterator[CambioUnidad]:
    with transaction.atomic():
        anterior = (
            Unidad.objects.select_for_update().get(pk=unidad_id)
            if unidad_id is not None
            else None
        )
        anterior_id = anterior.tipo_equipo_id if anterior else tipo_id
        nuevo_id = tipo_id if tipo_id is not None else anterior_id
        tipos = bloquear_tipos([anterior_id, nuevo_id])
        previo, nuevo = tipos[anterior_id], tipos[nuevo_id]
        disponible_antes = disponibilidad_unidad(anterior, previo) if anterior else 0
        baja_antes = (
            anterior is not None and anterior.situacion == Unidad.Situacion.BAJA
        )

        cambio = CambioUnidad(anterior)
        yield cambio

        unidad = cambio.unidad
        disponible = disponibilidad_unidad(unidad, nuevo)
        baja = unidad.situacion == Unidad.Situacion.BAJA
        reasignada = anterior_id != nuevo_id
        if anterior is None:
            registrar_movimiento(
                nuevo,
                MovimientoStock.Tipo.ALTA_MANUAL,
                1,
                disponible,
                unidad=unidad,
                usuario=usuario,
            )
        else:
            if reasignada:
                registrar_movimiento(
                    previo,
                    MovimientoStock.Tipo.AJUSTE,
                    1,
                    -disponible_antes,
                    unidad=unidad,
                    usuario=usuario,
                    observacion="Unidad reasignada a otro tipo de equipo",
                )
            delta = disponible - (0 if reasignada else disponible_antes)
            if delta or baja_antes != baja or reasignada:
                movimiento = (
                    MovimientoStock.Tipo.BAJA
                    if baja and not baja_antes
                    else MovimientoStock.Tipo.AJUSTE
                )
                registrar_movimiento(
                    nuevo,
                    movimiento,
                    1,
                    delta,
                    unidad=unidad,
                    usuario=usuario,
                )


@transaction.atomic
def eliminar_unidad(unidad_id, usuario):
    unidad = Unidad.objects.select_for_update().get(pk=unidad_id)
    tipo = bloquear_tipos([unidad.tipo_equipo_id])[unidad.tipo_equipo_id]
    variacion = -disponibilidad_unidad(unidad, tipo)
    codigo = unidad.codigo_activo
    unidad.delete()
    registrar_movimiento(
        tipo,
        MovimientoStock.Tipo.AJUSTE,
        1,
        variacion,
        usuario=usuario,
        observacion=f"Eliminación de unidad {codigo}"
        if codigo
        else "Eliminación de unidad",
    )


def registrar_cambio_tipo(tipo, usuario, *, disponible_antes, total_antes, observacion):
    variacion = tipo.stock_disponible - disponible_antes
    cambio_total = tipo.stock_total - total_antes
    if variacion or cambio_total:
        registrar_movimiento(
            tipo,
            MovimientoStock.Tipo.AJUSTE,
            max(abs(variacion), abs(cambio_total)),
            variacion,
            usuario=usuario,
            observacion=observacion,
        )


def registrar_alta_tipo(tipo, usuario):
    if tipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.GRANEL:
        registrar_movimiento(
            tipo,
            MovimientoStock.Tipo.ALTA_MANUAL,
            tipo.stock_granel,
            tipo.stock_granel,
            usuario=usuario,
        )
