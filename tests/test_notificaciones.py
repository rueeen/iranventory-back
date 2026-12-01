from datetime import timedelta
from io import StringIO

import pytest
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import transaction
from django.utils import timezone
from model_bakery import baker
from rest_framework.test import APIClient

from apps.catalogo.models import TipoEquipo
from apps.compras.models import ItemOrdenCompra, OrdenCompra
from apps.compras.services import aceptar_orden_compra, enviar_revision
from apps.cuentas.models import Usuario
from apps.inventario.kardex import registrar_movimiento
from apps.inventario.models import MovimientoStock, Unidad
from apps.mantencion.models import PlanMantencion
from apps.notificaciones.models import Notificacion
from apps.notificaciones.services import notificar
from apps.prestamos.models import DetallePrestamo, Prestamo
from apps.prestamos.services import (
    aprobar_prestamo,
    cancelar_prestamo,
    cerrar_prestamo,
    preparar_prestamo,
    rechazar_prestamo,
)

pytestmark = pytest.mark.django_db
Tipo = Notificacion.Tipo


@pytest.fixture
def actores():
    return {
        rol: baker.make(Usuario, rol=rol, first_name="Juan", last_name="Pérez")
        for rol in ("ALUMNO", "DOCENTE", "PANOLERO", "DIRECTOR")
    }


def _cliente(usuario):
    cliente = APIClient()
    cliente.force_authenticate(usuario)
    return cliente


def _prestamo(actores, estado="SOLICITADA", *, stock=10):
    prestamo = baker.make(
        Prestamo,
        solicitante=actores["ALUMNO"],
        docente_responsable=actores["DOCENTE"],
        estado=estado,
    )
    tipo = baker.make(TipoEquipo, tipo_seguimiento="GRANEL", stock_granel=stock)
    baker.make(DetallePrestamo, prestamo=prestamo, tipo_equipo=tipo, cantidad=1)
    return prestamo


def _destinatarios(tipo):
    return set(
        Notificacion.objects.filter(tipo=tipo).values_list("usuario_id", flat=True)
    )


def test_crear_y_aprobar_solicitud(actores, django_capture_on_commit_callbacks):
    alumno = actores["ALUMNO"]
    panolero = actores["PANOLERO"]
    tipo = baker.make(TipoEquipo, tipo_seguimiento="GRANEL")
    baker.make(Usuario, rol="DIRECTOR", is_active=False)
    with django_capture_on_commit_callbacks(execute=True):
        respuesta = _cliente(alumno).post(
            "/api/prestamos/",
            {
                "docente_responsable_id": actores["DOCENTE"].pk,
                "detalles": [{"tipo_equipo_id": tipo.pk, "cantidad": 1}],
            },
            format="json",
        )
        assert respuesta.status_code == 201, respuesta.data
        assert not Notificacion.objects.exists()
    prestamo = Prestamo.objects.get(pk=respuesta.data["id"])
    novedades = Notificacion.objects.filter(tipo=Tipo.SOLICITUD_NUEVA)
    assert _destinatarios(Tipo.SOLICITUD_NUEVA) == {panolero.pk, actores["DIRECTOR"].pk}
    assert set(novedades.values_list("titulo", "url")) == {
        (
            f"Nueva solicitud #{prestamo.pk:06d} de Juan Pérez",
            f"/prestamos?prestamo={prestamo.pk}",
        )
    }
    with django_capture_on_commit_callbacks(execute=True):
        aprobar_prestamo(prestamo, panolero)
    assert _destinatarios(Tipo.PRESTAMO_APROBADO) == {alumno.pk, actores["DOCENTE"].pk}


def test_rechazo_preparacion_y_cancelacion(actores, django_capture_on_commit_callbacks):
    panolero = actores["PANOLERO"]
    rechazado = _prestamo(actores)
    aprobado = _prestamo(actores, "APROBADA")
    with django_capture_on_commit_callbacks(execute=True):
        rechazar_prestamo(rechazado, panolero, "Faltan antecedentes")
        preparar_prestamo(aprobado, panolero)
        cancelar_prestamo(aprobado, panolero)
    assert set(
        Notificacion.objects.filter(tipo=Tipo.PRESTAMO_RECHAZADO).values_list(
            "mensaje", flat=True
        )
    ) == {"Faltan antecedentes"}
    listo = Notificacion.objects.get(tipo=Tipo.PRESTAMO_LISTO)
    assert listo.usuario == actores["ALUMNO"]
    assert "listo para retirar" in listo.titulo
    assert _destinatarios(Tipo.PRESTAMO_CANCELADO) == {
        actores["ALUMNO"].pk,
        actores["DOCENTE"].pk,
    }


