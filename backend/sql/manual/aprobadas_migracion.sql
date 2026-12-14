/*
  Marca como 'aprobada' las cotizaciones que quedaron aprobadas solo en el navegador antes de la migracion
  a Azure SQL (la API no acepta PATCH estado='aprobada': la aprobacion normal pasa por una solicitud).

  Lo corre UNA VEZ un ADMIN, con la lista de codigos que confirme la duena funcional (Pricing).
  No pongas aqui codigos reales en el repositorio: edita una copia local.

  1. Llena @Codigos y @Admin.
  2. Corre todo: el SELECT final muestra lo que cambiaria y la transaccion termina en ROLLBACK.
  3. Si la vista previa es correcta, cambia ROLLBACK por COMMIT y vuelve a correrlo.

  Solo cambia cotizaciones 'abierta' y no eliminadas. Deja auditoria (APROBACION_MIGRACION) por cada una.
*/
SET XACT_ABORT ON;

DECLARE @Admin NVARCHAR(256) = N'admin@agpglass.com';   -- correo del ADMIN que corre el script
DECLARE @Codigos TABLE (Codigo NVARCHAR(40) PRIMARY KEY);
INSERT INTO @Codigos (Codigo) VALUES
    (N'COT-EJEMPLO-1'),
    (N'COT-EJEMPLO-2');

BEGIN TRANSACTION;

DECLARE @Cambiadas TABLE (Codigo NVARCHAR(40));

UPDATE c
   SET Estado = 'aprobada', ModificadoPor = @Admin, ModificadoEnUtc = SYSUTCDATETIME()
OUTPUT INSERTED.Codigo INTO @Cambiadas (Codigo)
  FROM dbo.App_Finanzas_Pricing_Cotizacion c
  JOIN @Codigos k ON k.Codigo = c.Codigo
 WHERE c.Eliminada = 0 AND c.Estado = 'abierta';

INSERT INTO dbo.App_Finanzas_Pricing_Auditoria (UsuarioEmail, Rol, Evento, Entidad, EntidadId, Resultado, Ip, DetalleJson)
SELECT @Admin, 'ADMIN', 'APROBACION_MIGRACION', 'Cotizacion', Codigo, 'SUCCESS', NULL,
       N'{"motivo":"aprobada antes de la migracion a Azure SQL"}'
  FROM @Cambiadas;

-- Vista previa: cambiadas y las que no se tocaron (no existen, eliminadas o en otro estado).
SELECT k.Codigo,
       CASE WHEN ch.Codigo IS NOT NULL THEN 'marcada aprobada'
            WHEN c.Codigo IS NULL THEN 'no existe'
            WHEN c.Eliminada = 1 THEN 'eliminada: sin cambio'
            ELSE 'estado ' + c.Estado + ': sin cambio' END AS Resultado
  FROM @Codigos k
  LEFT JOIN @Cambiadas ch ON ch.Codigo = k.Codigo
  LEFT JOIN dbo.App_Finanzas_Pricing_Cotizacion c ON c.Codigo = k.Codigo;

ROLLBACK TRANSACTION;   -- cambia a COMMIT TRANSACTION cuando la vista previa este bien
