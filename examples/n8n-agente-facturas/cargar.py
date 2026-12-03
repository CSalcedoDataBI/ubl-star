"""Del CSV de `ubl-star model` al SQL que llena las tablas de `schema.sql`.

    ubl-star model ./facturas --salida ./modelo --formato csv
    python cargar.py ./modelo > carga.sql
    psql "<tu conexion>" -v ON_ERROR_STOP=1 -f carga.sql

No se conecta a nada: escribe SQL por la salida estandar, dentro de una
transaccion, y por la de error solo conteos y avisos. Solo usa la libreria
estandar de Python (3.11 o superior).

Se puede correr otra vez sobre la misma carpeta, o sobre una carpeta que trae
documentos ya cargados: cada documento se reconoce por una huella de su clave
natural (tipo + proveedor + numero) y no se duplica.

`--categoria NIT=CODIGO` (repetible) pone la categoria fiscal de un proveedor
y de sus documentos. La accion `servicios` del agente lee
`05-servicios-publicos`. Lo que no lleva categoria sale como
`_por-clasificar` en la accion `pendientes`.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import sys
from collections import Counter
from collections.abc import Sequence
from decimal import Decimal, InvalidOperation
from pathlib import Path

# Medios de pago de la DIAN (anexo tecnico de factura electronica). Un codigo
# que no esta aqui se guarda tal cual en medio_pago_codigo y medio_pago queda
# vacio: no se adivina.
MEDIOS_PAGO = {
    "10": "efectivo",
    "42": "consignacion",
    "47": "transferencia",
    "48": "tarjeta_credito",
    "49": "tarjeta_debito",
}

BOOLEANOS = {"true": "TRUE", "false": "FALSE"}


class ErrorDeCarga(Exception):
    """La carpeta no es una salida CSV de `ubl-star model`."""


def _leer(carpeta: Path, tabla: str) -> list[dict[str, str]]:
    ruta = carpeta / f"{tabla}.csv"
    if not ruta.is_file():
        raise ErrorDeCarga(f"falta {ruta.name}: corre `ubl-star model ... --formato csv`")
    with ruta.open(encoding="utf-8", newline="") as archivo:
        return list(csv.DictReader(archivo))


def texto(valor: str | None) -> str:
    """Un literal de texto de SQL, o NULL si viene vacio."""
    if valor is None or valor == "":
        return "NULL"
    return "'" + valor.replace("'", "''") + "'"


def numero(valor: str | None, signo: int = 1) -> str:
    """Un literal numerico de SQL, con el signo del documento."""
    if valor is None or valor == "":
        return "NULL"
    try:
        cifra = Decimal(valor)
    except InvalidOperation as error:
        raise ErrorDeCarga(f"importe no numerico: {valor!r}") from error
    return str(cifra * signo)


def fecha(clave: str | None) -> str:
    """De `AAAAMMDD` (clave de dim_fecha) a un literal DATE."""
    if not clave:
        return "NULL"
    if len(clave) != 8 or not clave.isdigit():
        raise ErrorDeCarga(f"clave de fecha invalida: {clave!r}")
    return f"DATE '{clave[:4]}-{clave[4:6]}-{clave[6:]}'"


def huella(tipo: str, proveedor: str, numero_factura: str) -> str:
    return hashlib.sha256(f"{tipo}|{proveedor}|{numero_factura}".encode()).hexdigest()


def _proveedor(nit: str, nombre: str) -> str:
    """La condicion que encuentra al proveedor: por NIT, o por nombre si no hay NIT."""
    if nit:
        return f"nit = {texto(nit)}"
    return f"nit IS NULL AND nombre = {texto(nombre)}"


def generar(carpeta: Path, categorias: dict[str, str] | None = None) -> tuple[str, list[str]]:
    """Devuelve el SQL de la carga y los avisos para quien la corre."""
    categorias = categorias or {}
    proveedores = {p["proveedor_key"]: p for p in _leer(carpeta, "dim_proveedor")}
    items = {i["item_key"]: i for i in _leer(carpeta, "dim_item")}
    facturas = _leer(carpeta, "fact_factura")
    lineas = _leer(carpeta, "fact_factura_linea")

    avisos: list[str] = []
    sql = ["BEGIN;", ""]

    for codigo in sorted(set(categorias.values())):
        sql.append(
            "INSERT INTO categorias_fiscales (codigo, nombre) "
            f"VALUES ({texto(codigo)}, {texto(codigo)}) ON CONFLICT (codigo) DO NOTHING;"
        )

    for p in proveedores.values():
        nit, nombre = p["proveedor_id_fiscal"], p["proveedor_nombre"] or p["proveedor_id_fiscal"]
        categoria = categorias.get(nit)
        cat = f"(SELECT id FROM categorias_fiscales WHERE codigo = {texto(categoria)})"
        sql.append(
            "INSERT INTO proveedores (nit, nombre, categoria_id) "
            f"SELECT {texto(nit)}, {texto(nombre)}, {cat if categoria else 'NULL'} "
            f"WHERE NOT EXISTS (SELECT 1 FROM proveedores WHERE {_proveedor(nit, nombre)});"
        )
    sql.append("")

    cufes = Counter(f["cufe"] for f in facturas if f["cufe"])
    repetidos = sum(n - 1 for n in cufes.values() if n > 1)
    if repetidos:
        avisos.append(
            f"{repetidos} documento(s) repiten el CUFE de otro: se guardan sin CUFE "
            "(la columna es unica)"
        )

    claves: dict[tuple[str, str, str], str] = {}
    omitidos = 0
    for f in facturas:
        if not f["fecha_emision_key"] or not f["total"]:
            omitidos += 1
            continue
        p = proveedores[f["proveedor_key"]]
        nit, nombre = p["proveedor_id_fiscal"], p["proveedor_nombre"] or p["proveedor_id_fiscal"]
        signo = int(f["signo"])
        h = huella(f["tipo_documento"], nit or nombre, f["numero_factura"])
        claves[(f["numero_factura"], f["proveedor_key"], f["tipo_documento"])] = h
        prov = f"(SELECT id FROM proveedores WHERE {_proveedor(nit, nombre)} LIMIT 1)"
        categoria = categorias.get(nit)
        cat = (
            f"(SELECT id FROM categorias_fiscales WHERE codigo = {texto(categoria)})"
            if categoria
            else "NULL"
        )
        cufe = texto(f["cufe"])
        codigo_medio = f.get("medio_pago_codigo") or ""
        sql += [
            "INSERT INTO documentos "
            "(ruta, sha256, tipo, anio_gravable, categoria_id, proveedor_id, origen) "
            f"VALUES ({texto(f['archivo'].replace(chr(92), '/'))}, '{h}', 'factura_ubl', "
            f"{f['fecha_emision_key'][:4]}, {cat}, {prov}, 'ubl-star') "
            "ON CONFLICT (sha256) DO NOTHING;",
            "INSERT INTO facturas (documento_id, cufe, numero, fecha_emision, "
            "fecha_vencimiento, subtotal, impuesto_total, total, pagadero, moneda, "
            "orden_compra, forma_pago, medio_pago_codigo, medio_pago, cuadra) "
            f"SELECT d.id, CASE WHEN EXISTS (SELECT 1 FROM facturas WHERE cufe = {cufe}) "
            f"THEN NULL ELSE {cufe} END, {texto(f['numero_factura'])}, "
            f"{fecha(f['fecha_emision_key'])}, {fecha(f['fecha_vencimiento_key'])}, "
            f"{numero(f['subtotal'], signo)}, {numero(f['impuesto_total'], signo)}, "
            f"{numero(f['total'], signo)}, {numero(f['pagadero'], signo)}, "
            f"{texto(f['moneda'])}, {texto(f['orden_compra'])}, "
            f"{texto(f.get('forma_pago'))}, {texto(codigo_medio)}, "
            f"{texto(MEDIOS_PAGO.get(codigo_medio))}, "
            f"{BOOLEANOS.get((f.get('cuadra') or '').lower(), 'NULL')} "
            f"FROM documentos d WHERE d.sha256 = '{h}' "
            "AND NOT EXISTS (SELECT 1 FROM facturas WHERE documento_id = d.id);",
        ]

    if omitidos:
        avisos.append(f"{omitidos} documento(s) sin fecha de emision o sin total: no se cargan")

    sql.append("")
    for linea in lineas:
        clave = (linea["numero_factura"], linea["proveedor_key"], linea["tipo_documento"])
        if clave not in claves:
            continue
        item = items[linea["item_key"]]
        sql.append(
            "INSERT INTO factura_lineas (factura_id, linea, codigo, descripcion, cantidad, "
            "unidad, precio_unitario, importe) "
            f"SELECT f.id, {int(linea['linea_numero'])}, {texto(item['codigo'])}, "
            f"{texto(item['descripcion'])}, {numero(linea['cantidad'])}, "
            f"{texto(linea['unidad'])}, {numero(linea['precio_unitario'])}, "
            f"{numero(linea['importe'], int(linea['signo']))} "
            "FROM facturas f JOIN documentos d ON d.id = f.documento_id "
            f"WHERE d.sha256 = '{claves[clave]}' ON CONFLICT (factura_id, linea) DO NOTHING;"
        )

    sql += ["", "COMMIT;", ""]
    avisos.insert(0, f"{len(claves)} documentos, {len(proveedores)} proveedores")
    return "\n".join(sql), avisos


def _categorias(valores: Sequence[str]) -> dict[str, str]:
    salida = {}
    for valor in valores:
        nit, separador, codigo = valor.partition("=")
        if not separador or not nit or not codigo:
            raise ErrorDeCarga(f"--categoria espera NIT=CODIGO, no {valor!r}")
        salida[nit] = codigo
    return salida


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="CSV de `ubl-star model` -> SQL para schema.sql (salida estandar)."
    )
    parser.add_argument("carpeta", type=Path, help="la carpeta --salida de ubl-star model")
    parser.add_argument(
        "--categoria",
        action="append",
        default=[],
        metavar="NIT=CODIGO",
        help="categoria fiscal de un proveedor, p. ej. 800111222=05-servicios-publicos",
    )
    args = parser.parse_args(argv)
    try:
        sql, avisos = generar(args.carpeta, _categorias(args.categoria))
    except ErrorDeCarga as error:
        print(f"cargar: {error}", file=sys.stderr)
        return 2
    sys.stdout.write(sql)
    for aviso in avisos:
        print(f"cargar: {aviso}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
