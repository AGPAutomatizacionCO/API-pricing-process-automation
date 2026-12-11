/* ROLLBACK de 004_aprobacion_token.sql (los enlaces pendientes dejan de funcionar). Solo con autorizacion. */
IF COL_LENGTH('dbo.App_Finanzas_Pricing_Aprobacion', 'TokenHash') IS NOT NULL
    ALTER TABLE dbo.App_Finanzas_Pricing_Aprobacion DROP COLUMN TokenHash, TokenExpiraUtc, TokenUsadoEnUtc;
DELETE FROM dbo.App_Finanzas_Pricing_Config WHERE Clave = 'Aprobacion.TokenHoras';
UPDATE dbo.App_Finanzas_Pricing_Config SET Valor = 'SA Pacific Standard Time'
 WHERE Clave = 'Correo.Resumen.ZonaHoraria' AND Valor = 'America/Bogota';
