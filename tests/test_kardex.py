from datetime import timedelta
from importlib import import_module
from io import BytesIO
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.contrib import admin
from django.core.exceptions import ValidationError
from django.db import connection
from django.utils import timezone
from model_bakery import baker
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.catalogo.models import TipoEquipo
from apps.compras.models import ItemOrdenCompra, OrdenCompra
from apps.compras.services import aceptar_orden_compra
from apps.cuentas.models import Usuario
from apps.inventario.models import MovimientoStock, Unidad
from apps.mantencion.services import enviar_a_mantencion, registrar_mantencion
from apps.prestamos.models import DetallePrestamo, Prestamo
from apps.prestamos.services import (
    cancelar_prestamo,
    cerrar_prestamo,
    entregar_prestamo,
    iniciar_devolucion,
    preparar_prestamo,
    registrar_devolucion,
)

pytestmark = pytest.mark.django_db
Movimiento = MovimientoStock.Tipo


@pytest.fixture
def panolero():
    return baker.make(Usuario, rol=Usuario.Rol.PANOLERO)


@pytest.fixture
def cliente(panolero):
    cliente = APIClient()
    cliente.force_authenticate(panolero)
    return cliente


def _saldo_inicial():
    migracion = import_module("apps.inventario.migrations.0007_saldo_inicial_kardex")
    migracion.crear_saldos(apps, SimpleNamespace(connection=connection))


def _cuadra(tipo):
    tipo.refresh_from_db()
    movimientos = tipo.movimientos.all()
    assert (
        sum(movimiento.variacion for movimiento in movimientos) == tipo.stock_disponible
    )
    ultimo = movimientos.first()
    assert ultimo.saldo_total == tipo.stock_total
    assert ultimo.saldo_disponible == tipo.stock_disponible


def _prestamo(tipo, unidad=None, cantidad=1):
    prestamo = baker.make(Prestamo, estado=Prestamo.Estado.APROBADA)
    detalle = baker.make(
        DetallePrestamo,
        prestamo=prestamo,
        tipo_equipo=tipo,
        unidad=unidad,
        cantidad=cantidad,
    )
    return prestamo, detalle


def _cerrar(prestamo, detalle, panolero, devueltas, condicion=Unidad.Estado.BUENO):
    iniciar_devolucion(prestamo)
    registrar_devolucion(
        prestamo,
        [
            {
                "id": detalle.pk,
                "cantidad_devuelta": devueltas,
                "cantidad_no_devuelta": detalle.cantidad - devueltas,
                "condicion": condicion,
            }
        ],
    )
    cerrar_prestamo(prestamo, panolero)


def test_prestamo_granel_descuenta_al_preparar_y_registra_perdida(panolero):
    tipo = baker.make(TipoEquipo, tipo_seguimiento="GRANEL", stock_granel=100)
    _saldo_inicial()
    prestamo, detalle = _prestamo(tipo, cantidad=10)
    preparar_prestamo(prestamo, panolero)
    entregar_prestamo(prestamo, panolero)
    _cerrar(prestamo, detalle, panolero, devueltas=8)

    assert list(
        prestamo.movimientos_stock.order_by("pk").values_list(
            "tipo", "cantidad", "variacion", "saldo_disponible", "usuario_id"
        )
    ) == [
        (Movimiento.RESERVA_PRESTAMO, 10, -10, 90, panolero.pk),
        (Movimiento.ENTREGA_PRESTAMO, 10, 0, 90, panolero.pk),
        (Movimiento.DEVOLUCION_PRESTAMO, 8, 8, 98, panolero.pk),
        (Movimiento.PERDIDA_PRESTAMO, 2, 0, 98, panolero.pk),
    ]
    _cuadra(tipo)


