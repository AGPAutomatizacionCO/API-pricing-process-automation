/*
  007_grants_rol_comercial.sql - EJECUCION MANUAL por TI (NO lo ejecuta ningun workflow).
  Permisos minimos de la Managed Identity de la web app sobre la tabla nueva de 007_rol_comercial.sql.
  DELETE: quitar un nombre de un comercial borra su fila (el cambio queda en App_Finanzas_Pricing_Usuario_Log).
*/
GRANT SELECT, INSERT, DELETE ON dbo.App_Finanzas_Pricing_UsuarioNombre TO [ua-id-b4fa];
GO

/* Revertir:
REVOKE SELECT, INSERT, DELETE ON dbo.App_Finanzas_Pricing_UsuarioNombre FROM [ua-id-b4fa];
*/
