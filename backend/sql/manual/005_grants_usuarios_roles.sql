/*
  005_grants_usuarios_roles.sql - EJECUCION MANUAL por TI (NO lo ejecuta ningun workflow).
  Permisos minimos de la Managed Identity de la web app sobre las tablas de 005_usuarios_roles.sql.
  Sin DELETE: no hay borrado fisico de usuarios y el log es solo de inserciones.
*/
GRANT SELECT, INSERT, UPDATE ON dbo.App_Finanzas_Pricing_Usuario     TO [ua-id-b4fa];
GRANT SELECT, INSERT         ON dbo.App_Finanzas_Pricing_Usuario_Log TO [ua-id-b4fa];
GO

/* Revertir:
REVOKE SELECT, INSERT, UPDATE ON dbo.App_Finanzas_Pricing_Usuario     FROM [ua-id-b4fa];
REVOKE SELECT, INSERT         ON dbo.App_Finanzas_Pricing_Usuario_Log FROM [ua-id-b4fa];
*/
