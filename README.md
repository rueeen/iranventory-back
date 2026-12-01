# Backend Inventario Taller IRA

Backend Django 5 + Django REST Framework para el sistema de inventario y préstamo
de equipamiento del Taller de Automatización y Robótica.

## Estado actual del proyecto

El backend ya incluye los módulos principales para operar cuentas, catálogo,
inventario, compras y préstamos. El estado documentado anteriormente como
"Fase 2" quedó desactualizado: el código contiene flujo de compras con aceptación
o rechazo de órdenes y un módulo de préstamos con su ciclo de estados.

El frontend React todavía no se toca en este repositorio; esta documentación
refleja únicamente el estado actual del backend.

## Apps existentes

- `cuentas`
- `catalogo`
- `inventario`
- `compras`
- `prestamos`

## Flujo de compras

El flujo de una orden de compra es:

```text
BORRADOR -> EN_REVISION -> ACEPTADA / RECHAZADA
```

Pendiente: no asumir funcionalidades fuera de este flujo si no están presentes
en el código o en sus pruebas.

## Flujo de préstamos

El flujo principal de un préstamo es:

```text
SOLICITADA -> APROBADA -> PREPARADA -> ENTREGADA -> DEVOLUCION -> CERRADA
```

Un préstamo está atrasado solo si está `ENTREGADA`, tiene fecha de devolución
comprometida y esa fecha ya pasó. Los días de atraso se calculan por calendario
en `America/Santiago`, con mínimo uno. El filtro `?atrasado=true` lista los
atrasados y `GET /api/prestamos/resumen-atrasos/` entrega sus conteos y el más
antiguo, respetando la visibilidad por usuario.

También existe una rama de rechazo:

```text
SOLICITADA -> RECHAZADA
```

Pendiente: cualquier ampliación del flujo o integración no presente en el backend
actual debe documentarse e implementarse por separado.

## Desarrollo local

1. Crear entorno virtual e instalar dependencias:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Crear `.env` desde el ejemplo (usa SQLite por defecto, sin configurar BD):

   ```bash
   cp .env.example .env
   ```

3. Aplicar migraciones y levantar servidor:

   ```bash
   python manage.py migrate
   python manage.py runserver
   ```

4. Ejecutar checks de desarrollo:

   ```bash
   pytest
   ruff check .
   python manage.py makemigrations --check --dry-run
   ```

## Solicitud de Instrumentación e Insumos (EFC)

`GET /api/prestamos/{id}/solicitud/?formato=docx|pdf` descarga la solicitud
oficial. El formato predeterminado es Word. Pueden descargarla el solicitante,
su docente responsable, PAÑOLERO y DIRECTOR. Si LibreOffice no está disponible,
la descarga PDF responde 503 con `code: "pdf_no_disponible"`.

Al crear o editar un préstamo se pueden enviar `numero_grupos` y
`docente_responsable_id` (ID de un usuario con rol DOCENTE). Ambos son
opcionales. La respuesta incluye el nombre del `docente_responsable` y las
fechas de solo lectura `fecha_entrega` y `fecha_recepcion`, que se registran
al entregar y cerrar el préstamo. En préstamos anteriores, las fechas se
recuperan del historial cuando está disponible.

Para elegir un docente responsable, cualquier usuario autenticado puede usar
`GET /api/docentes/?search=roj`. La búsqueda considera nombre, apellido y
nombre de usuario. Devuelve docentes activos en `results`, con la paginación
estándar y únicamente los campos `id` y `nombre`.

Para regenerar la plantilla Word desde la raíz del repositorio, ejecutar
`python scripts/construir_plantilla_solicitud.py` con las dependencias instaladas.

## Notificaciones y contadores

- `GET /api/notificaciones/`: bandeja propia, paginada. Admite `?leida=false`.
- `POST /api/notificaciones/{id}/marcar-leida/`: marca una notificación propia
  como leída y responde 204.
- `POST /api/notificaciones/marcar-todas-leidas/`: devuelve `{"actualizadas": n}`.
- `GET /api/notificaciones/resumen/`: devuelve `no_leidas` y los contadores
  del menú. ALUMNO y DOCENTE solo ven atrasos de préstamos propios, y DOCENTE
  también los de préstamos a su cargo. Los demás contadores son para
  PAÑOLERO y DIRECTOR.

En PythonAnywhere, crear una **Scheduled Task** diaria que ejecute
`python manage.py generar_notificaciones` desde el checkout con el Python
del entorno virtual y las mismas variables que usa Django. Por ejemplo,
`cd /ruta/a/iranventory-back && /ruta/al/venv/bin/python manage.py generar_notificaciones`.
La tarea genera avisos de atrasos y mantenciones vencidas y elimina las
notificaciones leídas de hace más de 90 días. Las claves de avisos periódicos
eliminados se conservan para evitar que reaparezca el mismo vencimiento.

## Kardex de stock

