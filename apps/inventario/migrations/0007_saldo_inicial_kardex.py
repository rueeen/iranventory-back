from itertools import islice

from django.db import migrations
from django.db.models import Count, Q


def crear_saldos(apps, schema_editor):
    alias = schema_editor.connection.alias
    TipoEquipo = apps.get_model("catalogo", "TipoEquipo")
    MovimientoStock = apps.get_model("inventario", "MovimientoStock")
    tipos = TipoEquipo.objects.using(alias).order_by("pk").annotate(
        total=Count("unidades", filter=~Q(unidades__situacion="BAJA")),
        disponible=Count(
            "unidades",
            filter=Q(
                unidades__situacion="DISPONIBLE",
                unidades__estado="BUENO",
                unidades__requiere_revision=False,
            ),
        ),
    )

    def movimientos():
        for tipo in tipos.iterator(chunk_size=500):
            total = tipo.stock_granel if tipo.tipo_seguimiento == "GRANEL" else tipo.total
            disponible = (
                tipo.stock_granel if tipo.tipo_seguimiento == "GRANEL" else tipo.disponible
            )
            yield MovimientoStock(
                tipo_equipo_id=tipo.pk,
                tipo="SALDO_INICIAL",
                cantidad=max(total, 1),
                variacion=disponible,
                saldo_disponible=disponible,
                saldo_total=total,
                observacion="Saldo al iniciar el kardex",
            )

    saldos = movimientos()
    while lote := list(islice(saldos, 500)):
        MovimientoStock.objects.using(alias).bulk_create(lote)


def quitar_saldos(apps, schema_editor):
    MovimientoStock = apps.get_model("inventario", "MovimientoStock")
    MovimientoStock.objects.using(schema_editor.connection.alias).filter(
        tipo="SALDO_INICIAL"
    ).delete()


class Migration(migrations.Migration):
    dependencies = [("inventario", "0006_movimiento_stock")]
    operations = [migrations.RunPython(crear_saldos, quitar_saldos)]
