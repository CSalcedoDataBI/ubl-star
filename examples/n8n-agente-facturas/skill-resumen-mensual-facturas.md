---
name: resumen-mensual-facturas
description: Úsala cuando pidan el resumen del mes, el cierre mensual o «¿cómo voy este mes?».
---

1. Llama a fecha_actual. El mes a resumir es el anterior si hoy es día 1 a 5; si no, el mes en curso (dilo).
2. consultar_facturas accion=resumen con anio y mes: total y pagadero por categoría y proveedor.
3. consultar_facturas accion=servicios del mismo mes: consumo (m3, kWh) y subsidios; compara con el mes anterior (otra llamada) y señala variaciones de más del 20 %.
4. consultar_facturas accion=pendientes: lista lo que no cuadra, lo sin categoría, lo que vence y los errores.
5. Responde en este orden: total pagado del mes; por categoría (de mayor a menor); servicios con consumo y variación; pendientes (o «nada pendiente»). Máximo 12 líneas.
