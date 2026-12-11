/*
  005_usuarios_roles.sql
  Base: agpc-productivity (servidor agpcol). Usuarios y roles de Pricing administrados desde el cotizador.
  - Solo CREA tablas nuevas y carga datos iniciales. No modifica ninguna tabla existente
    (de App_Finanzas_Pricing_Config solo LEE los aprobadores actuales para marcar PuedeAprobar).
  - Idempotente: se puede ejecutar varias veces; el seed no pisa cambios hechos despues desde la app.
*/

/* ---------- 1. Usuarios ---------- */
IF OBJECT_ID('dbo.App_Finanzas_Pricing_Usuario', 'U') IS NULL
CREATE TABLE dbo.App_Finanzas_Pricing_Usuario (
    Email            NVARCHAR(256)  NOT NULL CONSTRAINT PK_App_Finanzas_Pricing_Usuario PRIMARY KEY,
    Rol              NVARCHAR(20)   NOT NULL,
    Activo           BIT            NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Usuario_Activo DEFAULT 1,
    PuedeAprobar     BIT            NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Usuario_Aprob DEFAULT 0,
    CreadoPor        NVARCHAR(256)  NOT NULL,
    CreadoEnUtc      DATETIME2(0)   NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Usuario_Creado DEFAULT SYSUTCDATETIME(),
    ModificadoPor    NVARCHAR(256)  NULL,
    ModificadoEnUtc  DATETIME2(0)   NULL,
    RowVer           ROWVERSION     NOT NULL,
    CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Rol CHECK (Rol IN ('ADMIN', 'ANALYST', 'VIEWER')),
    -- Correo siempre en minusculas (comparacion binaria: la intercalacion de la base no distingue mayusculas)
    CONSTRAINT CK_App_Finanzas_Pricing_Usuario_EmailMin
        CHECK (Email COLLATE Latin1_General_BIN2 = LOWER(Email) COLLATE Latin1_General_BIN2),
    CONSTRAINT CK_App_Finanzas_Pricing_Usuario_EmailFmt
        CHECK (Email LIKE '_%@_%._%' AND Email NOT LIKE '% %' AND Email NOT LIKE '%@%@%')
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_App_Finanzas_Pricing_Usuario_Rol')
    CREATE INDEX IX_App_Finanzas_Pricing_Usuario_Rol ON dbo.App_Finanzas_Pricing_Usuario (Activo, Rol)
        INCLUDE (PuedeAprobar);
GO

/* ---------- 2. Log de cambios (solo inserciones) ---------- */
IF OBJECT_ID('dbo.App_Finanzas_Pricing_Usuario_Log', 'U') IS NULL
CREATE TABLE dbo.App_Finanzas_Pricing_Usuario_Log (
    IdLog            BIGINT         IDENTITY(1,1) CONSTRAINT PK_App_Finanzas_Pricing_Usuario_Log PRIMARY KEY,
    Email            NVARCHAR(256)  NOT NULL,      -- usuario afectado
    Campo            NVARCHAR(20)   NOT NULL,      -- ALTA | ROL | ACTIVO | PUEDE_APROBAR
    ValorAnterior    NVARCHAR(50)   NULL,
    ValorNuevo       NVARCHAR(50)   NULL,
    CambiadoPor      NVARCHAR(256)  NOT NULL,
    CambiadoEnUtc    DATETIME2(0)   NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Usuario_Log_Fecha DEFAULT SYSUTCDATETIME(),
    CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Log_Campo CHECK (Campo IN ('ALTA', 'ROL', 'ACTIVO', 'PUEDE_APROBAR'))
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_App_Finanzas_Pricing_Usuario_Log_Email')
    CREATE INDEX IX_App_Finanzas_Pricing_Usuario_Log_Email ON dbo.App_Finanzas_Pricing_Usuario_Log (Email, CambiadoEnUtc DESC);
GO

/* ---------- 3. Seed: administradores iniciales (solo si no existen) ---------- */
DECLARE @seed TABLE (Email NVARCHAR(256) PRIMARY KEY);
INSERT INTO @seed (Email) VALUES
    ('mgalindo@agpglass.com'),
    ('csepulveda@agpglass.com'),
    ('gcaballero@agpglass.com');

-- Aprobadores actuales (solo lectura de Config): quedan con PuedeAprobar = 1
DECLARE @aprob TABLE (Email NVARCHAR(256) PRIMARY KEY);
IF OBJECT_ID('dbo.App_Finanzas_Pricing_Config', 'U') IS NOT NULL
    INSERT INTO @aprob (Email)
    SELECT DISTINCT LOWER(LTRIM(RTRIM(s.value)))
    FROM dbo.App_Finanzas_Pricing_Config c
    CROSS APPLY STRING_SPLIT(REPLACE(ISNULL(c.Valor, ''), ',', ';'), ';') s
    WHERE c.Clave = 'Aprobacion.Aprobadores' AND LTRIM(RTRIM(s.value)) <> '';

DECLARE @nuevos TABLE (Email NVARCHAR(256), Rol NVARCHAR(20), PuedeAprobar BIT);

INSERT INTO dbo.App_Finanzas_Pricing_Usuario (Email, Rol, Activo, PuedeAprobar, CreadoPor)
OUTPUT INSERTED.Email, INSERTED.Rol, INSERTED.PuedeAprobar INTO @nuevos (Email, Rol, PuedeAprobar)
SELECT s.Email, 'ADMIN', 1, CASE WHEN a.Email IS NULL THEN 0 ELSE 1 END, 'script-005'
FROM @seed s
LEFT JOIN @aprob a ON a.Email = s.Email
WHERE NOT EXISTS (SELECT 1 FROM dbo.App_Finanzas_Pricing_Usuario u WHERE u.Email = s.Email);

-- Aprobadores actuales que no son admins del seed: entran como VIEWER con PuedeAprobar = 1
INSERT INTO dbo.App_Finanzas_Pricing_Usuario (Email, Rol, Activo, PuedeAprobar, CreadoPor)
OUTPUT INSERTED.Email, INSERTED.Rol, INSERTED.PuedeAprobar INTO @nuevos (Email, Rol, PuedeAprobar)
SELECT a.Email, 'VIEWER', 1, 1, 'script-005'
FROM @aprob a
WHERE a.Email LIKE '_%@_%._%' AND a.Email NOT LIKE '% %'
  AND NOT EXISTS (SELECT 1 FROM dbo.App_Finanzas_Pricing_Usuario u WHERE u.Email = a.Email);

INSERT INTO dbo.App_Finanzas_Pricing_Usuario_Log (Email, Campo, ValorAnterior, ValorNuevo, CambiadoPor)
SELECT Email, 'ALTA', NULL, Rol + CASE WHEN PuedeAprobar = 1 THEN ' + aprobador' ELSE '' END, 'script-005'
FROM @nuevos;
GO
