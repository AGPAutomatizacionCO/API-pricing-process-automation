/*
  ROLLBACK de 003_aprobacion_correos.sql. DESTRUCTIVO: borra las tablas de aprobacion/correo y TODOS sus datos.
  Solo ejecutar a mano, con autorizacion, y tras respaldar. No lo ejecuta ningun workflow.
  El ultimo paso falla si quedan cotizaciones en 'en_aprobacion' o 'aprobada' (pasarlas antes a 'abierta').
*/
DROP TABLE IF EXISTS dbo.App_Finanzas_Pricing_Correo;
DROP TABLE IF EXISTS dbo.App_Finanzas_Pricing_Aprobacion;
DROP TABLE IF EXISTS dbo.App_Finanzas_Pricing_Config;
DROP TABLE IF EXISTS dbo.App_Finanzas_Pricing_Festivo;
ALTER TABLE dbo.App_Finanzas_Pricing_Cotizacion DROP CONSTRAINT CK_App_Finanzas_Pricing_Cotizacion_Estado;
ALTER TABLE dbo.App_Finanzas_Pricing_Cotizacion ADD CONSTRAINT CK_App_Finanzas_Pricing_Cotizacion_Estado
    CHECK (Estado IN ('abierta', 'archivada'));
