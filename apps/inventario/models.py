from django.db import models
from simple_history.models import HistoricalRecords

from apps.catalogo.models import TipoEquipo, Ubicacion


class Unidad(models.Model):
    class Estado(models.TextChoices):
        BUENO = "BUENO", "Bueno"
        REPARABLE = "REPARABLE", "Reparable"
        MALO = "MALO", "Malo"

    class Situacion(models.TextChoices):
        DISPONIBLE = "DISPONIBLE", "Disponible"
        RESERVADA = "RESERVADA", "Reservada"
        PRESTADA = "PRESTADA", "Prestada"
        REPARACION = "REPARACION", "En reparación"
        BAJA = "BAJA", "De baja"

    tipo_equipo = models.ForeignKey(
        TipoEquipo,
        on_delete=models.CASCADE,
        related_name="unidades",
    )
    codigo_activo = models.CharField(max_length=40, unique=True, null=True, blank=True)
    codigo_peoplesoft = models.CharField(
        max_length=20, unique=True, null=True, blank=True
    )
    marca = models.CharField(max_length=80, blank=True)
    modelo = models.CharField(max_length=120, blank=True)
    numero_serie = models.CharField(max_length=120, blank=True)
    codigo_proyecto = models.CharField(max_length=80, blank=True)
    periodo_calibracion = models.CharField(max_length=80, blank=True)
    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.BUENO,
    )
    situacion = models.CharField(
        max_length=12,
        choices=Situacion.choices,
        default=Situacion.DISPONIBLE,
    )
    ubicacion = models.ForeignKey(
        Ubicacion,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="unidades",
    )
    requiere_revision = models.BooleanField(default=False)
    history = HistoricalRecords(
        verbose_name="historical unidad",
        verbose_name_plural="historical unidades",
    )

    class Meta:
        verbose_name = "unidad"
        verbose_name_plural = "unidades"
        ordering = ["tipo_equipo__nombre", "codigo_activo", "id"]

    def __str__(self) -> str:
        if self.codigo_activo:
            return f"{self.tipo_equipo} - {self.codigo_activo}"
        return f"{self.tipo_equipo} - unidad {self.pk}"

    def save(self, *args, **kwargs):
        self.codigo_activo = (self.codigo_activo or "").strip() or None
        self.codigo_peoplesoft = (self.codigo_peoplesoft or "").strip() or None
        return super().save(*args, **kwargs)


class MovimientoStock(models.Model):
    class Tipo(models.TextChoices):
        SALDO_INICIAL = "SALDO_INICIAL", "Saldo inicial"
        ENTRADA_COMPRA = "ENTRADA_COMPRA", "Entrada por compra"
        ALTA_MANUAL = "ALTA_MANUAL", "Alta manual"
        IMPORTACION = "IMPORTACION", "Importación"
        RESERVA_PRESTAMO = "RESERVA_PRESTAMO", "Reserva para préstamo"
        LIBERACION_RESERVA = "LIBERACION_RESERVA", "Liberación de reserva"
        ENTREGA_PRESTAMO = "ENTREGA_PRESTAMO", "Entrega de préstamo"
        DEVOLUCION_PRESTAMO = "DEVOLUCION_PRESTAMO", "Devolución de préstamo"
        PERDIDA_PRESTAMO = "PERDIDA_PRESTAMO", "No devuelto en préstamo"
        ENVIO_MANTENCION = "ENVIO_MANTENCION", "Envío a mantención"
        RETORNO_MANTENCION = "RETORNO_MANTENCION", "Retorno de mantención"
        BAJA = "BAJA", "Baja"
        AJUSTE = "AJUSTE", "Ajuste manual"

    fecha = models.DateTimeField(auto_now_add=True, db_index=True)
    tipo = models.CharField(max_length=30, choices=Tipo.choices)
    tipo_equipo = models.ForeignKey(
        "catalogo.TipoEquipo", on_delete=models.PROTECT, related_name="movimientos"
    )
    unidad = models.ForeignKey(
        "inventario.Unidad",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="movimientos",
    )
    cantidad = models.PositiveIntegerField()
    variacion = models.IntegerField()
    saldo_disponible = models.IntegerField()
    saldo_total = models.IntegerField()
    usuario = models.ForeignKey(
        "cuentas.Usuario",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="movimientos_stock",
    )
    prestamo = models.ForeignKey(
        "prestamos.Prestamo",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="movimientos_stock",
    )
    orden_compra = models.ForeignKey(
        "compras.OrdenCompra",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="movimientos_stock",
    )
    registro_mantencion = models.ForeignKey(
        "mantencion.RegistroMantencion",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="movimientos_stock",
    )
    observacion = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["-fecha", "-id"]
        indexes = [models.Index(fields=["tipo_equipo", "-fecha"])]
        constraints = [
            models.CheckConstraint(
                condition=models.Q(cantidad__gt=0), name="movimiento_cantidad_positiva"
            )
        ]
