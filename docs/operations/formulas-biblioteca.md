# Biblioteca de fórmulas (Paso 2 del cotizador)

Las fórmulas que se calculan y guardan en el Paso 2 viven en `dbo.App_Finanzas_Pricing_Formula`
(agpc-productivity). El cotizador las lee y escribe con `formulas-api.js` a través de esta API.

## Modelo
- Una fórmula = una **variante**: `Code` + `Tono` + `TipoProd` (clasificación: PBS/POS, LAT…) + `PvbT`.
  Índice único entre las no eliminadas (`UX_App_Finanzas_Pricing_Formula_Variante`, script `006`).
- `DetalleJson`: la entrada completa del cotizador, con los valores exactos. Las columnas numéricas
  (`Area`, `CostoTotal`, …) son copias redondeadas para buscar y reportar.
- Borrado lógico (`Eliminada = 1`). Concurrencia optimista con `RowVer` (ETag / `If-Match`).

## Endpoints (`/api/pricing/formulas`)
| Método | Ruta | Rol | Notas |
|---|---|---|---|
| GET | `?q=&limit=&offset=&detalle=true` | cualquiera | `detalle=true` incluye la entrada completa |
| GET | `/{id}` | cualquiera | devuelve `ETag` |
| POST | `` | ANALYST, ADMIN | 409 si la variante ya existe |
| PUT | `/{id}` | ANALYST, ADMIN | exige `If-Match`; 409 si otra persona la cambió; la variante no se edita |
| DELETE | `/{id}` | ADMIN | lógico |

Auditoría (`App_Finanzas_Pricing_Auditoria`): `FORMULA_CREADA`, `FORMULA_ACTUALIZADA` (con la versión
anterior completa en `DetalleJson.anterior`), `FORMULA_ELIMINADA`, `FORMULA_MIGRADA`.

## Puesta en marcha (TI, Query editor)
1. `backend/sql/006_formula_variantes.sql` — idempotente, no borra datos. Sin GRANT nuevos (ya los da `manual/002`).
2. Carga del archivo `formula_library.json`:
   ```
   cd backend
   python -m scripts.formulas_to_sql ../../pricing-process-automation/formula_library.json salida.sql
   ```
   Ejecutar `salida.sql` en el Query editor. Es idempotente: solo inserta variantes que no existan.
   **Contiene costos reales: no subirlo al repositorio ni compartirlo.**
3. Desplegar la API y el frontend. Quien guarde fórmulas necesita rol ANALYST o ADMIN en "Usuarios y roles".

## Consultas útiles
```sql
-- Biblioteca vigente
SELECT IdFormula, Code, Tono, TipoProd, PvbT, Nivel, CostoTotal, ModificadoPor, ModificadoEnUtc
FROM dbo.App_Finanzas_Pricing_Formula WHERE Eliminada = 0 ORDER BY Code, Tono, TipoProd, PvbT;

-- Historial de una fórmula
SELECT FechaUtc, UsuarioEmail, Evento, DetalleJson
FROM dbo.App_Finanzas_Pricing_Auditoria WHERE Entidad = 'Formula' AND EntidadId = '<IdFormula>' ORDER BY FechaUtc DESC;

-- Recuperar una fórmula eliminada (si no hay otra activa con la misma variante)
UPDATE dbo.App_Finanzas_Pricing_Formula SET Eliminada = 0 WHERE IdFormula = <IdFormula>;
```

Rollback del esquema: `backend/sql/rollback/006_drop_formula_variantes.sql` (se detiene si ya hay varias
variantes activas de un mismo código).
