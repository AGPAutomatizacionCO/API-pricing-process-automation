/*
  Rollback de 006_formula_variantes.sql.
  ATENCION: si ya hay varias variantes activas de un mismo codigo, el indice unico por Code no se puede
  recrear; el script se detiene sin cambiar nada. Antes hay que decidir que variantes quedan
  (marcar las demas Eliminada = 1) o desplegar la version anterior de la API sin revertir la base.
*/
SET XACT_ABORT ON;
GO
IF EXISTS (SELECT Code FROM dbo.App_Finanzas_Pricing_Formula WHERE Eliminada = 0 GROUP BY Code HAVING COUNT(*) > 1)
    THROW 50006, 'Hay codigos con varias variantes activas: no se puede volver a la unicidad por Code.', 1;
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Formula_Code_Activa')
    CREATE UNIQUE INDEX UX_App_Finanzas_Pricing_Formula_Code_Activa ON dbo.App_Finanzas_Pricing_Formula (Code) WHERE Eliminada = 0;
GO
IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Formula_Variante')
    DROP INDEX UX_App_Finanzas_Pricing_Formula_Variante ON dbo.App_Finanzas_Pricing_Formula;
GO
IF EXISTS (SELECT 1 FROM sys.default_constraints WHERE name = 'DF_App_Finanzas_Pricing_Formula_TipoProd')
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula DROP CONSTRAINT DF_App_Finanzas_Pricing_Formula_TipoProd;
GO
IF EXISTS (SELECT 1 FROM sys.columns
           WHERE object_id = OBJECT_ID('dbo.App_Finanzas_Pricing_Formula') AND name = 'TipoProd' AND is_nullable = 0)
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula ALTER COLUMN TipoProd NVARCHAR(100) NULL;
GO
IF COL_LENGTH('dbo.App_Finanzas_Pricing_Formula', 'PvbT') IS NOT NULL
BEGIN
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula DROP CONSTRAINT DF_App_Finanzas_Pricing_Formula_PvbT;
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula DROP COLUMN PvbT;
END
GO
IF COL_LENGTH('dbo.App_Finanzas_Pricing_Formula', 'Tono') IS NOT NULL
BEGIN
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula DROP CONSTRAINT DF_App_Finanzas_Pricing_Formula_Tono;
    ALTER TABLE dbo.App_Finanzas_Pricing_Formula DROP COLUMN Tono;
END
GO
