"""Las plantillas de `examples/` se pueden importar y no llevan nada privado.

Son archivos que alguien importa tal cual en otra herramienta (n8n, Postgres).
Un JSON roto no se importa, y una credencial, un id de instancia o una ruta local
que se cuele en un repo publico ya no se puede retirar del historial.
"""

import importlib.util
import json
import re
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from ubl_star.modelo import construir, escribir

EJEMPLOS = Path(__file__).resolve().parent.parent / "examples"
TEXTO = {".json", ".md", ".sql", ".py", ".ts"}

ARCHIVOS = sorted(p for p in EJEMPLOS.rglob("*") if p.suffix.lower() in TEXTO)
JSONS = [p for p in ARCHIVOS if p.suffix.lower() == ".json"]

# Rutas de una maquina concreta y cadenas con forma de secreto.
PROHIBIDO = {
    "ruta de Windows": re.compile(r"\b[A-Za-z]:[\\/][^\s\"']"),
    "ruta de usuario": re.compile(r"/(?:Users|home)/[^\s/\"']+"),
    "clave privada": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "token de GitHub": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    "clave de API": re.compile(r"\b(?:sk|pk)-[A-Za-z0-9_-]{20,}"),
    "token JWT": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."),
    "cadena de conexion": re.compile(r"\bpostgres(?:ql)?://[^\s:/\"']+:[^\s@\"']+@"),
}

# Claves que una exportacion de n8n trae atadas a la instancia que la exporto.
CLAVES_DE_INSTANCIA = {"instanceId", "webhookId", "versionId"}

# Lo que quien importa sustituye por lo suyo, p. ej. `<POSTGRES_CREDENTIAL>`.
MARCADOR = re.compile(r"<[A-Z0-9_]+>")


def _rel(ruta: Path) -> str:
    return ruta.relative_to(EJEMPLOS).as_posix()


def _recorrer(nodo: Any, camino: str = "$") -> list[tuple[str, Any, Any]]:
    """Cada par (camino, clave, valor) de un JSON, a cualquier profundidad."""
    pares: list[tuple[str, Any, Any]] = []
    if isinstance(nodo, dict):
        for clave, valor in nodo.items():
            pares.append((camino, clave, valor))
            pares.extend(_recorrer(valor, f"{camino}.{clave}"))
    elif isinstance(nodo, list):
        for i, valor in enumerate(nodo):
            pares.extend(_recorrer(valor, f"{camino}[{i}]"))
    return pares


def test_hay_plantillas() -> None:
    assert JSONS, "examples/ no tiene ninguna plantilla JSON"
    assert all((p.parent / "README.md").exists() for p in JSONS), (
        "cada carpeta con una plantilla lleva su README.md"
    )


@pytest.mark.parametrize("ruta", JSONS, ids=_rel)
def test_el_json_se_puede_importar(ruta: Path) -> None:
    json.loads(ruta.read_text(encoding="utf-8"))


@pytest.mark.parametrize("ruta", JSONS, ids=_rel)
def test_sin_credenciales_ni_ids_de_instancia(ruta: Path) -> None:
    """Quien importa elige su propia credencial; la plantilla no trae ninguna."""
    datos = json.loads(ruta.read_text(encoding="utf-8"))
    hallazgos = []
    for camino, clave, valor in _recorrer(datos):
        if clave in CLAVES_DE_INSTANCIA:
            hallazgos.append(f"{camino}.{clave}")
        if clave == "credentials" and isinstance(valor, dict):
            for tipo, cred in valor.items():
                if not isinstance(cred, dict):
                    continue
                for campo in ("id", "name"):
                    if cred.get(campo) and not MARCADOR.fullmatch(str(cred[campo])):
                        hallazgos.append(f"{camino}.credentials.{tipo}.{campo}")
        if clave == "credential" and isinstance(valor, str) and not MARCADOR.fullmatch(valor):
            hallazgos.append(f"{camino}.credential")
    assert not hallazgos, f"{_rel(ruta)}: {hallazgos}"


@pytest.mark.parametrize("ruta", ARCHIVOS, ids=_rel)
def test_sin_rutas_locales_ni_secretos(ruta: Path) -> None:
    texto = ruta.read_text(encoding="utf-8")
    hallazgos = [nombre for nombre, patron in PROHIBIDO.items() if patron.search(texto)]
    assert not hallazgos, f"{_rel(ruta)}: {hallazgos}"


# --- cargar.py: del CSV de `ubl-star model` al SQL de schema.sql ---------------

CARGA = EJEMPLOS / "n8n-agente-facturas" / "cargar.py"
FIXTURES = Path(__file__).resolve().parent / "fixtures"


def _cargar() -> ModuleType:
    spec = importlib.util.spec_from_file_location("cargar_n8n", CARGA)
    assert spec and spec.loader
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="module")
def modelo_csv(tmp_path_factory: pytest.TempPathFactory) -> Path:
    salida = tmp_path_factory.mktemp("modelo")
    escribir(construir([FIXTURES]), salida, "csv")
    return salida


def test_la_carga_cubre_cada_documento_y_linea(modelo_csv: Path) -> None:
    sql, avisos = _cargar().generar(modelo_csv, {"800111222": "05-servicios-publicos"})
    assert sql.startswith("BEGIN;") and sql.rstrip().endswith("COMMIT;")
    assert sql.count("INSERT INTO facturas ") == 7
    assert sql.count("INSERT INTO factura_lineas ") == 14
    assert "'05-servicios-publicos'" in sql
    assert avisos[0] == "7 documentos, 2 proveedores"


def test_las_notas_credito_restan(modelo_csv: Path) -> None:
    sql, _ = _cargar().generar(modelo_csv)
    nota = next(s for s in sql.splitlines() if "'NC00000001'" in s and "INTO facturas" in s)
    assert "-30190.000000" in nota


def test_un_cufe_repetido_se_avisa_y_no_rompe_la_unicidad(modelo_csv: Path) -> None:
    """Las fixtures DIAN comparten CUFE (issue #40); `facturas.cufe` es UNIQUE."""
    sql, avisos = _cargar().generar(modelo_csv)
    assert any("repiten el CUFE" in a for a in avisos)
    assert "CASE WHEN EXISTS (SELECT 1 FROM facturas WHERE cufe = " in sql


def test_el_texto_se_escapa() -> None:
    assert _cargar().texto("O'Brien; DROP TABLE x") == "'O''Brien; DROP TABLE x'"
    assert _cargar().texto("") == "NULL"


def test_un_importe_no_numerico_se_rechaza() -> None:
    carga = _cargar()
    with pytest.raises(carga.ErrorDeCarga):
        carga.numero("1; DROP TABLE x")


def test_sin_csv_termina_con_codigo_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _cargar().main([str(tmp_path)]) == 2
    assert "ubl-star model" in capsys.readouterr().err