@pytest.mark.parametrize(
    ("estado", "tipo_movimiento", "variacion", "total", "observacion"),
    [
        ("BUENO", Movimiento.DEVOLUCION_PRESTAMO, 1, 1, ""),
        ("MALO", Movimiento.BAJA, 0, 0, ""),
        ("REPARABLE", Movimiento.DEVOLUCION_PRESTAMO, 0, 1, "Devuelta para reparación"),
    ],
)
def test_prestamo_serie(
    panolero, estado, tipo_movimiento, variacion, total, observacion
):
    unidad = baker.make(Unidad)
    tipo = unidad.tipo_equipo
    _saldo_inicial()
    prestamo, detalle = _prestamo(tipo, unidad)
    preparar_prestamo(prestamo, panolero)
    entregar_prestamo(prestamo, panolero)
    _cerrar(prestamo, detalle, panolero, devueltas=1, condicion=estado)
    assert list(
        prestamo.movimientos_stock.order_by("pk").values_list(
            "tipo", "variacion", "saldo_total", "unidad_id", "observacion"
        )
    ) == [
        (Movimiento.RESERVA_PRESTAMO, -1, 1, unidad.pk, ""),
        (Movimiento.ENTREGA_PRESTAMO, 0, 1, unidad.pk, ""),
        (tipo_movimiento, variacion, total, unidad.pk, observacion),
    ]
    _cuadra(tipo)


@pytest.mark.parametrize("preparado", [True, False])
def test_cancelacion(panolero, preparado):
    tipo = baker.make(TipoEquipo, tipo_seguimiento="GRANEL", stock_granel=100)
    _saldo_inicial()
    prestamo, _ = _prestamo(tipo, cantidad=10)
    if preparado:
        preparar_prestamo(prestamo, panolero)
    cancelar_prestamo(prestamo, panolero)
    liberaciones = prestamo.movimientos_stock.filter(tipo=Movimiento.LIBERACION_RESERVA)
    assert liberaciones.count() == int(preparado)
    if preparado:
        assert liberaciones.get().variacion == 10
    _cuadra(tipo)


def test_falla_al_preparar_revierte_stock_y_movimientos(panolero):
    tipo = baker.make(TipoEquipo, tipo_seguimiento="GRANEL", stock_granel=2)
    _saldo_inicial()
    prestamo, _ = _prestamo(tipo, cantidad=2)
    baker.make(DetallePrestamo, prestamo=prestamo, tipo_equipo=tipo, cantidad=1)
    with pytest.raises(ValidationError, match="stock suficiente"):
        preparar_prestamo(prestamo, panolero)
    assert not prestamo.movimientos_stock.exists()
    _cuadra(tipo)


def test_compra_registra_una_entrada_por_unidad_o_item(panolero):
    orden = baker.make(OrdenCompra, numero="OC-PRUEBA", estado="EN_REVISION")
    serie = baker.make(TipoEquipo, tipo_seguimiento="SERIE")
    granel = baker.make(TipoEquipo, tipo_seguimiento="GRANEL")
    for tipo, cantidad, codigos in (
        (serie, 3, ["A-1", "A-2", "A-3"]),
        (granel, 50, []),
    ):
        baker.make(
            ItemOrdenCompra,
            orden_compra=orden,
            tipo_equipo=tipo,
            cantidad_solicitada=cantidad,
            cantidad_recibida=cantidad,
            codigos_activo=codigos,
        )
    aceptar_orden_compra(orden, panolero)
    assert list(
        orden.movimientos_stock.order_by("pk").values_list(
            "tipo", "cantidad", "variacion", "saldo_total"
        )
    ) == [(Movimiento.ENTRADA_COMPRA, 1, 1, saldo) for saldo in (1, 2, 3)] + [
        (Movimiento.ENTRADA_COMPRA, 50, 50, 50)
    ]
    _cuadra(serie)
    _cuadra(granel)