@pytest.mark.parametrize(
    ("devueltas", "condicion", "avisa_staff"),
    [(0, "BUENO", True), (1, "MALO", True), (1, "BUENO", False)],
)
def test_cierre_notifica_segun_resultado(
    actores, django_capture_on_commit_callbacks, devueltas, condicion, avisa_staff
):
    prestamo = _prestamo(actores, "DEVOLUCION")
    prestamo.detalles.update(
        cantidad_devuelta=devueltas,
        cantidad_no_devuelta=1 - devueltas,
        condicion_devolucion=condicion,
    )
    with django_capture_on_commit_callbacks(execute=True):
        cerrar_prestamo(prestamo, actores["PANOLERO"])
    esperados = {actores["ALUMNO"].pk}
    if avisa_staff:
        esperados.add(actores["DIRECTOR"].pk)
    assert _destinatarios(Tipo.PRESTAMO_CERRADO) == esperados
    if devueltas == 0:
        assert (
            "con faltantes"
            in Notificacion.objects.filter(tipo=Tipo.PRESTAMO_CERRADO).first().titulo
        )


def test_fallo_y_rollback_no_notifican(actores, django_capture_on_commit_callbacks):
    prestamo = _prestamo(actores, "APROBADA", stock=1)
    tipo = prestamo.detalles.get().tipo_equipo
    tipo.cantidad_necesaria = 1
    tipo.save(update_fields=["cantidad_necesaria"])
    registrar_movimiento(tipo, MovimientoStock.Tipo.SALDO_INICIAL, 1, 1)
    sin_stock = baker.make(TipoEquipo, tipo_seguimiento="GRANEL", stock_granel=0)
    baker.make(DetallePrestamo, prestamo=prestamo, tipo_equipo=sin_stock)
    with django_capture_on_commit_callbacks(execute=True) as callbacks:
        with pytest.raises(ValidationError, match="stock suficiente"):
            preparar_prestamo(prestamo, actores["PANOLERO"])
        with transaction.atomic():
            notificar([actores["ALUMNO"]], Tipo.PRESTAMO_LISTO, "Aviso")
            transaction.set_rollback(True)
    assert not callbacks
    assert not Notificacion.objects.exists()


def test_orden_avisos_revision_y_resolucion(
    actores, django_capture_on_commit_callbacks
):
    creador = actores["PANOLERO"]
    director = actores["DIRECTOR"]
    orden = baker.make(OrdenCompra, creado_por=creador, numero="OC-2026-0004")
    baker.make(ItemOrdenCompra, orden_compra=orden)
    with django_capture_on_commit_callbacks(execute=True):
        enviar_revision(orden, creador)
        aceptar_orden_compra(orden, director)
    assert _destinatarios(Tipo.OC_EN_REVISION) == {director.pk}
    assert _destinatarios(Tipo.OC_RESUELTA) == {creador.pk}
    assert (
        Notificacion.objects.get(tipo=Tipo.OC_RESUELTA).titulo
        == "OC-2026-0004 aceptada"
    )


def test_stock_bajo_serie_solo_al_perder_existencias(
    actores, django_capture_on_commit_callbacks
):
    tipo = baker.make(TipoEquipo, nombre="Arduino", cantidad_necesaria=3)
    reservada, disponible, _ = baker.make(Unidad, tipo_equipo=tipo, _quantity=3)
    registrar_movimiento(tipo, MovimientoStock.Tipo.SALDO_INICIAL, 3, 3)
    prestamo = baker.make(Prestamo, solicitante=actores["ALUMNO"], estado="APROBADA")
    baker.make(DetallePrestamo, prestamo=prestamo, tipo_equipo=tipo, unidad=reservada)
    actor = actores["PANOLERO"]

    with django_capture_on_commit_callbacks(execute=True):
        preparar_prestamo(prestamo, actor)
    assert not Notificacion.objects.filter(tipo=Tipo.STOCK_BAJO).exists()
    assert tipo.movimientos.first().saldo_total == 3

    with django_capture_on_commit_callbacks(execute=True):
        respuesta = _cliente(actor).patch(
            f"/api/unidades/{disponible.pk}/", {"situacion": "BAJA"}
        )
        assert respuesta.status_code == 200, respuesta.data
    aviso = Notificacion.objects.get(tipo=Tipo.STOCK_BAJO)
    assert aviso.titulo == "Stock bajo: Arduino (2 de 3)"
    assert aviso.usuario == actores["DIRECTOR"]


