/*
  003_grants_aprobacion_correos.sql — EJECUCION MANUAL por TI (NO lo ejecuta ningun workflow).
  Permisos minimos de la Managed Identity de la web app sobre las tablas de 003_aprobacion_correos.sql.
  Base: agpc-productivity (servidor agpcol). Aplicado por TI el 2026-12-11 (identidad ua-id-b4fa, ya existente).
  El correo NO usa esta identidad: sale por Graph con la App Registration pricing-process-automation-mail.
*/
GRANT SELECT, INSERT, UPDATE ON dbo.App_Finanzas_Pricing_Aprobacion TO [ua-id-b4fa];
GRANT SELECT, INSERT, UPDATE ON dbo.App_Finanzas_Pricing_Correo     TO [ua-id-b4fa];
GRANT SELECT                 ON dbo.App_Finanzas_Pricing_Config     TO [ua-id-b4fa];  -- se cambia desde SQL por TI
GRANT SELECT                 ON dbo.App_Finanzas_Pricing_Festivo    TO [ua-id-b4fa];
GO

/* Revertir:
REVOKE SELECT, INSERT, UPDATE ON dbo.App_Finanzas_Pricing_Aprobacion FROM [ua-id-b4fa];
REVOKE SELECT, INSERT, UPDATE ON dbo.App_Finanzas_Pricing_Correo     FROM [ua-id-b4fa];
REVOKE SELECT                 ON dbo.App_Finanzas_Pricing_Config     FROM [ua-id-b4fa];
REVOKE SELECT                 ON dbo.App_Finanzas_Pricing_Festivo    FROM [ua-id-b4fa];
*/