def test_mantencion_registra_envio_retorno_y_baja(panolero):
    unidad = baker.make(Unidad)
    _saldo_inicial()

    def registrar(estado, **opciones):
        return registrar_mantencion(
            dict(
                unidad=unidad,
                fecha_realizacion=timezone.localdate(),
                tipo="PREVENTIVO",
                descripcion="Prueba",
                estado_resultante=estado,
                **opciones,
            ),
            panolero,
        )

    enviar_a_mantencion(unidad, panolero)
    retorno = registrar("BUENO")
    enviar_a_mantencion(unidad, panolero)
    baja = registrar("MALO", dar_de_baja=True)
    assert list(
        unidad.movimientos.exclude(tipo=Movimiento.SALDO_INICIAL)
        .order_by("pk")
        .values_list("tipo", "variacion", "registro_mantencion_id")
    ) == [
        (Movimiento.ENVIO_MANTENCION, -1, None),
        (Movimiento.RETORNO_MANTENCION, 1, retorno.pk),
        (Movimiento.ENVIO_MANTENCION, -1, None),
        (Movimiento.BAJA, 0, baja.pk),
    ]
    _cuadra(unidad.tipo_equipo)


def test_alta_y_edicion_manual_de_unidad(cliente):
    tipo = baker.make(TipoEquipo, tipo_seguimiento="SERIE")
    respuesta = cliente.post(
        "/api/unidades/", {"tipo_equipo_id": tipo.pk}, format="json"
    )
    assert respuesta.status_code == 201, respuesta.data
    ruta = f"/api/unidades/{respuesta.data['id']}/"
    assert cliente.patch(ruta, {"marca": "Nueva marca"}).status_code == 200
    assert cliente.patch(ruta, {"situacion": "BAJA"}).status_code == 200
    assert list(tipo.movimientos.order_by("pk").values_list("tipo", "variacion")) == [
        (Movimiento.ALTA_MANUAL, 1),
        (Movimiento.BAJA, -1),
    ]
    _cuadra(tipo)


def test_ajuste_stock_granel(cliente):
    alta = cliente.post(
        "/api/tipos-equipo/",
        {"nombre": "Tornillos", "tipo_seguimiento": "GRANEL", "stock_granel": 5},
        format="json",
    )
    assert alta.status_code == 201, alta.data
    tipo = TipoEquipo.objects.get(pk=alta.data["id"])
    ruta = f"/api/tipos-equipo/{tipo.pk}/"
    ajuste = ruta + "ajustar-stock/"
    assert cliente.patch(ruta, {"stock_granel": 30}).data["stock_granel"] == 5
    assert cliente.post(ajuste, {"stock_nuevo": 10, "motivo": ""}).status_code == 400
    assert cliente.post(ajuste, {"stock_nuevo": 5, "motivo": "Conteo"}).data == {
        "detail": "El stock no cambió."
    }
    respuesta = cliente.post(ajuste, {"stock_nuevo": 10, "motivo": "Conteo"})
    assert respuesta.status_code == 200
    assert respuesta.data["stock_granel"] == 10
    movimiento = tipo.movimientos.first()
    assert (movimiento.tipo, movimiento.variacion, movimiento.observacion) == (
        Movimiento.AJUSTE,
        5,
        "Conteo",
    )
    _cuadra(tipo)

    serie = baker.make(TipoEquipo, tipo_seguimiento="SERIE")
    assert (
        cliente.post(
            f"/api/tipos-equipo/{serie.pk}/ajustar-stock/",
            {"stock_nuevo": 10, "motivo": "Conteo"},
        ).status_code
        == 400
    )
    cliente.force_authenticate(baker.make(Usuario, rol="ALUMNO"))
    assert (
        cliente.post(ajuste, {"stock_nuevo": 2, "motivo": "Conteo"}).status_code == 403
    )


def test_saldo_inicial_incluye_existencias_sin_disponibilidad():
    serie = baker.make(TipoEquipo, tipo_seguimiento="SERIE")
    for situacion in ("DISPONIBLE", "RESERVADA", "BAJA"):
        baker.make(Unidad, tipo_equipo=serie, situacion=situacion)
    vacio = baker.make(TipoEquipo, tipo_seguimiento="SERIE")
    _saldo_inicial()
    saldo = serie.movimientos.get()
    assert (saldo.cantidad, saldo.variacion, saldo.saldo_total) == (2, 1, 2)
    saldo_vacio = vacio.movimientos.get()
    assert (saldo_vacio.cantidad, saldo_vacio.variacion, saldo_vacio.saldo_total) == (
        1,
        0,
        0,
    )
    _cuadra(serie)
    _cuadra(vacio)


