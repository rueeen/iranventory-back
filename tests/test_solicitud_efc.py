import re
from importlib import import_module
from io import BytesIO
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.db import connection
from django.utils import timezone
from docx import Document
from model_bakery import baker
from rest_framework.test import APIClient

from apps.catalogo.models import Asignatura, TipoEquipo
from apps.cuentas.models import Usuario
from apps.documentos.pdf import PdfNoDisponible
from apps.inventario.models import Unidad
from apps.prestamos.models import DetallePrestamo, Prestamo
from apps.prestamos.services import cerrar_prestamo, entregar_prestamo
from apps.prestamos.solicitud_docx import generar_solicitud_docx
from scripts.construir_plantilla_solicitud import construir_plantilla

pytestmark = pytest.mark.django_db
MARCADORES = {
    "numero",
    "docente",
    "alumno",
    "fecha",
    "hora",
    "asignatura",
    "fecha_clase",
    "numero_grupos",
    "fila_material",
    "entrega_recibido_por",
    "entrega_rut",
    "entrega_entregado_por",
    "entrega_fecha",
    "recepcion_entregado_por",
    "recepcion_recibido_por",
    "recepcion_fecha",
    "obs",
    "firma_encargado",
    "aprobado_etiqueta",
    "aprobado_nombre",
}


@pytest.fixture
def prestamo():
    return baker.make(
        Prestamo,
        solicitante=baker.make(
            Usuario, rol="ALUMNO", first_name="Ana", last_name="Rojas", rut="12345678-5"
        ),
        docente_responsable=baker.make(
            Usuario, rol="DOCENTE", first_name="María", last_name="Soto"
        ),
        asignatura=baker.make(Asignatura, codigo="ELE01", nombre="Electrónica"),
        numero_grupos=3,
    )


def _documento(prestamo):
    return Document(BytesIO(generar_solicitud_docx(prestamo)))


def _texto(doc):
    return "\n".join(
        celda.text
        for tabla in doc.tables
        for fila in tabla.rows
        for celda in fila.cells
    )


def _filas_materiales(doc):
    for tabla in doc.tables:
        if tabla.cell(0, 0).text == "DESCRIPCIÓN":
            return [[celda.text for celda in fila.cells] for fila in tabla.rows[1:]]
    pytest.fail("No se encontró la tabla de materiales")


def _insumo(prestamo, nombre="Cable", **campos):
    tipo = baker.make(TipoEquipo, tipo_seguimiento="GRANEL", nombre=nombre)
    return baker.make(DetallePrestamo, prestamo=prestamo, tipo_equipo=tipo, **campos)


def test_script_genera_plantilla_con_marcadores(tmp_path):
    ruta = tmp_path / "plantilla.docx"
    construir_plantilla(ruta)
    doc = Document(ruta)
    assert set(re.findall(r"\{\{(\w+)\}\}", _texto(doc))) == MARCADORES
    assert len(_filas_materiales(doc)) == 17


def test_documento_cerrado_agrupa_series(prestamo):
    panolero = baker.make(Usuario, rol="PANOLERO", username="encargado")
    prestamo.estado = "CERRADA"
    prestamo.aprobado_por = prestamo.entregado_por = prestamo.cerrado_por = panolero
    prestamo.fecha_entrega = prestamo.fecha_recepcion = timezone.now()
    tipo = baker.make(TipoEquipo, nombre="Arduino UNO R3")
    for codigo in ("UTC-1000", "UTC-1001"):
        unidad = baker.make(Unidad, tipo_equipo=tipo, codigo_activo=codigo)
        baker.make(
            DetallePrestamo,
            prestamo=prestamo,
            tipo_equipo=tipo,
            unidad=unidad,
            cantidad_devuelta=1,
        )
    _insumo(prestamo, cantidad=5, cantidad_devuelta=4)

    doc = _documento(prestamo)
    texto = _texto(doc)
    assert "{{" not in texto
    for esperado in (
        f"{prestamo.pk:06d}",
        "Ana Rojas",
        "María Soto",
        "12345678-5",
        "ELE01 - Electrónica",
        "encargado",
        "Aprobado Encargado de Pañol",
    ):
        assert esperado in texto
    assert _filas_materiales(doc)[:3] == [
        ["Arduino UNO R3 (UTC-1000 a UTC-1001)", "2", "2", "2"],
        ["Cable", "5", "4", "5"],
        ["", "", "", ""],
    ]