def test_stock_bajo_granel_solo_al_cruzar_y_una_vez_al_dia(
    actores, django_capture_on_commit_callbacks
):
    tipo = baker.make(
        TipoEquipo,
        nombre="Cable",
        tipo_seguimiento="GRANEL",
        stock_granel=25,
        cantidad_necesaria=20,
    )
    registrar_movimiento(tipo, MovimientoStock.Tipo.SALDO_INICIAL, 25, 25)
    prestamo = baker.make(Prestamo, solicitante=actores["ALUMNO"], estado="APROBADA")
    baker.make(DetallePrestamo, prestamo=prestamo, tipo_equipo=tipo, cantidad=10)
    with django_capture_on_commit_callbacks(execute=True):
        preparar_prestamo(prestamo, actores["PANOLERO"])

    cliente = _cliente(actores["PANOLERO"])
    ruta = f"/api/tipos-equipo/{tipo.pk}/ajustar-stock/"
    for stock in (14, 20, 17):
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            respuesta = cliente.post(ruta, {"stock_nuevo": stock, "motivo": "Conteo"})
            assert respuesta.status_code == 200, respuesta.data
        assert len(callbacks) == int(stock == 17)
    aviso = Notificacion.objects.get(tipo=Tipo.STOCK_BAJO)
    assert aviso.usuario == actores["DIRECTOR"]
    assert aviso.titulo == "Stock bajo: Cable (15 de 20)"
    assert aviso.clave == f"stock_bajo:{tipo.pk}:{timezone.localdate()}"


def test_stock_bajo_sin_movimiento_anterior_no_avisa(
    actores, django_capture_on_commit_callbacks
):
    tipo = baker.make(
        TipoEquipo,
        tipo_seguimiento="GRANEL",
        stock_granel=20,
        cantidad_necesaria=20,
    )
    cliente = _cliente(actores["PANOLERO"])
    with django_capture_on_commit_callbacks(execute=True):
        respuesta = cliente.post(
            f"/api/tipos-equipo/{tipo.pk}/ajustar-stock/",
            {"stock_nuevo": 19, "motivo": "Conteo"},
        )
        assert respuesta.status_code == 200, respuesta.data
    assert not Notificacion.objects.filter(tipo=Tipo.STOCK_BAJO).exists()


def test_generar_notificaciones_es_idempotente_y_limpia(
    actores, django_capture_on_commit_callbacks
):
    prestamo = _prestamo(actores, "ENTREGADA")
    prestamo.fecha_devolucion_comprometida = timezone.now() - timedelta(days=1)
    prestamo.save()
    plan = baker.make(PlanMantencion)
    antiguo = timezone.now() - timedelta(days=91)
    leida = baker.make(Notificacion, tipo=Tipo.PRESTAMO_APROBADO, clave="", leida=True)
    no_leida = baker.make(
        Notificacion, tipo=Tipo.PRESTAMO_APROBADO, clave="", leida=False
    )
    Notificacion.objects.filter(pk__in=[leida.pk, no_leida.pk]).update(fecha=antiguo)

    def generar():
        salida = StringIO()
        with django_capture_on_commit_callbacks(execute=True):
            call_command("generar_notificaciones", stdout=salida)
        return salida.getvalue()

    assert "creadas: 6; borradas: 1" in generar()
    assert "creadas: 0; borradas: 0" in generar()
    assert _destinatarios(Tipo.PRESTAMO_ATRASADO) == {u.pk for u in actores.values()}
    mantenciones = Notificacion.objects.filter(tipo=Tipo.MANTENCION_VENCIDA)
    assert set(mantenciones.values_list("clave", flat=True)) == {
        f"mantencion:{plan.pk}:None"
    }
    assert mantenciones.count() == 2
    assert Notificacion.objects.filter(pk=no_leida.pk).exists()

    aviso = Notificacion.objects.get(
        tipo=Tipo.PRESTAMO_ATRASADO, usuario=actores["ALUMNO"]
    )
    Notificacion.objects.filter(pk=aviso.pk).update(leida=True, fecha=antiguo)
    assert "creadas: 0; borradas: 1" in generar()
    assert not Notificacion.objects.filter(
        usuario=actores["ALUMNO"], clave=aviso.clave
    ).exists()