def test_api_filtra_y_exporta_los_mismos_movimientos(cliente):
    tipo = baker.make(TipoEquipo, tipo_seguimiento="GRANEL", stock_granel=10)
    baker.make(TipoEquipo)
    _saldo_inicial()
    assert (
        cliente.post(
            f"/api/tipos-equipo/{tipo.pk}/ajustar-stock/",
            {"stock_nuevo": 6, "motivo": "=2+2"},
        ).status_code
        == 200
    )
    ahora = timezone.now()
    ruta = "/api/movimientos-stock/"
    filtros = {
        "tipo_equipo": tipo.pk,
        "tipo": ["AJUSTE", "BAJA"],
        "desde": (ahora - timedelta(minutes=1)).isoformat(),
        "hasta": (ahora + timedelta(minutes=1)).isoformat(),
    }
    respuesta = cliente.get(ruta, filtros)
    assert respuesta.status_code == 200
    assert respuesta.data["count"] == 1
    actual = respuesta.data["results"][0]
    assert actual["tipo_equipo_nombre"] == tipo.nombre
    assert actual["variacion"] == -4
    assert (
        cliente.get(ruta, {**filtros, "search": "sin coincidencia"}).data["count"] == 0
    )
    assert (
        cliente.get(
            ruta,
            {**filtros, "desde": (ahora + timedelta(seconds=1)).isoformat()},
        ).data["count"]
        == 0
    )
    respuesta = cliente.get(ruta + "exportar/", filtros)
    assert respuesta.status_code == 200
    libro = load_workbook(BytesIO(respuesta.content))
    hoja = libro.active
    assert hoja.auto_filter.ref == "A1:K2"
    assert hoja["A1"].font.bold
    assert hoja["G2"].value == 6
    assert hoja["K2"].value == "=2+2"
    assert hoja["K2"].data_type == "s"
    libro.close()
    assert cliente.post(ruta, {}).status_code == 405
    cliente.force_authenticate(baker.make(Usuario, rol="ALUMNO"))
    assert cliente.get(ruta).status_code == 403
    assert cliente.get(ruta + "exportar/").status_code == 403


def test_admin_de_movimientos_es_de_solo_lectura():
    vista = admin.site.get_model_admin(MovimientoStock)
    assert not vista.has_add_permission(None)
    assert not vista.has_change_permission(None)
    assert not vista.has_delete_permission(None)


def test_alta_correccion_y_eliminacion_desde_admin(panolero):
    request = SimpleNamespace(user=panolero)
    tipo_admin = admin.site.get_model_admin(TipoEquipo)
    unidad_admin = admin.site.get_model_admin(Unidad)
    granel = TipoEquipo(nombre="Cable", tipo_seguimiento="GRANEL", stock_granel=10)
    tipo_admin.save_model(request, granel, None, change=False)
    granel.stock_granel = 2
    tipo_admin.save_model(request, granel, None, change=True)
    assert list(granel.movimientos.order_by("pk").values_list("tipo", "variacion")) == [
        (Movimiento.ALTA_MANUAL, 10),
        (Movimiento.AJUSTE, -8),
    ]
    _cuadra(granel)

    serie = baker.make(TipoEquipo)
    unidad = Unidad(tipo_equipo=serie, codigo_activo="U-1")
    unidad_admin.save_model(request, unidad, None, change=False)
    unidad_admin.delete_queryset(request, Unidad.objects.filter(pk=unidad.pk))
    assert list(serie.movimientos.order_by("pk").values_list("tipo", "variacion")) == [
        (Movimiento.ALTA_MANUAL, 1),
        (Movimiento.AJUSTE, -1),
    ]
    _cuadra(serie)