def test_documento_pendiente_sin_entrega_ni_recepcion(prestamo):
    _insumo(prestamo)
    assert _filas_materiales(_documento(prestamo))[0] == ["Cable", "1", "", ""]


def test_documento_extiende_tabla(prestamo):
    for numero in range(20):
        _insumo(prestamo, nombre=f"Insumo {numero}")
    doc = _documento(prestamo)
    filas = _filas_materiales(doc)
    assert len(filas) == 20
    assert filas[-1] == ["Insumo 19", "1", "", ""]
    assert "{{" not in _texto(doc)


def test_fechas_de_transiciones(prestamo):
    prestamo.estado = "PREPARADA"
    prestamo.save()
    inicio = timezone.now()
    entregar_prestamo(prestamo)
    prestamo.refresh_from_db()
    assert inicio <= prestamo.fecha_entrega <= timezone.now()
    prestamo.estado = "DEVOLUCION"
    prestamo.save()
    cerrar_prestamo(prestamo)
    prestamo.refresh_from_db()
    assert prestamo.fecha_entrega <= prestamo.fecha_recepcion <= timezone.now()


def test_recupera_primeras_fechas_del_historial(prestamo):
    prestamo.estado = "ENTREGADA"
    prestamo.save()
    entrega = prestamo.history.latest().history_date
    prestamo.save()
    prestamo.estado = "CERRADA"
    prestamo.save()
    recepcion = prestamo.history.latest().history_date
    sin_historial = baker.make(Prestamo, estado="CERRADA")
    sin_historial.history.all().delete()

    migracion = import_module("apps.prestamos.migrations.0005_recuperar_fechas_efc")
    migracion.recuperar_fechas(apps, SimpleNamespace(connection=connection))
    prestamo.refresh_from_db()
    sin_historial.refresh_from_db()
    assert (prestamo.fecha_entrega, prestamo.fecha_recepcion) == (entrega, recepcion)
    assert sin_historial.fecha_entrega is sin_historial.fecha_recepcion is None


def test_docente_responsable_debe_tener_rol_docente(prestamo):
    cliente = APIClient()
    cliente.force_authenticate(prestamo.solicitante)
    respuesta = cliente.post(
        "/api/prestamos/", {"docente_responsable_id": prestamo.solicitante_id}
    )
    assert respuesta.status_code == 400
    assert "docente_responsable_id" in respuesta.data
    respuesta = cliente.post(
        "/api/prestamos/",
        {"docente_responsable_id": prestamo.docente_responsable_id, "numero_grupos": 3},
    )
    assert respuesta.status_code == 201, respuesta.data
    assert respuesta.data["docente_responsable"] == "María Soto"
    assert respuesta.data["numero_grupos"] == 3


def test_permisos_de_descarga(prestamo):
    ruta = f"/api/prestamos/{prestamo.pk}/solicitud/"
    cliente = APIClient()
    for usuario in (
        prestamo.solicitante,
        prestamo.docente_responsable,
        baker.make(Usuario, rol="PANOLERO"),
        baker.make(Usuario, rol="DIRECTOR"),
    ):
        cliente.force_authenticate(usuario)
        respuesta = cliente.get(ruta, {"formato": "docx"})
        assert respuesta.status_code == 200
        assert respuesta["Content-Disposition"] == (
            f'attachment; filename="Solicitud_EFC_{prestamo.pk:06d}.docx"'
        )
        assert "{{" not in _texto(Document(BytesIO(respuesta.content)))

    cliente.force_authenticate(baker.make(Usuario, rol="ALUMNO"))
    assert cliente.get(ruta).status_code == 404
    cliente.force_authenticate(prestamo.docente_responsable)
    assert cliente.get(f"/api/prestamos/{prestamo.pk}/").status_code == 404
    assert cliente.get(ruta, {"formato": "xlsx"}).status_code == 400


def test_pdf_no_disponible(prestamo, monkeypatch):
    def no_disponible(_contenido):
        raise PdfNoDisponible

    monkeypatch.setattr("apps.prestamos.views.convertir_a_pdf", no_disponible)
    cliente = APIClient()
    cliente.force_authenticate(prestamo.solicitante)
    respuesta = cliente.get(
        f"/api/prestamos/{prestamo.pk}/solicitud/", {"formato": "pdf"}
    )
    assert respuesta.status_code == 503
    assert respuesta.data["code"] == "pdf_no_disponible"
