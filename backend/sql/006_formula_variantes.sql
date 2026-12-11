/*
  006_formula_variantes.sql
  Base: agpc-productivity (servidor agpcol). Biblioteca de formulas compartida desde el Paso 2 del cotizador.

  Por que: en el cotizador una formula se identifica por CODIGO + TONO + CLASIFICACION (TipoProd) + PVB-T
  (p.ej. L21-1 existe en Clear, Gray Medium y Gray Light, y en PBS/POS y LAT). El indice unico de 001 era
  solo por Code, lo que obligaba a colapsar variantes distintas en una sola fila.

  Que hace (solo dbo.App_Finanzas_Pricing_Formula; no toca otras tablas ni borra datos):
    1. Agrega las columnas Tono y PvbT (con valor por defecto; las filas existentes quedan Tono='' y PvbT=0).
    2. Deja TipoProd NOT NULL (los NULL pasan a '') para que la clave de variante sea exacta.
    3. Reemplaza el indice unico por Code por uno por (Code, Tono, TipoProd, PvbT) entre las no eliminadas.
  Idempotente: se puede ejecutar varias veces.
  Permisos: la identidad de la API ya tiene SELECT/INSERT/UPDATE sobre la tabla (manual/002); no hace falta otro GRANT.
*/
SET XACT_ABORT ON;
GO

/* ---------- 1. Columnas nuevas ---------- */
IF COL_LENGTH('dbo.App_Finanzas_Pricing_Formula', 'Tono') IS NULL
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula
        ADD Tono NVARCHAR(50) NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Formula_Tono DEFAULT N'';
GO
IF COL_LENGTH('dbo.App_Finanzas_Pricing_Formula', 'PvbT') IS NULL
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula
        ADD PvbT BIT NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Formula_PvbT DEFAULT 0;
GO

/* ---------- 2. TipoProd sin NULL ---------- */
UPDATE dbo.App_Finanzas_Pricing_Formula SET TipoProd = N'' WHERE TipoProd IS NULL;
GO
IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID('dbo.App_Finanzas_Pricing_Formula') AND name = 'TipoProd' AND is_nullable = 1)
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula ALTER COLUMN TipoProd NVARCHAR(100) NOT NULL;
GO
IF NOT EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'DF_App_Finanzas_Pricing_Formula_TipoProd')
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula
        ADD CONSTRAINT DF_App_Finanzas_Pricing_Formula_TipoProd DEFAULT N'' FOR TipoProd;
GO

/* ---------- 3. Unicidad por variante ---------- */
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Formula_Variante')
    CREATE UNIQUE INDEX UX_App_Finanzas_Pricing_Formula_Variante
        ON dbo.App_Finanzas_Pricing_Formula (Code, Tono, TipoProd, PvbT) WHERE Eliminada = 0;
GO
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Formula_Code_Activa')
    DROP INDEX UX_App_Finanzas_Pricing_Formula_Code_Activa ON dbo.App_Finanzas_Pricing_Formula;
GO

/* ---------- Verificacion ---------- */
SELECT c.name AS Columna, TYPE_NAME(c.user_type_id) AS Tipo, c.is_nullable AS AceptaNull
FROM sys.columns c
WHERE c.object_id = OBJECT_ID('dbo.App_Finanzas_Pricing_Formula') AND c.name IN ('Code', 'Tono', 'TipoProd', 'PvbT');
SELECT name AS Indice, is_unique AS Unico, filter_definition AS Filtro
FROM sys.indexes
WHERE object_id = OBJECT_ID('dbo.App_Finanzas_Pricing_Formula') AND name LIKE 'UX_%';
SELECT COUNT(*) AS FormulasActivas FROM dbo.App_Finanzas_Pricing_Formula WHERE Eliminada = 0;
GO
