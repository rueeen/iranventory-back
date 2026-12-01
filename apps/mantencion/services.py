from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Max

from apps.cuentas.models import Usuario
from apps.inventario.kardex import (
    bloquear_tipos,
    disponibilidad_unidad,
    registrar_movimiento,
)
from apps.inventario.models import MovimientoStock, Unidad

from .models import PlanMantencion, RegistroMantencion


@transaction.atomic
def enviar_a_mantencion(unidad, usuario):
    if usuario.rol not in {Usuario.Rol.PANOLERO, Usuario.Rol.DIRECTOR}:
        raise PermissionDenied
    unidad = Unidad.objects.select_for_update().get(pk=unidad.pk)
    if unidad.situacion != Unidad.Situacion.DISPONIBLE:
        raise ValidationError(
            "Solo se puede enviar a mantención una unidad DISPONIBLE; "
            f"la unidad está {unidad.situacion}."
        )
    tipo = bloquear_tipos([unidad.tipo_equipo_id])[unidad.tipo_equipo_id]
    disponible = disponibilidad_unidad(unidad, tipo)
    unidad.situacion = Unidad.Situacion.REPARACION
    unidad._history_user = usuario
    unidad.save(update_fields=["situacion"])
    registrar_movimiento(
        tipo,
        MovimientoStock.Tipo.ENVIO_MANTENCION,
        1,
        -disponible,
        unidad=unidad,
        usuario=usuario,
    )
    return unidad


@transaction.atomic
def registrar_mantencion(datos, usuario) -> RegistroMantencion:
    datos = dict(datos)
    dar_de_baja = datos.pop("dar_de_baja", False)
    unidad = Unidad.objects.select_for_update().get(pk=datos["unidad"].pk)
    if unidad.situacion == Unidad.Situacion.PRESTADA:
        raise ValidationError("No se puede registrar mantención de una unidad prestada")
    datos["unidad"] = unidad
    plan = datos.get("plan")
    if plan:
        plan = PlanMantencion.objects.select_for_update().get(pk=plan.pk)
        datos["plan"] = plan
    registro = RegistroMantencion(**datos, registrado_por=usuario)
    registro._history_user = usuario
    registro.save()
    if plan and (
        not plan.fecha_ultima_mantencion
        or registro.fecha_realizacion > plan.fecha_ultima_mantencion
    ):
        plan.fecha_ultima_mantencion = registro.fecha_realizacion
        plan._history_user = usuario
        plan.save(update_fields=["fecha_ultima_mantencion"])
    if registro.estado_resultante:
        tipo = bloquear_tipos([unidad.tipo_equipo_id])[unidad.tipo_equipo_id]
        situacion_anterior = unidad.situacion
        disponible_antes = disponibilidad_unidad(unidad, tipo)
        unidad.estado = registro.estado_resultante
        campos = ["estado"]
        if (
            unidad.estado == Unidad.Estado.MALO
            and unidad.situacion != Unidad.Situacion.BAJA
        ):
            campos.append("situacion")
            if dar_de_baja:
                unidad.situacion = Unidad.Situacion.BAJA
            else:
                unidad.situacion = Unidad.Situacion.REPARACION
                unidad.requiere_revision = True
                campos.append("requiere_revision")
        elif unidad.situacion == Unidad.Situacion.REPARACION and unidad.estado in {
            Unidad.Estado.BUENO,
            Unidad.Estado.REPARABLE,
        }:
            unidad.situacion = Unidad.Situacion.DISPONIBLE
            campos.append("situacion")
        unidad._history_user = usuario
        unidad.save(update_fields=campos)
        variacion = disponibilidad_unidad(unidad, tipo) - disponible_antes
        movimiento = None
        if unidad.situacion != situacion_anterior:
            movimiento = {
                Unidad.Situacion.BAJA: MovimientoStock.Tipo.BAJA,
                Unidad.Situacion.DISPONIBLE: MovimientoStock.Tipo.RETORNO_MANTENCION,
                Unidad.Situacion.REPARACION: MovimientoStock.Tipo.ENVIO_MANTENCION,
            }[unidad.situacion]
        elif variacion:
            movimiento = MovimientoStock.Tipo.AJUSTE
        if movimiento is not None:
            registrar_movimiento(
                tipo,
                movimiento,
                1,
                variacion,
                unidad=unidad,
                usuario=usuario,
                registro_mantencion=registro,
            )
    return registro


def recalcular_plan(plan_id, usuario):
    if plan_id is None:
        return
    plan = PlanMantencion.objects.select_for_update().get(pk=plan_id)
    plan.fecha_ultima_mantencion = plan.registros.aggregate(
        ultima=Max("fecha_realizacion")
    )["ultima"]
    plan._history_user = usuario
    plan.save(update_fields=["fecha_ultima_mantencion"])
