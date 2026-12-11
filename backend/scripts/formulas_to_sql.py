"""Genera el script T-SQL que carga formula_library.json en dbo.App_Finanzas_Pricing_Formula.

Para correrlo en el Query editor de Azure (sin conectarse a la base desde el equipo).

Uso (desde backend/):
  python -m scripts.formulas_to_sql ../../pricing-process-automation/formula_library.json  salida.sql

- Valida cada formula con el mismo contrato de la API (FormulaCreate) y se detiene si alguna no cumple.
- Una formula = una variante (codigo + tono + clasificacion + PVB-T). Si una variante aparece repetida
  en el archivo, queda la version mas reciente (savedAt).
- El SQL generado es idempotente: solo inserta las variantes que todavia no existen (activas); no
  modifica ni borra las que ya estan (por si alguien ya las edito desde el cotizador).
- El archivo generado CONTIENE COSTOS REALES: no subirlo al repositorio ni compartirlo.
  Requiere haber ejecutado antes 006_formula_variantes.sql.
"""
import json
import sys
from pathlib import Path

from pydantic import ValidationError

from app.services import legacy_migration as lm

AUTOR = "migracion@agpglass.com"

# Escala de cada columna DECIMAL (se redondea aqui; el valor exacto queda en DetalleJson).
_ESCALA = {"area": 4, "espesor_mm": 2, "rech_pct": 6, "empq_m2": 4, "pint_m2": 4, "teco_m2": 4, "costo_total": 4}


def build_rows(items: list[dict]) -> tuple[list[dict], list[dict], list[str]]:
    vigentes, reemplazadas = lm.pick_latest_formulas(items)
    rows, errores = [], []
    for legacy in vigentes:
        try:
            p = lm.map_formula(legacy)
        except ValidationError as exc:
            errores.append(f"{legacy.get('code')}: {exc.errors()[0]['msg']}")
            continue
        for campo, escala in _ESCALA.items():
            if p[campo] is not None:
                p[campo] = round(p[campo], escala)
        rows.append(p)
    return rows, reemplazadas, errores


def render_sql(rows: list[dict], origen: str) -> str:
    payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("'", "''")
    return f"""/*
  Carga de la biblioteca de formulas ({origen}) -> dbo.App_Finanzas_Pricing_Formula
  Base: agpc-productivity (servidor agpcol). Generado con backend/scripts/formulas_to_sql.py.
  {len(rows)} formulas (variantes). Idempotente: solo inserta las variantes que no existen; no modifica las existentes.
  CONTIENE COSTOS REALES: no subir al repositorio ni compartir.
*/
SET NOCOUNT ON;
SET XACT_ABORT ON;

IF COL_LENGTH('dbo.App_Finanzas_Pricing_Formula', 'Tono') IS NULL
    THROW 50007, 'Primero ejecuta 006_formula_variantes.sql.', 1;

DECLARE @json NVARCHAR(MAX) = N'{payload}';

DECLARE @insertadas TABLE (IdFormula INT, Code NVARCHAR(50), Tono NVARCHAR(50), TipoProd NVARCHAR(100), PvbT BIT);

BEGIN TRANSACTION;

INSERT INTO dbo.App_Finanzas_Pricing_Formula
    (Code, Tono, TipoProd, PvbT, Nombre, Nivel, Geo, Area, EspesorMm, RechPct,
     EmpqM2, PintM2, TecoM2, CostoTotal, DetalleJson, CreadoPor)
OUTPUT INSERTED.IdFormula, INSERTED.Code, INSERTED.Tono, INSERTED.TipoProd, INSERTED.PvbT INTO @insertadas
SELECT s.code, s.tono, s.tipo_prod, s.pvb_t, s.nombre, s.nivel, s.geo, s.area, s.espesor_mm, s.rech_pct,
       s.empq_m2, s.pint_m2, s.teco_m2, s.costo_total, s.detalle, N'{AUTOR}'
FROM OPENJSON(@json) WITH (
    code        NVARCHAR(50)   '$.code',
    tono        NVARCHAR(50)   '$.tono',
    tipo_prod   NVARCHAR(100)  '$.tipo_prod',
    pvb_t       BIT            '$.pvb_t',
    nombre      NVARCHAR(300)  '$.nombre',
    nivel       NVARCHAR(10)   '$.nivel',
    geo         NVARCHAR(50)   '$.geo',
    area        DECIMAL(12,4)  '$.area',
    espesor_mm  DECIMAL(10,2)  '$.espesor_mm',
    rech_pct    DECIMAL(9,6)   '$.rech_pct',
    empq_m2     DECIMAL(12,4)  '$.empq_m2',
    pint_m2     DECIMAL(12,4)  '$.pint_m2',
    teco_m2     DECIMAL(12,4)  '$.teco_m2',
    costo_total DECIMAL(18,4)  '$.costo_total',
    detalle     NVARCHAR(MAX)  '$.detalle' AS JSON
) AS s
WHERE NOT EXISTS (
    SELECT 1 FROM dbo.App_Finanzas_Pricing_Formula f
    WHERE f.Eliminada = 0 AND f.Code = s.code AND f.Tono = s.tono AND f.TipoProd = s.tipo_prod AND f.PvbT = s.pvb_t
);

INSERT INTO dbo.App_Finanzas_Pricing_Auditoria (UsuarioEmail, Rol, Evento, Entidad, EntidadId, Resultado, DetalleJson)
SELECT N'{AUTOR}', N'ADMIN', N'FORMULA_MIGRADA', N'Formula', CAST(i.IdFormula AS NVARCHAR(60)), N'SUCCESS',
       (SELECT i.Code AS code, i.Tono AS tono, i.TipoProd AS tipo_prod, i.PvbT AS pvb_t,
               N'{origen}' AS origen FOR JSON PATH, WITHOUT_ARRAY_WRAPPER)
FROM @insertadas i;

COMMIT TRANSACTION;

SELECT (SELECT COUNT(*) FROM OPENJSON(@json)) AS EnArchivo,
       (SELECT COUNT(*) FROM @insertadas)     AS Insertadas,
       (SELECT COUNT(*) FROM OPENJSON(@json)) - (SELECT COUNT(*) FROM @insertadas) AS YaExistian,
       (SELECT COUNT(*) FROM dbo.App_Finanzas_Pricing_Formula WHERE Eliminada = 0) AS TotalActivasEnTabla;

SELECT Code, Tono, TipoProd, PvbT, Nivel, Geo, CostoTotal, CreadoPor, CreadoEnUtc
FROM dbo.App_Finanzas_Pricing_Formula
WHERE Eliminada = 0
ORDER BY Code, Tono, TipoProd, PvbT;
"""


def main() -> int:
    if len(sys.argv) != 3:
        sys.exit("uso: python -m scripts.formulas_to_sql <formula_library.json> <salida.sql>")
    origen, salida = Path(sys.argv[1]), Path(sys.argv[2])
    items = json.loads(origen.read_text(encoding="utf-8"))
    if not isinstance(items, list):
        sys.exit(f"{origen}: se esperaba una lista JSON.")
    rows, reemplazadas, errores = build_rows(items)
    if errores:
        print("Formulas que no cumplen el contrato (no se genero el SQL):", *errores, sep="\n  ")
        return 1
    salida.write_text(render_sql(rows, origen.name), encoding="utf-8")
    print(f"{len(items)} entradas en el archivo -> {len(rows)} variantes a cargar "
          f"({len(reemplazadas)} versiones anteriores repetidas descartadas). SQL: {salida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
