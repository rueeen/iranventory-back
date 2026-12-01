import re
from collections import Counter, defaultdict
from copy import copy
from io import BytesIO
from itertools import groupby
from math import ceil

from django.conf import settings
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from apps.catalogo.models import TipoEquipo
from apps.documentos.excel import copiar_estilo_fila
from apps.documentos.plantillas import ruta_plantilla

from .models import Unidad

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILA_MODELO = 6
SUFIJO_NUMERICO = re.compile(r"^(.*?)(\d+)$")


def compactar_codigos(codigos: list[str], *, minimo_rango: int = 3) -> str:
    grupos = defaultdict(list)
    segmentos = []
    for codigo in codigos:
        coincidencia = SUFIJO_NUMERICO.fullmatch(codigo)
        if coincidencia is None:
            segmentos.append((codigo, -1, codigo))
            continue
        prefijo, sufijo = coincidencia.groups()
        grupos[prefijo, len(sufijo)].append((int(sufijo), codigo))

    for (prefijo, _), grupo in grupos.items():
        # Restar el índice mantiene la misma clave mientras los números sean seguidos.
        for _, tramo in groupby(
            enumerate(sorted(grupo)), key=lambda entrada: entrada[1][0] - entrada[0]
        ):
            consecutivos = [codigo for _, codigo in tramo]
            if len(consecutivos) >= minimo_rango:
                inicio, primero = consecutivos[0]
                ultimo = consecutivos[-1][1]
                segmentos.append((prefijo, inicio, f"{primero} a {ultimo}"))
            else:
                segmentos.extend(
                    (prefijo, numero, codigo) for numero, codigo in consecutivos
                )

    return "\n".join(texto for _, _, texto in sorted(segmentos))


def _escribir_fila(hoja, fila, valores, *, altura_maxima=409):
    copiar_estilo_fila(hoja, FILA_MODELO, fila, range(1, len(valores) + 1))
    lineas = 1
    for columna, valor in enumerate(valores, start=1):
        celda = hoja.cell(fila, columna, valor)
        alineacion = copy(celda.alignment)
        alineacion.wrap_text = True
        alineacion.vertical = "center"
        celda.alignment = alineacion
        if isinstance(valor, str):
            celda.data_type = "s"
            ancho = max(1, hoja.column_dimensions[celda.column_letter].width or 1)
            lineas = max(
                lineas,
                sum(max(1, ceil(len(linea) / ancho)) for linea in valor.split("\n")),
            )
    hoja.row_dimensions[fila].height = min(altura_maxima, max(30, 15 * lineas))


def _escribir_equipo(hoja, fila, tipo, unidades):
    estados = Counter(unidad.estado for unidad in unidades)
    lugares = sorted({u.ubicacion.nombre for u in unidades if u.ubicacion_id})
    if tipo.ubicacion_default_id and not lugares:
        lugares = [tipo.ubicacion_default.nombre]

    _escribir_fila(
        hoja,
        fila,
        (
            compactar_codigos([u.codigo_activo for u in unidades if u.codigo_activo]),
            tipo.nombre,
            tipo.especificacion,
            "\n".join(carrera.nombre for carrera in tipo.carreras.all()),
            "\n".join(str(asignatura) for asignatura in tipo.asignaturas.all()),
            "\n".join(lugares),
            len(unidades),
            tipo.cantidad_necesaria,
            None,
            estados[Unidad.Estado.BUENO],
            estados[Unidad.Estado.REPARABLE],
            estados[Unidad.Estado.MALO],
            tipo.valor_uf,
            None,
            tipo.observaciones,
        ),
    )
    hoja[f"I{fila}"] = f"=MAX(H{fila}-G{fila},0)"
    hoja[f"N{fila}"] = f"=G{fila}*M{fila}"
    for columna in ("M", "N"):
        hoja[f"{columna}{fila}"].number_format = "0.00"


def _configurar_impresion(hoja, ultima_fila, columnas):
    hoja.print_area = f"A1:{get_column_letter(columnas)}{ultima_fila}"
    hoja.print_title_rows = "4:5"
    hoja.page_setup.orientation = "landscape"
    hoja.page_setup.fitToWidth = 1
    hoja.page_setup.fitToHeight = 0
    hoja.sheet_properties.pageSetUpPr.fitToPage = True


def exportar_inventario_oficial(ubicacion=None, categoria=None) -> bytes:
    tipos = (
        TipoEquipo.objects.prefetch_related(
            "carreras", "asignaturas", "unidades__ubicacion"
        )
        .select_related("ubicacion_default")
        .order_by("nombre", "pk")
    )
    if categoria is not None:
        tipos = tipos.filter(categoria_id=categoria)

    libro = load_workbook(ruta_plantilla("inventario_laboratorio.xlsx"))
    try:
        portada = libro["Portada"]
        for celda, texto in {
            "E5": settings.INVENTARIO_AREA,
            "E7": settings.INVENTARIO_SEDE,
            "E9": ubicacion.nombre if ubicacion else "Todos los laboratorios/talleres",
        }.items():
            portada[celda] = texto
            portada[celda].data_type = "s"

        equipos, insumos = libro["Equipos"], libro["Insumos"]
        fila_equipo = fila_insumo = FILA_MODELO
        for tipo in tipos:
            if tipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.SERIE:
                unidades = [
                    unidad
                    for unidad in tipo.unidades.all()
                    if unidad.situacion != Unidad.Situacion.BAJA
                    and (ubicacion is None or unidad.ubicacion_id == ubicacion.pk)
                ]
                if ubicacion is None or unidades:
                    _escribir_equipo(equipos, fila_equipo, tipo, unidades)
                    fila_equipo += 1
            elif tipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.GRANEL:
                if ubicacion is not None and tipo.ubicacion_default_id != ubicacion.pk:
                    continue
                _escribir_fila(
                    insumos,
                    fila_insumo,
                    (
                        tipo.nombre,
                        tipo.especificacion,
                        tipo.ubicacion_default.nombre
                        if tipo.ubicacion_default_id
                        else "",
                        tipo.stock_granel,
                        tipo.observaciones,
                    ),
                    altura_maxima=120,
                )
                fila_insumo += 1

        _configurar_impresion(equipos, max(5, fila_equipo - 1), 15)
        _configurar_impresion(insumos, max(5, fila_insumo - 1), 5)
        with BytesIO() as salida:
            libro.save(salida)
            return salida.getvalue()
    finally:
        libro.close()
