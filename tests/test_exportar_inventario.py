from copy import copy
from io import BytesIO

import pytest
from django.urls import reverse
from django.utils import timezone
from model_bakery import baker
from openpyxl import load_workbook
from rest_framework.test import APIClient

from apps.catalogo.models import Asignatura, Carrera, Categoria, TipoEquipo, Ubicacion
from apps.cuentas.models import Usuario
from apps.documentos.plantillas import ruta_plantilla
from apps.inventario.exportacion_oficial import exportar_inventario_oficial
from apps.inventario.models import Unidad

pytestmark = pytest.mark.django_db
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_exportacion_respeta_plantilla_y_datos(settings):
    settings.INVENTARIO_AREA = "Área de prueba"
    settings.INVENTARIO_SEDE = "Sede de prueba"
    sala = baker.make(Ubicacion, nombre="Laboratorio")
    equipo = baker.make(
        TipoEquipo, nombre="Osciloscopio", cantidad_necesaria=4, valor_uf="12.50"
    )
    equipo.carreras.add(baker.make(Carrera, nombre="Automatización"))
    equipo.asignaturas.add(baker.make(Asignatura, codigo="E01", nombre="Electrónica"))
    baker.make(Unidad, tipo_equipo=equipo, codigo_activo="180000000001", ubicacion=sala)
    baker.make(
        Unidad,
        tipo_equipo=equipo,
        codigo_activo="00002",
        estado=Unidad.Estado.REPARABLE,
        ubicacion=sala,
    )
    baker.make(
        Unidad,
        tipo_equipo=equipo,
        codigo_activo="BAJA",
        situacion=Unidad.Situacion.BAJA,
    )
    baker.make(
        TipoEquipo,
        nombre="Cable",
        tipo_seguimiento=TipoEquipo.TipoSeguimiento.GRANEL,
        ubicacion_default=sala,
        stock_granel=15,
        especificacion="=Texto literal",
    )
    original = load_workbook(ruta_plantilla("inventario_laboratorio.xlsx"))
    libro = load_workbook(BytesIO(exportar_inventario_oficial()))
    assert libro.sheetnames == original.sheetnames
    portada = libro["Portada"]
    assert [portada[c].value for c in ("E5", "E7", "E9")] == [
        "Área de prueba",
        "Sede de prueba",
        "Todos los laboratorios/talleres",
    ]
    for fila in portada["K1:M2"]:
        for celda in fila:
            assert celda.value == original["Portada"][celda.coordinate].value
    equipos = libro["Equipos"]
    assert [c.value for c in equipos[6][:14]] == [
        "00002\n180000000001",
        "Osciloscopio",
        None,
        "Automatización",
        "E01 - Electrónica",
        "Laboratorio",
        2,
        4,
        "=MAX(H6-G6,0)",
        1,
        1,
        0,
        12.5,
        "=G6*M6",
    ]
    assert equipos["A6"].data_type == "s"
    assert equipos["I6"].data_type == equipos["N6"].data_type == "f"
    assert equipos["M6"].number_format == equipos["N6"].number_format == "0.00"
    assert equipos["B7"].value is None
    insumos = libro["Insumos"]
    assert [c.value for c in insumos[6][:4]] == [
        "Cable",
        "=Texto literal",
        "Laboratorio",
        15,
    ]
    assert insumos["B6"].data_type == "s"


def test_filtra_por_ubicacion_y_categoria():
    sala = baker.make(Ubicacion, nombre="Sala de prueba")
    otra = baker.make(Ubicacion)
    categoria = baker.make(Categoria)
    tipo = baker.make(TipoEquipo, nombre="Incluido", categoria=categoria)
    baker.make(Unidad, tipo_equipo=tipo, ubicacion=sala, codigo_activo="LOCAL")
    baker.make(Unidad, tipo_equipo=tipo, ubicacion=otra, codigo_activo="OTRA")
    excluido = baker.make(TipoEquipo, nombre="De baja", categoria=categoria)
    baker.make(
        Unidad, tipo_equipo=excluido, ubicacion=sala, situacion=Unidad.Situacion.BAJA
    )
    baker.make(Unidad, ubicacion=sala)
    for lugar, nombre in [(sala, "Insumo local"), (otra, "Insumo externo")]:
        baker.make(
            TipoEquipo,
            nombre=nombre,
            categoria=categoria,
            tipo_seguimiento=TipoEquipo.TipoSeguimiento.GRANEL,
            ubicacion_default=lugar,
        )

    libro = load_workbook(BytesIO(exportar_inventario_oficial(sala, categoria.pk)))
    assert libro["Portada"]["E9"].value == sala.nombre
    assert libro["Equipos"]["B6"].value == "Incluido"
    assert libro["Equipos"]["A6"].value == "LOCAL"
    assert libro["Equipos"]["B7"].value is None
    assert libro["Insumos"]["A6"].value == "Insumo local"
    assert libro["Insumos"]["A7"].value is None


def test_extiende_estilo_y_area_de_impresion():
    baker.make(TipoEquipo, nombre="Equipo", _quantity=36)
    libro = load_workbook(BytesIO(exportar_inventario_oficial()))
    equipos = libro["Equipos"]
    assert equipos["B41"].value == "Equipo"
    assert copy(equipos["B41"].border) == copy(equipos["B6"].border)
    assert equipos["B41"].alignment.wrap_text
    assert equipos["B41"].alignment.vertical == "center"
    assert equipos.print_area == "'Equipos'!$A$1:$O$41"
    assert equipos.print_title_rows == "$4:$5"
    assert equipos.page_setup.orientation == "landscape"
    assert equipos.page_setup.fitToWidth == 1


@pytest.mark.parametrize(
    ("rol", "estado"),
    [("ALUMNO", 403), ("DOCENTE", 403), ("PANOLERO", 200), ("DIRECTOR", 200)],
)
def test_permisos_y_descarga(rol, estado):
    cliente = APIClient()
    cliente.force_authenticate(baker.make(Usuario, rol=rol))
    respuesta = cliente.get(reverse("tipo-equipo-exportar-inventario"))
    assert respuesta.status_code == estado
    if estado == 200:
        assert respuesta["Content-Type"] == XLSX
        assert respuesta["Content-Disposition"] == (
            f'attachment; filename="Inventario_Laboratorio_General_'
            f'{timezone.localdate().isoformat()}.xlsx"'
        )
        assert load_workbook(BytesIO(respuesta.content))["Equipos"]["B6"].value is None


@pytest.mark.parametrize("ubicacion", ["9999", "invalida"])
def test_ubicacion_no_encontrada(ubicacion):
    cliente = APIClient()
    cliente.force_authenticate(baker.make(Usuario, rol="PANOLERO"))
    respuesta = cliente.get(
        reverse("tipo-equipo-exportar-inventario"), {"ubicacion": ubicacion}
    )
    assert respuesta.status_code == 400
    assert respuesta.json() == {"detail": "Ubicación no encontrada."}
