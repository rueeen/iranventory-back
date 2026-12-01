from apps.inventario.models import Unidad


def campos_ficha_faltantes(unidad: Unidad) -> list[str]:
    faltantes = [
        campo
        for campo in ("marca", "modelo", "numero_serie")
        if not getattr(unidad, campo).strip()
    ]
    if unidad.ubicacion_id is None:
        faltantes.append("ubicacion")
    return faltantes
