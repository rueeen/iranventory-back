import pytest
from model_bakery import baker
from rest_framework.test import APIClient

from apps.cuentas.models import Usuario

pytestmark = pytest.mark.django_db


@pytest.fixture
def cliente_alumno():
    cliente = APIClient()
    cliente.force_authenticate(baker.make(Usuario, rol=Usuario.Rol.ALUMNO))
    return cliente


def test_lista_solo_docentes_activos_con_datos_minimos(cliente_alumno):
    maria = baker.make(
        Usuario, rol=Usuario.Rol.DOCENTE, first_name="María", last_name="Rojas"
    )
    ana = baker.make(
        Usuario, rol=Usuario.Rol.DOCENTE, first_name="Ana", last_name="Soto"
    )
    sin_nombre = baker.make(
        Usuario,
        rol=Usuario.Rol.DOCENTE,
        first_name="",
        last_name="",
        username="docente",
    )
    baker.make(Usuario, rol=Usuario.Rol.DOCENTE, is_active=False)
    for rol in (Usuario.Rol.PANOLERO, Usuario.Rol.DIRECTOR):
        baker.make(Usuario, rol=rol)

    respuesta = cliente_alumno.get("/api/docentes/")

    assert respuesta.status_code == 200
    assert respuesta.data["count"] == 3
    assert respuesta.data["results"] == [
        {"id": sin_nombre.pk, "nombre": "docente"},
        {"id": ana.pk, "nombre": "Ana Soto"},
        {"id": maria.pk, "nombre": "María Rojas"},
    ]


@pytest.mark.parametrize(
    ("busqueda", "coincide"),
    [
        ("roj", True),
        ("maria_doc", True),
        ("12345678-5", False),
        ("privado@example.com", False),
    ],
)
def test_busqueda_de_docentes(cliente_alumno, busqueda, coincide):
    maria = baker.make(
        Usuario,
        rol=Usuario.Rol.DOCENTE,
        first_name="María",
        last_name="Rojas",
        username="maria_doc",
        rut="12345678-5",
        email="privado@example.com",
    )
    respuesta = cliente_alumno.get("/api/docentes/", {"search": busqueda})

    assert respuesta.status_code == 200
    esperados = [{"id": maria.pk, "nombre": "María Rojas"}] if coincide else []
    assert respuesta.data["results"] == esperados


def test_busqueda_docentes_requiere_autenticacion():
    assert APIClient().get("/api/docentes/").status_code == 401


def test_alumno_sigue_sin_acceso_a_usuarios(cliente_alumno):
    assert cliente_alumno.get("/api/usuarios/").status_code == 403
