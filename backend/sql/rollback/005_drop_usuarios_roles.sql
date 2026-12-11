/* ROLLBACK de 005_usuarios_roles.sql. DESTRUCTIVO: borra usuarios, roles e historial. Solo con autorizacion.
   Antes de ejecutarlo, confirmar que ADMIN_USERS del entorno tiene al menos un admin (break-glass). */
DROP TABLE IF EXISTS dbo.App_Finanzas_Pricing_Usuario_Log;
DROP TABLE IF EXISTS dbo.App_Finanzas_Pricing_Usuario;
