# Agente «Facturas» para n8n (plantilla)

Un agente de n8n Agents que responde preguntas sobre facturas electrónicas UBL 2.1 ya cargadas en
Postgres: «¿cuánto pagué en servicios en enero?», el resumen del mes, lo que no cuadra, lo que vence
en 15 días. **Es de solo lectura:** el agente no lee facturas ni mueve archivos. Consulta lo que una
carga anterior ya registró. Al modelo le llega solo lo que devuelve la herramienta: totales y, al
buscar, número, fecha, proveedor y NIT de cada factura, nunca el XML ni la ruta del archivo. Sus
instrucciones tratan ese texto como dato, no como órdenes.

La cadena completa es determinista hasta el último paso:

```text
XML / ZIP de la DIAN ──ubl-star model──▶ CSV ──cargar.py──▶ Postgres ──consultar_facturas──▶ agente
```

Está pensada para facturas de la DIAN (pesos colombianos, medios de pago de la DIAN). Con facturas
PEPPOL la carga funciona igual, pero el agente no separa monedas al sumar.

## Qué hay

| Archivo | Qué es |
|---|---|
| `agente-facturas.json` | La configuración del agente: modelo, instrucciones, herramientas, skill, presupuesto y tarea mensual (desactivada) |
| `flujo-consultar-facturas.json` | El flujo herramienta `consultar_facturas`: un solo `SELECT` fijo y con parámetros. No hay SQL libre |
| `herramienta-fecha_actual.ts` | La herramienta `fecha_actual` (código del agente), para que el modelo no adivine el año |
| `skill-resumen-mensual-facturas.md` | La skill del cierre mensual |
| `schema.sql` | Las tablas y vistas que lee la consulta. Solo la estructura, sin datos |
| `cargar.py` | Pasa los CSV de `ubl-star model` a esas tablas: escribe el SQL de la carga |

`consultar_facturas` recibe `accion` (`estado | resumen | buscar | renta | servicios | pendientes`)
y, si hacen falta, `anio`, `mes` y `texto`.

## Qué necesita

- n8n 2.34 o superior con el módulo de Agents.
- Una credencial de un modelo de lenguaje (la plantilla usa `google/gemini-3.5-flash-lite`).
- PostgreSQL 13 o superior, con `schema.sql` aplicado y un usuario **de solo lectura** para la
  credencial de n8n. La carga la hace otro usuario, con permiso de escritura.
