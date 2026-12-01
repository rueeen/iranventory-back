"""Regenera el formulario EFC de Préstamos."""

from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt

PLANTILLAS = Path(__file__).resolve().parents[1] / "apps/documentos/plantillas"
ANCHO = 6.14


def tabla(doc, anchos, filas=1):
    # Un párrafo separa las cuadrículas de tablas adyacentes en Word y LibreOffice.
    if len(doc.tables) and doc._body._body[-2].tag == qn("w:tbl"):
        espacio(doc, puntos=1)
    resultado = doc.add_table(rows=filas, cols=len(anchos))
    resultado.autofit = False
    resultado.alignment = WD_TABLE_ALIGNMENT.CENTER
    for columna, ancho in zip(resultado.columns, anchos, strict=True):
        columna.width = Inches(ancho)
    for fila in resultado.rows:
        fila._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
        for celda, ancho in zip(fila.cells, anchos, strict=True):
            celda.width = Inches(ancho)
            celda.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
    return resultado


def decorar(celda, *, bordes=(), gris=False):
    propiedades = celda._tc.get_or_add_tcPr()
    if bordes:
        contorno = OxmlElement("w:tcBorders")
        for lado in bordes:
            borde = OxmlElement(f"w:{lado}")
            borde.set(qn("w:val"), "single")
            borde.set(qn("w:sz"), "4")
            contorno.append(borde)
        propiedades.append(contorno)
    if gris:
        fondo = OxmlElement("w:shd")
        fondo.set(qn("w:fill"), "D9D9D9")
        propiedades.append(fondo)


def texto(celda, valor, *, negrita=False, centrado=False, recuadro=False):
    parrafo = celda.paragraphs[0]
    if centrado:
        parrafo.alignment = WD_ALIGN_PARAGRAPH.CENTER
    parrafo.add_run(valor).bold = negrita
    if recuadro:
        decorar(celda, bordes=("top", "left", "bottom", "right"))


def campos(doc, anchos, *pares):
    celdas = tabla(doc, anchos).rows[0].cells
    for indice, (etiqueta, marcador) in enumerate(pares):
        texto(celdas[2 * indice], etiqueta, negrita=True)
        texto(celdas[2 * indice + 1], "{{" + marcador + "}}", recuadro=True)


def espacio(doc, puntos=4):
    p = doc.add_paragraph()
    p.paragraph_format.line_spacing = Pt(puntos)


def construir_plantilla(destino=PLANTILLAS / "solicitud_materiales.docx"):
    doc = Document()
    seccion = doc.sections[0]
    seccion.page_width, seccion.page_height = Inches(8.5), Inches(11)
    seccion.left_margin = seccion.right_margin = Inches(1.18)
    seccion.top_margin = seccion.bottom_margin = Inches(0.98)
    seccion.header_distance = Inches(0.35)
    estilo = doc.styles["Normal"]
    estilo.font.name = "Arial"
    estilo.font.size = Pt(10)
    estilo.paragraph_format.space_after = Pt(0)
    estilo.paragraph_format.line_spacing = Pt(12)
    cabecera = seccion.header.paragraphs[0]
    cabecera.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    cabecera.add_run().add_picture(
        str(PLANTILLAS / "recursos/logo_inacap.png"), width=Inches(1.35)
    )

    campos(doc, [5.12, 1.02], ("SOLICITUD INSTRUMENTACIÓN E INSUMOS   Nº", "numero"))
    espacio(doc)
    anchos = [1.00, 3.20, 0.73, 1.21]
    campos(doc, anchos, ("DOCENTE :", "docente"), ("FECHA:", "fecha"))
    campos(doc, anchos, ("ALUMNO :", "alumno"), ("HORA :", "hora"))
    campos(doc, [1.30, 4.84], ("ASIGNATURA :", "asignatura"))
    campos(
        doc,
        [4.00, 2.14],
        ("FECHA Y HORA EN QUE SE REALIZARÁ LA CLASE:", "fecha_clase"),
    )
    campos(doc, [2.32, 1.1], ("Nº DE GRUPOS DE TRABAJO:", "numero_grupos"))
    espacio(doc)

    materiales = tabla(doc, [ANCHO * p for p in (0.48, 0.19, 0.17, 0.16)], 18)
    materiales.style = "Table Grid"
    materiales.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
    for celda, nombre in zip(
        materiales.rows[0].cells,
        ("DESCRIPCIÓN", "CANT", "RECIBIDO", "ENTREGA"),
        strict=True,
    ):
        texto(celda, nombre, negrita=True, centrado=True)
        decorar(celda, gris=True)
    for indice, fila in enumerate(materiales.rows[1:]):
        for columna, celda in enumerate(fila.cells):
            valor = "{{fila_material}}" if indice == columna == 0 else ""
            texto(celda, valor, centrado=columna > 0)

    espacio(doc)
    titulos = tabla(doc, [3.07, 3.07]).rows[0].cells
    for celda, titulo in zip(titulos, ("ENTREGA", "RECEPCIÓN"), strict=True):
        texto(celda, titulo, negrita=True, centrado=True)
    anchos = [1.16, 1.91, 1.16, 1.91]
    campos(
        doc,
        anchos,
        ("Recibido por", "entrega_recibido_por"),
        ("Entregado por", "recepcion_entregado_por"),
    )
    campos(
        doc,
        anchos,
        ("RUT", "entrega_rut"),
        ("Recibido por", "recepcion_recibido_por"),
    )
    campos(
        doc,
        anchos,
        ("Entregado por", "entrega_entregado_por"),
        ("Fecha y hora", "recepcion_fecha"),
    )
    celdas = tabla(doc, anchos).rows[0].cells
    texto(celdas[0], "Fecha y hora", negrita=True)
    texto(celdas[1], "{{entrega_fecha}}", recuadro=True)
    espacio(doc)

    for indice in range(3):
        etiqueta, valor = tabla(doc, [0.51, 5.63]).rows[0].cells
        if indice == 0:
            texto(etiqueta, "Obs.", negrita=True)
            texto(valor, "{{obs}}")
        decorar(valor, bordes=("bottom",))

    espacio(doc)
    firmas = tabla(doc, [2.55, 1.04, 2.55], filas=2)
    firma_solicitante, _, firma_encargado = firmas.rows[0].cells
    texto(firma_encargado, "{{firma_encargado}}", centrado=True)
    for celda in (firma_solicitante, firma_encargado):
        decorar(celda, bordes=("bottom",))
    primero, _, segundo = firmas.rows[1].cells
    texto(primero, "Firma Solicitante", negrita=True, centrado=True)
    texto(segundo, "Firma Encargado", negrita=True, centrado=True)
    espacio(doc)
    campos(doc, [2.65, 3.49], ("{{aprobado_etiqueta}}", "aprobado_nombre"))
    doc.save(destino)


if __name__ == "__main__":
    construir_plantilla()
