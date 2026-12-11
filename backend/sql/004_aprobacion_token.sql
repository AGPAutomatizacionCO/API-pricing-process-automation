/*
  004_aprobacion_token.sql
  Base: agpc-productivity (servidor agpcol). Requiere 003_aprobacion_correos.sql aplicado.
  Token de un solo uso y con expiracion para decidir desde el enlace del correo.
  Solo se guarda el hash SHA-256 del token; el token en claro solo existe en el correo enviado.
  Idempotente. No requiere permisos nuevos (la identidad ya tiene SELECT/UPDATE sobre Aprobacion).
*/

IF COL_LENGTH('dbo.App_Finanzas_Pricing_Aprobacion', 'TokenHash') IS NULL
    ALTER TABLE dbo.App_Finanzas_Pricing_Aprobacion ADD
        TokenHash        VARBINARY(32) NULL,   -- SHA-256 del token vigente; NULL = sin token valido
        TokenExpiraUtc   DATETIME2(0)  NULL,
        TokenUsadoEnUtc  DATETIME2(0)  NULL;
GO

-- Zona horaria explicita IANA (la API usa zoneinfo America/Bogota; el contenedor corre en UTC)
UPDATE dbo.App_Finanzas_Pricing_Config
   SET Valor = 'America/Bogota', Descripcion = 'Zona horaria IANA del resumen diario',
       ModificadoPor = 'script-004', ModificadoEnUtc = SYSUTCDATETIME()
 WHERE Clave = 'Correo.Resumen.ZonaHoraria' AND Valor = 'SA Pacific Standard Time';

INSERT INTO dbo.App_Finanzas_Pricing_Config (Clave, Valor, Descripcion, ModificadoPor)
SELECT 'Aprobacion.TokenHoras', '72', 'Horas de vigencia del enlace de aprobacion del correo', 'script-004'
WHERE NOT EXISTS (SELECT 1 FROM dbo.App_Finanzas_Pricing_Config WHERE Clave = 'Aprobacion.TokenHoras');
GO