PAÑOLERO y DIRECTOR pueden consultar `GET /api/movimientos-stock/` y descargar
el Excel con `GET /api/movimientos-stock/exportar/`. Ambas rutas aceptan
`tipo_equipo`, `unidad`, `tipo` (repetible), `prestamo`, `orden_compra`,
`usuario`, `desde`, `hasta` (fecha y hora ISO 8601) y `search`.

El Kardex distingue la variación del stock disponible y los saldos disponible
y total. El préstamo descuenta al preparar. La entrega y las pérdidas de
insumos se registran sin descontar por segunda vez. La migración incorpora
un saldo inicial por cada tipo existente. La importación del estándar
actualiza el catálogo y las cantidades necesarias, por lo que no registra
movimientos de stock físico.

Para ajustar un tipo a granel, usar
`POST /api/tipos-equipo/{id}/ajustar-stock/` con `stock_nuevo` y `motivo`.
La creación de un tipo admite stock inicial y las actualizaciones ordinarias
ignoran `stock_granel`.

## Exportar inventario oficial

Los roles PAÑOLERO y DIRECTOR pueden descargar el Excel institucional con
`GET /api/tipos-equipo/exportar-inventario/`. Los filtros opcionales
`ubicacion` y `categoria` reciben IDs. Sin filtros, la descarga cubre todo el
inventario.

Los tipos `SERIE` se exportan en **Equipos** y los tipos `GRANEL` en
**Insumos**. El filtro por ubicación considera la ubicación de cada unidad
activa de un equipo en serie y la ubicación predeterminada de cada insumo.

## Datos demo para test alpha

El proyecto incluye un seed idempotente para poblar datos mínimos de prueba en
entornos locales o de test alpha. Estos datos son únicamente demostrativos y no
deben cargarse en producción porque crean usuarios con una contraseña conocida.

Ejecutar después de aplicar migraciones:

```bash
python manage.py seed_alpha
```

El comando crea o actualiza usuarios, catálogo base, tipos de equipo, unidades,
préstamos en distintos estados y órdenes de compra demo sin duplicar usuarios ni
códigos de activo si se ejecuta más de una vez.

Credenciales demo:

| Usuario | Rol | Password |
| --- | --- | --- |
| `alumno_alpha` | `ALUMNO` | `Alpha12345` |
| `docente_alpha` | `DOCENTE` | `Alpha12345` |
| `panolero_alpha` | `PANOLERO` | `Alpha12345` |
| `director_alpha` | `DIRECTOR` | `Alpha12345` |

## Mantención

`PlanMantencion` define actividades preventivas por unidad, frecuencia (mensual,
trimestral, semestral o anual), prioridad y responsable. La próxima fecha se
calcula sumando meses a la última mantención, ajustando al último día del mes.
Los planes activos sin ejecución o con próxima fecha anterior a hoy están
`VENCIDO`; los que vencen entre hoy y los próximos 30 días están `PROXIMO`, y
los posteriores `AL_DIA`. Los inactivos quedan fuera de esos conteos. Las fechas
se interpretan en `America/Santiago`.

`RegistroMantencion` contiene las actividades preventivas o correctivas, fechas,
empresa/proveedor, orden de compra interna o externa, costo y colaborador.
Crear un registro actualiza el plan si la fecha es más reciente y aplica el
estado resultante de la unidad. No se permite registrar una unidad `PRESTADA`.
En `REPARACION`, un resultado `BUENO` o `REPARABLE` vuelve la unidad a
`DISPONIBLE`. Un resultado `MALO` deja la unidad en `REPARACION` con
`requiere_revision=true`. Al crear un registro con resultado `MALO`, se puede
enviar `dar_de_baja=true` para pasar la unidad a `BAJA`. El valor por defecto
es `false` y solo se puede indicar la baja al crear el registro.
Editar o eliminar un registro recalcula la última fecha de sus planes asociados según sus registros restantes,
sin volver a modificar la unidad. Ambos modelos conservan historial.

Acceso exclusivo de PAÑOLERO y DIRECTOR, incluso en lectura:

- `/api/planes-mantencion/`: CRUD; filtros `unidad`, `prioridad`, `frecuencia`,
  `activo` y `estado_plan=VENCIDO|PROXIMO|AL_DIA`; búsqueda y ordenamiento.
- `/api/planes-mantencion/resumen/`: vencidos, próximos 30 días, al día y activos.
- `/api/planes-mantencion/exportar/`: Excel institucional con los filtros de la
  consulta, sin paginación.
- `/api/planes-mantencion/importar/`: POST multipart con `archivo`, `simular`
  (por defecto `true`) y `crear_faltantes` (por defecto `false`).
- `/api/registros-mantencion/`: CRUD; filtros `unidad`, `plan`, `tipo`,
  `fecha_realizacion`, `fecha_desde` y `fecha_hasta`.
- `/api/unidades/{id}/enviar-mantencion/`: POST; solo desde `DISPONIBLE`.
- `/api/unidades/{id}/ficha-mantencion/`: GET; cabecera y registros por fecha
  ascendente; admite JSON, Word y PDF cuando LibreOffice está disponible.

