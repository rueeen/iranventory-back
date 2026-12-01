from io import BytesIO

from django.utils import timezone
from docx import Document

from apps.catalogo.models import TipoEquipo
from apps.cuentas.models import Usuario
from apps.documentos.plantillas import ruta_plantilla
from apps.documentos.word import agregar_fila_como, escribir_celda
from apps.inventario.exportacion_oficial import compactar_codigos

from .models import Prestamo


def _nombre(usuario):
    return (usuario.get_full_name() or usuario.username) if usuario else ""


def _fecha(valor, formato="%d/%m/%Y %H:%M"):
    return timezone.localtime(valor).strftime(formato) if valor else ""


def _campos(prestamo):
    solicitante = prestamo.solicitante
    nombre = _nombre(solicitante)
    es_alumno = solicitante.rol == Usuario.Rol.ALUMNO
    aprobado = prestamo.aprobado_por
    encargado = _nombre(prestamo.entregado_por)
    return {
        "numero": f"{prestamo.pk:06d}",
        "docente": _nombre(prestamo.docente_responsable) if es_alumno else nombre,
        "alumno": nombre if es_alumno else "",
        "fecha": _fecha(prestamo.fecha_solicitud, "%d/%m/%Y"),
        "hora": _fecha(prestamo.fecha_solicitud, "%H:%M"),
        "asignatura": str(prestamo.asignatura) if prestamo.asignatura else "",
        "fecha_clase": _fecha(prestamo.fecha_requerida),
        "numero_grupos": prestamo.numero_grupos,
        "entrega_recibido_por": nombre,
        "entrega_rut": solicitante.rut,
        "entrega_entregado_por": encargado,
        "entrega_fecha": _fecha(prestamo.fecha_entrega),
        "recepcion_entregado_por": nombre,
        "recepcion_recibido_por": _nombre(prestamo.cerrado_por),
        "recepcion_fecha": _fecha(prestamo.fecha_recepcion),
        "obs": prestamo.observaciones,
        "firma_encargado": encargado,
        "aprobado_etiqueta": (
            "Aprobado Encargado de Pañol"
            if aprobado and aprobado.rol == Usuario.Rol.PANOLERO
            else "Aprobado Director de Carrera"
        ),
        "aprobado_nombre": _nombre(aprobado),
    }


def _materiales(prestamo):
    grupos = {}
    for detalle in prestamo.detalles.all():
        tipo = detalle.tipo_equipo
        es_serie = tipo.tipo_seguimiento == TipoEquipo.TipoSeguimiento.SERIE
        clave = ("serie", tipo.pk) if es_serie else ("granel", detalle.pk)
        nombre, codigos, cantidad, devuelta = grupos.get(clave, (tipo.nombre, [], 0, 0))
        if es_serie and detalle.unidad and detalle.unidad.codigo_activo:
            codigos.append(detalle.unidad.codigo_activo)
        grupos[clave] = (
            nombre,
            codigos,
            cantidad + detalle.cantidad,
            devuelta + detalle.cantidad_devuelta,
        )

    recibidos = prestamo.estado in {Prestamo.Estado.DEVOLUCION, Prestamo.Estado.CERRADA}
    entregados = recibidos or prestamo.estado == Prestamo.Estado.ENTREGADA
    for nombre, codigos, cantidad, devuelta in grupos.values():
        if codigos:
            compactados = compactar_codigos(codigos, minimo_rango=2).replace("\n", ", ")
            nombre = f"{nombre} ({compactados})"
        yield (
            nombre,
            cantidad,
            devuelta if recibidos else "",
            cantidad if entregados else "",
        )


def _rellenar_materiales(tabla, modelo, materiales):
    filas = tabla.rows
    # La fila modelo identifica el comienzo del cuerpo de la tabla.
    inicio = next(i for i, fila in enumerate(filas) if fila._tr is modelo._tr)
    disponibles = filas[inicio:]
    escribir_celda(modelo.cells[0], "")
    for indice, valores in enumerate(materiales):
        fila = (
            disponibles[indice]
            if indice < len(disponibles)
            else agregar_fila_como(tabla, modelo)
        )
        for celda, valor in zip(fila.cells, valores, strict=True):
            escribir_celda(celda, valor)


def generar_solicitud_docx(prestamo: Prestamo) -> bytes:
    doc = Document(ruta_plantilla("solicitud_materiales.docx"))
    campos = {"{{" + clave + "}}": valor for clave, valor in _campos(prestamo).items()}
    for tabla in doc.tables:
        for fila in tabla.rows:
            if fila.cells[0].text == "{{fila_material}}":
                _rellenar_materiales(tabla, fila, _materiales(prestamo))
                break
            for celda in fila.cells:
                if celda.text in campos:
                    escribir_celda(celda, campos[celda.text])
    with BytesIO() as salida:
        doc.save(salida)
        return salida.getvalue()
