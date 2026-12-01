from django.contrib import admin
from django.db import transaction
from simple_history.admin import SimpleHistoryAdmin

from .kardex import auditar_unidad, bloquear_tipos, eliminar_unidad
from .models import MovimientoStock, Unidad


@admin.register(Unidad)
class UnidadAdmin(SimpleHistoryAdmin):
    list_display = (
        "tipo_equipo",
        "codigo_activo",
        "codigo_peoplesoft",
        "marca",
        "modelo",
        "numero_serie",
        "codigo_proyecto",
        "periodo_calibracion",
        "estado",
        "situacion",
        "ubicacion",
        "requiere_revision",
    )
    list_filter = ("estado", "situacion", "requiere_revision", "ubicacion")
    search_fields = (
        "codigo_activo",
        "codigo_peoplesoft",
        "numero_serie",
        "marca",
        "modelo",
        "tipo_equipo__nombre",
    )

    def save_model(self, request, obj, form, change):
        with auditar_unidad(
            obj.tipo_equipo_id,
            request.user,
            unidad_id=obj.pk if change else None,
        ) as cambio:
            super().save_model(request, obj, form, change)
            cambio.unidad = obj

    def delete_model(self, request, obj):
        eliminar_unidad(obj.pk, request.user)

    @transaction.atomic
    def delete_queryset(self, request, queryset):
        unidades = list(
            Unidad.objects.select_for_update()
            .filter(pk__in=queryset.values("pk"))
            .order_by("pk")
            .values_list("pk", "tipo_equipo_id")
        )
        bloquear_tipos(tipo_id for _, tipo_id in unidades)
        for pk, _ in unidades:
            eliminar_unidad(pk, request.user)


@admin.register(MovimientoStock)
class MovimientoStockAdmin(admin.ModelAdmin):
    list_display = ("fecha", "tipo", "tipo_equipo", "cantidad", "variacion")
    list_filter = ("tipo",)
    list_select_related = ("tipo_equipo",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