El campo de solo lectura `campos_ficha_faltantes` aparece en las unidades de
`/api/unidades/`, en `unidad` dentro de los planes y en `unidad_detalle`
dentro de los registros. Lista los datos pendientes para completar la ficha
en este orden: `marca`, `modelo`, `numero_serie`, `ubicacion`. Los textos
compuestos solo por espacios cuentan como vacíos. Una lista vacía indica que
los cuatro datos están completos.

La ficha toma el área y sede de `INVENTARIO_AREA` e `INVENTARIO_SEDE`, con valores
predeterminados "Informática, Ciberseguridad y Telecomunicaciones" y "Arica".
Las unidades admiten marca, modelo, número de serie, código de proyecto y período
de calibración. `codigo_activo` es el código institucional con prefijo UTC/CFT/IPF;
`codigo_peoplesoft` es el número 1800…; ambos códigos vacíos se guardan como `null`.

El importador acepta el formato institucional (encabezados dentro de las primeras
15 filas, normalmente fila 5), separa ambos códigos y entrega un resumen con
advertencias por fila y unidades no encontradas. La simulación ejecuta la
importación completa dentro de una transacción y revierte todos sus cambios.
Las unidades creadas quedan con `requiere_revision=True`.

```bash
# Simular sin persistir cambios:
python manage.py importar_plan_mantencion plan.xlsx
# Aplicar; opcionalmente crear unidades y tipos no encontrados:
python manage.py importar_plan_mantencion plan.xlsx --aplicar --crear-faltantes
```

La exportación y posterior importación identifican el plan por unidad y actividad
para actualizarlo sin duplicarlo. El formato Excel contiene las ocho columnas
institucionales; no transporta las observaciones ni la bandera `activo` del plan.

## Documentos institucionales

Las plantillas oficiales están en `apps/documentos/plantillas/`. **Solo se guardan
plantillas en blanco**: nunca commitear inventarios o planillas con datos reales,
porque el repositorio es público. `apps/static/` y `datos_reales/` están ignorados.
Los `.doc` de Word 97 en `plantillas/originales/` son solo referencia histórica;
el código usa los `.docx`. Las plantillas de inventario y solicitud de materiales
quedan disponibles para futuras integraciones.

El plan de mantención se exporta rellenando `plan_mantencion.xlsx`, conservando
logo, estilos y la lista de prioridades en `K6:K8`. Las filas A–H se completan
desde la fila 6, usando su estilo en todas las filas con datos y ajustando el alto
entre 30 y 120 según el contenido. Las filas vacías conservan su formato. La
impresión se ajusta al ancho de una página horizontal y repite los encabezados.

La ficha admite `GET /api/unidades/{id}/ficha-mantencion/?formato=json|docx|pdf`.
Sin parámetro conserva la respuesta JSON. El Word rellena las cinco tablas de
`ficha_mantencion.docx`: título, datos generales, marca/ubicación, códigos y tabla
de actividades. La fecha va en la columna preventivo o correctivo según el tipo;
los costos se muestran en CLP. Los registros se ordenan por fecha ascendente.
Si el PDF no está disponible, devuelve HTTP 503 con `code=pdf_no_disponible` y se
puede descargar Word. `GET /api/documentos/capacidades/` informa `{"pdf": true|false}`.
Estos endpoints requieren PAÑOLERO o DIRECTOR.

Para reemplazar una plantilla, usar un archivo en blanco con el mismo nombre y
conservar la estructura: hoja `MANTENCIÓN DE EQUIPOS`, encabezados en fila 5,
filas formateadas 6–40 y validación `F6:F40` vinculada a `K6:K8`; en Word,
conservar los índices de las cinco tablas y sus celdas descritos en
`apps/mantencion/ficha_docx.py`, los tres encabezados y las siete filas de
actividades, además de los párrafos de firma. Se pueden actualizar logo y estilos
sin alterar ese mapa. Cada descarga abre una copia desde disco; nunca escribe
sobre la plantilla original.

En PythonAnywhere, revisar la imagen en **Account → System image** ("glastonbury"
o posterior) y comprobar en una consola Bash:

```bash
soffice --version
fc-list | grep -iE 'carlito|calibri'
```

El PDF usa LibreOffice si está disponible, con perfil y directorio temporal por
conversión para aislar requests concurrentes. Las plantillas usan Calibri: si el
servidor no tiene Calibri ni Carlito (su equivalente métrico), el PDF puede tener
pequeñas diferencias de espaciado. Word conserva el formato de la plantilla.
No es necesario instalar paquetes del sistema para descargar Word o Excel.
Configurar `LIBREOFFICE_BIN` (por defecto `soffice`), `LIBREOFFICE_TIMEOUT` (60
segundos) y `DOCUMENTOS_PDF` (`True`). Ante problemas se puede desactivar el PDF
con `DOCUMENTOS_PDF=False`.

Los PDF en `docs/ejemplos/` son muestras generadas con datos ficticios para revisar
el resultado del plan y de una ficha con actividades preventivas y correctivas.