def test_api_bandeja_aislada_y_marcas(actores):
    alumno = actores["ALUMNO"]
    propias = baker.make(Notificacion, usuario=alumno, clave="", _quantity=2)
    ajena = baker.make(Notificacion, usuario=actores["DOCENTE"])
    cliente = _cliente(alumno)
    ruta = "/api/notificaciones/"
    respuesta = cliente.get(ruta, {"leida": "false"})
    assert respuesta.status_code == 200
    assert {fila["id"] for fila in respuesta.data["results"]} == {n.pk for n in propias}
    assert cliente.post(f"{ruta}{ajena.pk}/marcar-leida/").status_code == 404
    assert cliente.post(f"{ruta}abc/marcar-leida/").status_code == 404
    accion = f"{ruta}{propias[0].pk}/marcar-leida/"
    assert cliente.post(accion).status_code == cliente.post(accion).status_code == 204
    assert cliente.get(ruta, {"leida": "true"}).data["count"] == 1
    assert cliente.post(ruta + "marcar-todas-leidas/").data == {"actualizadas": 1}
    assert cliente.get(ruta, {"leida": "false"}).data["count"] == 0
    ajena.refresh_from_db()
    assert not ajena.leida
    assert APIClient().get(ruta).status_code == 401


def test_resumen_cuenta_por_rol(actores, django_assert_max_num_queries):
    atraso = timezone.now() - timedelta(hours=1)
    for solicitante, responsable in (
        (actores["ALUMNO"], actores["DOCENTE"]),
        (actores["DOCENTE"], None),
        (baker.make(Usuario, rol="ALUMNO"), None),
    ):
        baker.make(
            Prestamo,
            solicitante=solicitante,
            docente_responsable=responsable,
            estado="ENTREGADA",
            fecha_devolucion_comprometida=atraso,
        )
    baker.make(Prestamo, estado="SOLICITADA", _quantity=2)
    baker.make(Prestamo, estado="APROBADA")
    baker.make(PlanMantencion)
    baker.make(PlanMantencion, activo=False)
    baker.make(
        TipoEquipo, tipo_seguimiento="GRANEL", stock_granel=3, cantidad_necesaria=4
    )
    serie = baker.make(TipoEquipo, tipo_seguimiento="SERIE", cantidad_necesaria=1)
    baker.make(Unidad, tipo_equipo=serie, requiere_revision=True)
    baker.make(Unidad, tipo_equipo=serie, requiere_revision=True, situacion="BAJA")
    baker.make(Notificacion, usuario=actores["ALUMNO"], leida=False)
    ruta = "/api/notificaciones/resumen/"
    for rol, atrasados, no_leidas in (("ALUMNO", 1, 1), ("DOCENTE", 2, 0)):
        assert _cliente(actores[rol]).get(ruta).data == {
            "no_leidas": no_leidas,
            "contadores": {
                "prestamos_atrasados": atrasados,
                "solicitudes_pendientes": 0,
                "por_preparar": 0,
                "mantenciones_vencidas": 0,
                "stock_bajo": 0,
                "requieren_revision": 0,
            },
        }
    with django_assert_max_num_queries(6):
        resumen = _cliente(actores["PANOLERO"]).get(ruta)
    assert resumen.status_code == 200
    assert resumen.data["contadores"] == {
        "prestamos_atrasados": 3,
        "solicitudes_pendientes": 2,
        "por_preparar": 1,
        "mantenciones_vencidas": 1,
        "stock_bajo": 1,
        "requieren_revision": 1,
    }
