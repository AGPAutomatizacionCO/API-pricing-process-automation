/*
  003_aprobacion_correos.sql
  Base: agpc-productivity (servidor agpcol). Requiere 001_pricing_schema.sql aplicado.
  Aprobacion de cotizaciones + correos por Microsoft Graph (sendMail) desde la API.
  Idempotente. Aplicado manualmente por TI el 2026-12-11 (Query editor del portal).
*/

/* ---------- 1. Estados nuevos en Cotizacion ---------- */
IF EXISTS (SELECT 1 FROM sys.check_constraints
           WHERE name = 'CK_App_Finanzas_Pricing_Cotizacion_Estado'
             AND definition NOT LIKE '%en[_]aprobacion%')
BEGIN
    ALTER TABLE dbo.App_Finanzas_Pricing_Cotizacion DROP CONSTRAINT CK_App_Finanzas_Pricing_Cotizacion_Estado;
    ALTER TABLE dbo.App_Finanzas_Pricing_Cotizacion ADD CONSTRAINT CK_App_Finanzas_Pricing_Cotizacion_Estado
        CHECK (Estado IN ('abierta', 'en_aprobacion', 'aprobada', 'archivada'));
END
GO

/* ---------- 2. Aprobacion: una fila por cada solicitud ---------- */
IF OBJECT_ID('dbo.App_Finanzas_Pricing_Aprobacion', 'U') IS NULL
CREATE TABLE dbo.App_Finanzas_Pricing_Aprobacion (
    IdAprobacion     INT              IDENTITY(1,1) CONSTRAINT PK_App_Finanzas_Pricing_Aprobacion PRIMARY KEY,
    IdPublico        UNIQUEIDENTIFIER NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Aprobacion_IdPub DEFAULT NEWID(), -- va en los enlaces del correo (no secuencial)
    IdCotizacion     INT              NOT NULL
        CONSTRAINT FK_App_Finanzas_Pricing_Aprobacion_Cotizacion REFERENCES dbo.App_Finanzas_Pricing_Cotizacion (IdCotizacion),
    Estado           NVARCHAR(20)     NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Aprobacion_Estado DEFAULT 'pendiente',
    Solicitante      NVARCHAR(256)    NOT NULL,
    SolicitadoEnUtc  DATETIME2(0)     NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Aprobacion_Solic DEFAULT SYSUTCDATETIME(),
    AprobadorAsignado NVARCHAR(256)   NOT NULL,            -- tomado de Config al solicitar
    DecididoPor      NVARCHAR(256)    NULL,
    DecididoEnUtc    DATETIME2(0)     NULL,
    Comentario       NVARCHAR(2000)   NULL,
    -- Foto de precios al solicitar (lo que se muestra en el correo y lo que se aprueba)
    CostoTotal       DECIMAL(18,4)    NULL,
    PrecioMin        DECIMAL(18,4)    NULL,
    PrecioTarget     DECIMAL(18,4)    NULL,
    MargenPct        DECIMAL(9,4)     NULL,
    Escenario        NVARCHAR(20)     NULL,                -- 'minimo' | 'target'
    HuellaPrecios    NVARCHAR(128)    NULL,                -- huella de precios por pieza (approval.js)
    SnapshotJson     NVARCHAR(MAX)    NOT NULL,
    RowVer           ROWVERSION       NOT NULL,
    CONSTRAINT CK_App_Finanzas_Pricing_Aprobacion_Estado
        CHECK (Estado IN ('pendiente', 'aprobada', 'rechazada', 'cancelada', 'migracion')),
    CONSTRAINT CK_App_Finanzas_Pricing_Aprobacion_Json CHECK (ISJSON(SnapshotJson) = 1),
    CONSTRAINT CK_App_Finanzas_Pricing_Aprobacion_Decision
        CHECK (Estado IN ('pendiente', 'migracion') OR (DecididoPor IS NOT NULL AND DecididoEnUtc IS NOT NULL))
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Aprobacion_IdPublico')
    CREATE UNIQUE INDEX UX_App_Finanzas_Pricing_Aprobacion_IdPublico ON dbo.App_Finanzas_Pricing_Aprobacion (IdPublico);
-- Solo una solicitud pendiente por cotizacion
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Aprobacion_Pendiente')
    CREATE UNIQUE INDEX UX_App_Finanzas_Pricing_Aprobacion_Pendiente ON dbo.App_Finanzas_Pricing_Aprobacion (IdCotizacion)
        WHERE Estado = 'pendiente';
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_App_Finanzas_Pricing_Aprobacion_Resumen')
    CREATE INDEX IX_App_Finanzas_Pricing_Aprobacion_Resumen ON dbo.App_Finanzas_Pricing_Aprobacion (Estado, SolicitadoEnUtc)
        INCLUDE (IdCotizacion, DecididoEnUtc, AprobadorAsignado);
GO

/* ---------- 3. Correo: bandeja de salida + registro de envios (Graph) ---------- */
IF OBJECT_ID('dbo.App_Finanzas_Pricing_Correo', 'U') IS NULL
CREATE TABLE dbo.App_Finanzas_Pricing_Correo (
    IdCorreo         BIGINT          IDENTITY(1,1) CONSTRAINT PK_App_Finanzas_Pricing_Correo PRIMARY KEY,
    Tipo             NVARCHAR(30)    NOT NULL,
    IdAprobacion     INT             NULL
        CONSTRAINT FK_App_Finanzas_Pricing_Correo_Aprobacion REFERENCES dbo.App_Finanzas_Pricing_Aprobacion (IdAprobacion),
    FechaClave       DATE            NULL,                 -- dia del resumen (hora Colombia)
    Remitente        NVARCHAR(256)   NOT NULL,
    Para             NVARCHAR(1000)  NOT NULL,             -- separados por ';'
    Cc               NVARCHAR(1000)  NULL,
    Asunto           NVARCHAR(400)   NOT NULL,
    Estado           NVARCHAR(20)    NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Correo_Estado DEFAULT 'pendiente',
    Intentos         INT             NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Correo_Intentos DEFAULT 0,
    UltimoError      NVARCHAR(2000)  NULL,
    GraphRequestId   NVARCHAR(100)   NULL,                 -- header request-id de Graph, para soporte
    CreadoEnUtc      DATETIME2(0)    NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Correo_Creado DEFAULT SYSUTCDATETIME(),
    EnviadoEnUtc     DATETIME2(0)    NULL,
    CONSTRAINT CK_App_Finanzas_Pricing_Correo_Tipo
        CHECK (Tipo IN ('solicitud_aprobacion', 'resultado_aprobacion', 'resumen_diario')),
    CONSTRAINT CK_App_Finanzas_Pricing_Correo_Estado
        CHECK (Estado IN ('pendiente', 'enviando', 'enviado', 'error', 'descartado')),
    CONSTRAINT CK_App_Finanzas_Pricing_Correo_Ref
        CHECK ((Tipo = 'resumen_diario' AND FechaClave IS NOT NULL) OR (Tipo <> 'resumen_diario' AND IdAprobacion IS NOT NULL))
);
GO

-- Un solo resumen por dia (evita duplicados aunque haya varias instancias de la API)
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Correo_Resumen')
    CREATE UNIQUE INDEX UX_App_Finanzas_Pricing_Correo_Resumen ON dbo.App_Finanzas_Pricing_Correo (FechaClave)
        WHERE Tipo = 'resumen_diario';
-- Un solo correo de cada tipo por solicitud de aprobacion
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_App_Finanzas_Pricing_Correo_Aprobacion')
    CREATE UNIQUE INDEX UX_App_Finanzas_Pricing_Correo_Aprobacion ON dbo.App_Finanzas_Pricing_Correo (IdAprobacion, Tipo)
        WHERE IdAprobacion IS NOT NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_App_Finanzas_Pricing_Correo_Cola')
    CREATE INDEX IX_App_Finanzas_Pricing_Correo_Cola ON dbo.App_Finanzas_Pricing_Correo (Estado, CreadoEnUtc);
GO

/* ---------- 4. Config: aprobador y destinatarios sin tocar codigo ---------- */
IF OBJECT_ID('dbo.App_Finanzas_Pricing_Config', 'U') IS NULL
CREATE TABLE dbo.App_Finanzas_Pricing_Config (
    Clave            NVARCHAR(100)   NOT NULL CONSTRAINT PK_App_Finanzas_Pricing_Config PRIMARY KEY,
    Valor            NVARCHAR(1000)  NULL,
    Descripcion      NVARCHAR(400)   NULL,
    ModificadoPor    NVARCHAR(256)   NULL,
    ModificadoEnUtc  DATETIME2(0)    NOT NULL CONSTRAINT DF_App_Finanzas_Pricing_Config_Mod DEFAULT SYSUTCDATETIME()
);
GO

-- Valores iniciales (solo si la clave no existe; no pisa cambios hechos despues)
INSERT INTO dbo.App_Finanzas_Pricing_Config (Clave, Valor, Descripcion, ModificadoPor)
SELECT v.Clave, v.Valor, v.Descripcion, 'script-003'
FROM (VALUES
    ('Aprobacion.Aprobadores',        'mgalindo@agpglass.com', 'Correos que pueden aprobar/rechazar, separados por ;'),
    ('Correo.EnvioHabilitado',        '0',                     'Interruptor general: 0 = la API registra el correo pero NO lo envia'),
    ('Correo.Remitente',              NULL,                    'Buzon remitente para Graph sendMail (lo define TI)'),
    ('Correo.DominiosPermitidos',     'agpglass.com',          'Solo se envia a estos dominios, separados por ;'),
    ('Correo.Resumen.Destinatarios',  'mgalindo@agpglass.com', 'Destinatarios del resumen diario, separados por ;'),
    ('Correo.Resumen.Hora',           '07:00',                 'Hora local del resumen diario (HH:mm)'),
    ('Correo.Resumen.ZonaHoraria',    'SA Pacific Standard Time', 'Zona horaria (Colombia, UTC-5)'),
    ('Correo.Resumen.DiasHabiles',    '1,2,3,4,5',             'Dias ISO en que sale el resumen (1 = lunes)'),
    ('Correo.Resumen.ExcluirFestivos','0',                     '1 = no envia en fechas de App_Finanzas_Pricing_Festivo'),
    ('Correo.Resumen.DiasSinMovimiento', '7',                  'N dias sin cambios para listar cotizaciones abiertas (A CONFIRMAR con Maria)'),
    ('App.UrlBase',                   'https://pricing-process-automation-hcbugtgqd4c4guak.brazilsouth-01.azurewebsites.net', 'URL usada en los enlaces del correo')
) AS v (Clave, Valor, Descripcion)
WHERE NOT EXISTS (SELECT 1 FROM dbo.App_Finanzas_Pricing_Config c WHERE c.Clave = v.Clave);
GO

/* ---------- 5. Festivos (opcional, para el resumen diario) ---------- */
IF OBJECT_ID('dbo.App_Finanzas_Pricing_Festivo', 'U') IS NULL
CREATE TABLE dbo.App_Finanzas_Pricing_Festivo (
    Fecha        DATE          NOT NULL CONSTRAINT PK_App_Finanzas_Pricing_Festivo PRIMARY KEY,
    Descripcion  NVARCHAR(200) NULL
);
GO
