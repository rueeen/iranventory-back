from django.db import models


class Notificacion(models.Model):
    class Tipo(models.TextChoices):
        SOLICITUD_NUEVA = "SOLICITUD_NUEVA", "Nueva solicitud de préstamo"
        PRESTAMO_APROBADO = "PRESTAMO_APROBADO", "Préstamo aprobado"
        PRESTAMO_RECHAZADO = "PRESTAMO_RECHAZADO", "Préstamo rechazado"
        PRESTAMO_LISTO = "PRESTAMO_LISTO", "Préstamo listo para retirar"
        PRESTAMO_CANCELADO = "PRESTAMO_CANCELADO", "Préstamo cancelado"
        PRESTAMO_CERRADO = "PRESTAMO_CERRADO", "Préstamo cerrado"
        PRESTAMO_ATRASADO = "PRESTAMO_ATRASADO", "Préstamo atrasado"
        MANTENCION_VENCIDA = "MANTENCION_VENCIDA", "Mantención vencida"
        STOCK_BAJO = "STOCK_BAJO", "Stock bajo"
        OC_EN_REVISION = "OC_EN_REVISION", "Orden de compra en revisión"
        OC_RESUELTA = "OC_RESUELTA", "Orden de compra aceptada/rechazada"

    usuario = models.ForeignKey(
        "cuentas.Usuario", on_delete=models.CASCADE, related_name="notificaciones"
    )
    tipo = models.CharField(max_length=30, choices=Tipo.choices)
    titulo = models.CharField(max_length=120)
    mensaje = models.CharField(max_length=300, blank=True)
    url = models.CharField(max_length=200, blank=True)
    clave = models.CharField(max_length=120, blank=True)
    leida = models.BooleanField(default=False, db_index=True)
    fecha = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-fecha", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "clave"],
                condition=~models.Q(clave=""),
                name="notificacion_unica_por_clave",
            )
        ]


class ClaveNotificacionEliminada(models.Model):
    """Conserva la deduplicación de avisos periódicos después de la limpieza."""

    usuario = models.ForeignKey("cuentas.Usuario", on_delete=models.CASCADE)
    clave = models.CharField(max_length=120)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["usuario", "clave"], name="clave_aviso_eliminado_unica"
            )
        ]
