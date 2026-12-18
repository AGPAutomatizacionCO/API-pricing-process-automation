/*
  007_rol_comercial.sql
  Base: agpc-productivity (servidor agpcol). Rol COMERCIAL y "nombres en cotizaciones" (IT, 2026-12-18).
  - Un comercial ve solo las cotizaciones cuyo "Jefe de Proyecto" (columna Pm de la cotizacion) coincide con
    alguno de sus nombres. La coincidencia la calcula la API con NombreClave: sin tildes, en minusculas y con
    los espacios unificados ("Laura  GÓMEZ" = "laura gomez").
  - Cambios: el CHECK de rol acepta COMERCIAL; el log de usuarios acepta el campo NOMBRE y valores de hasta
    200 caracteres; tabla nueva App_Finanzas_Pricing_UsuarioNombre.
  - No modifica la tabla de cotizaciones ni sus datos. Idempotente.
  - Ejecutar ANTES de desplegar la version de la API que trae el rol COMERCIAL.
  - Permisos de la Managed Identity: backend/sql/manual/007_grants_rol_comercial.sql.
*/

/* ---------- 1. Rol COMERCIAL ---------- */
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_App_Finanzas_Pricing_Usuario_Rol'
           AND definition NOT LIKE '%COMERCIAL%')
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario DROP CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Rol;
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_App_Finanzas_Pricing_Usuario_Rol')
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario ADD CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Rol
        CHECK (Rol IN ('ADMIN', 'ANALYST', 'VIEWER', 'COMERCIAL'));
GO

/* ---------- 2. Log de usuarios: campo NOMBRE y valores mas largos ---------- */
IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_App_Finanzas_Pricing_Usuario_Log_Campo'
           AND definition NOT LIKE '%NOMBRE%')
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario_Log DROP CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Log_Campo;
GO
IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_App_Finanzas_Pricing_Usuario_Log_Campo')
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario_Log ADD CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Log_Campo
        CHECK (Campo IN ('ALTA', 'ROL', 'ACTIVO', 'PUEDE_APROBAR', 'NOMBRE'));
GO
IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.App_Finanzas_Pricing_Usuario_Log')
           AND name = 'ValorAnterior' AND max_length < 400)
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario_Log ALTER COLUMN ValorAnterior NVARCHAR(200) NULL;
IF EXISTS (SELECT 1 FROM sys.columns WHERE object_id = OBJECT_ID('dbo.App_Finanzas_Pricing_Usuario_Log')
           AND name = 'ValorNuevo' AND max_length < 400)
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario_Log ALTER COLUMN ValorNuevo NVARCHAR(200) NULL;
GO

/* ---------- 3. Nombres en cotizaciones (nombre -> correo) ---------- */
IF OBJECT_ID('dbo.App_Finanzas_Pricing_UsuarioNombre', 'U') IS NULL
CREATE TABLE dbo.App_Finanzas_Pricing_UsuarioNombre (
    IdNombre     INT            IDENTITY(1,1) CONSTRAINT PK_App_Finanzas_Pricing_UsuarioNombre PRIMARY KEY,
    Email        NVARCHAR(256)  NOT NULL
        CONSTRAINT FK_App_Finanzas_Pricing_UsuarioNombre_Usuario REFERENCES dbo.App_Finanzas_Pricing_Usuario (Email),
    Nombre       NVARCHAR(200)  NOT NULL,      -- como lo escribio el admin (se muestra)
    NombreClave  NVARCHAR(200)  NOT NULL,      -- normalizado por la API (se compara)
    CreadoPor    NVARCHAR(256)  NOT NULL,
    CreadoEnUtc  DATETIME2(0)   NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_UsuarioNombre_Creado DEFAULT SYSUTCDATETIME(),
    -- Un nombre pertenece a un solo correo (comparacion binaria: la clave ya viene normalizada)
    CONSTRAINT UX_App_Finanzas_Pricing_UsuarioNombre_Clave UNIQUE (NombreClave),
    CONSTRAINT CK_App_Finanzas_Pricing_UsuarioNombre_Clave CHECK (LEN(NombreClave) > 0)
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_App_Finanzas_Pricing_UsuarioNombre_Email')
    CREATE INDEX IX_App_Finanzas_Pricing_UsuarioNombre_Email ON dbo.App_Finanzas_Pricing_UsuarioNombre (Email)
        INCLUDE (Nombre, NombreClave);
GO
