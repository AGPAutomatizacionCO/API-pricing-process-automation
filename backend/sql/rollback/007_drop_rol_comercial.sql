/* ROLLBACK de 007_rol_comercial.sql. Solo con autorizacion.
   Antes: desplegar una version de la API sin el rol COMERCIAL y cambiar el rol de los usuarios COMERCIAL
   (el CHECK no se puede restaurar mientras exista alguno). */
DROP TABLE IF EXISTS dbo.App_Finanzas_Pricing_UsuarioNombre;
GO
IF NOT EXISTS (SELECT 1 FROM dbo.App_Finanzas_Pricing_Usuario WHERE Rol = 'COMERCIAL')
BEGIN
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario DROP CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Rol;
    ALTER TABLE dbo.App_Finanzas_Pricing_Usuario ADD CONSTRAINT CK_App_Finanzas_Pricing_Usuario_Rol
        CHECK (Rol IN ('ADMIN', 'ANALYST', 'VIEWER'));
END
GO
/* El campo NOMBRE del log y el ancho de ValorAnterior/ValorNuevo se dejan: el historial ya puede tener filas NOMBRE. */
