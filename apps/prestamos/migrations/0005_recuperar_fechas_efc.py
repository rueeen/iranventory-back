from django.db import migrations
from django.db.models import OuterRef, Subquery


def recuperar_fechas(apps, schema_editor):
    alias = schema_editor.connection.alias
    prestamos = apps.get_model("prestamos", "Prestamo").objects.using(alias)
    historial = apps.get_model("prestamos", "HistoricalPrestamo").objects.using(alias)
    for estado, campo in (("ENTREGADA", "fecha_entrega"), ("CERRADA", "fecha_recepcion")):
        primera_fecha = (
            historial.filter(id=OuterRef("pk"), estado=estado)
            .order_by("history_date", "history_id")
            .values("history_date")[:1]
        )
        prestamos.filter(**{f"{campo}__isnull": True}).update(
            **{campo: Subquery(primera_fecha)}
        )


class Migration(migrations.Migration):
    dependencies = [("prestamos", "0004_campos_solicitud_efc")]
    operations = [migrations.RunPython(recuperar_fechas, migrations.RunPython.noop)]