- [`ubl-star`](../../README.md#uso) y Python 3.11 o superior para la carga. `cargar.py` solo usa la
  librería estándar.

## Cargar las facturas

`ubl-star model` escribe un esquema estrella; `cargar.py` lo traduce a las tablas de `schema.sql`:

```bash
ubl-star model ./buzon-de-facturas --salida ./modelo --formato csv
python cargar.py ./modelo --categoria 800111222=05-servicios-publicos > carga.sql
psql "<tu conexion>" -v ON_ERROR_STOP=1 -f carga.sql
```

`cargar.py` no se conecta a nada: escribe el SQL, dentro de una transacción, y por pantalla solo
conteos y avisos. Se puede correr otra vez con facturas nuevas: un documento ya cargado no se
duplica.

| `ubl-star model` | `schema.sql` |
|---|---|
| `dim_proveedor.proveedor_id_fiscal`, `proveedor_nombre` | `proveedores.nit`, `nombre` |
| `fact_factura.cufe`, `numero_factura`, `moneda`, `orden_compra` | `facturas.cufe`, `numero`, `moneda`, `orden_compra` |
| `fact_factura.fecha_emision_key`, `fecha_vencimiento_key` (`AAAAMMDD`) | `facturas.fecha_emision`, `fecha_vencimiento` |
| `fact_factura.subtotal`, `impuesto_total`, `total`, `pagadero` × `signo` | las mismas columnas de `facturas`, con signo |
| `fact_factura.forma_pago`, `medio_pago_codigo`, `cuadra` | las mismas columnas; `medio_pago` traduce el código de la DIAN |
| `fact_factura.archivo` | `documentos.ruta` |
| `fact_factura_linea` (con `dim_item`), `importe` × `signo` | `factura_lineas` |

Lo que el XML no trae, la carga no lo inventa:

- **Categoría fiscal:** `--categoria NIT=CODIGO`, una vez por proveedor. La acción `servicios` lee
  `05-servicios-publicos`; lo que no lleva categoría sale como `_por-clasificar` en `pendientes`.
- **`documentos.sha256`** es la huella de la clave natural del documento (tipo, proveedor y número),
  no la del archivo: es lo que evita duplicados al recargar.
- **Un CUFE repetido** (dos documentos distintos con el mismo CUFE) se guarda sin CUFE en el
  segundo, porque la columna es única, y la carga lo avisa.
- `conceptos_proveedor`, `consumos_servicios` (kWh y m3) y `errores_flujos` son opcionales y los
  llena tu propio proceso: sin ellos, esos campos salen vacíos.

## Cómo importarlo

1. Aplica `schema.sql` en tu base y carga las facturas (sección anterior).
2. En n8n, crea una credencial de Postgres de solo lectura.
3. Importa `flujo-consultar-facturas.json`: menú del editor › *Import from file*, o con la CLI:
   `n8n import:workflow --input=flujo-consultar-facturas.json`. En el nodo Postgres, elige tu
   credencial en lugar de `<POSTGRES_CREDENTIAL>`. Publícalo: el agente solo puede usar un flujo
   publicado.
4. Crea el agente en n8n Agents con los valores de `agente-facturas.json`:
   - el modelo y tu credencial en lugar de `<LLM_CREDENTIAL>`;
   - las instrucciones;
   - la herramienta de flujo `consultar_facturas`, que apunta al flujo del paso 3
     (`<TOOL_WORKFLOW_ID>`);
   - la herramienta de código `fecha_actual`, pegando `herramienta-fecha_actual.ts`;
   - la skill `resumen-mensual-facturas`;
   - el presupuesto;
   - la tarea mensual, si la quieres, que viene apagada.

   Con un agente de código y el MCP de n8n se hace lo mismo con `n8n_manage_agents` (`create` y
   luego `mutate`).
5. Valida el agente, publícalo y pruébalo con «¿qué fecha es hoy y cuál es el último mes con
   facturas?».

## Probarla con las fixtures

Las [fixtures sintéticas](../../tests/fixtures/) de este repo bastan para ver la cadena entera sin
una sola factura real. Desde la raíz del repo, con un Postgres de prueba vacío:

```bash
ubl-star model tests/fixtures --salida ./modelo-prueba --formato csv
python examples/n8n-agente-facturas/cargar.py ./modelo-prueba \
  --categoria 800111222=05-servicios-publicos > carga.sql
psql "<tu conexion de prueba>" -v ON_ERROR_STOP=1 -f examples/n8n-agente-facturas/schema.sql
psql "<tu conexion de prueba>" -v ON_ERROR_STOP=1 -f carga.sql
```

Deben quedar 7 documentos y 14 líneas de 2 proveedores. Las fixtures DIAN comparten CUFE a
propósito, así que la carga avisa de 3 documentos sin CUFE. Luego, en el agente:

- «¿Qué fecha es hoy y cuál es el último mes con facturas?» → marzo de 2026.
- «¿Cuánto pagué en servicios en enero de 2026?» → los recibos del proveedor de servicios, con la
  nota crédito restando.
- «¿Qué tengo pendiente?» → las 3 facturas del proveedor europeo, por clasificar.

La carga también tiene su prueba automática en `tests/test_examples.py`.

## Ajustes

- **Zona horaria:** `ZONA` en `herramienta-fecha_actual.ts` y `timezone` de la tarea vienen en
  `America/Bogota`.
- **Presupuesto:** 5 USD al mes y 0,25 USD por sesión, con alerta al 80 %. Son valores de ejemplo.
- **Memoria y búsqueda web:** apagadas a propósito, porque los datos son personales.
