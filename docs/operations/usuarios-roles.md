# Usuarios y roles de Pricing

Los roles se administran desde la vista **"Usuarios y roles"** del cotizador (solo ADMIN), respaldada por
`dbo.App_Finanzas_Pricing_Usuario` y su historial `dbo.App_Finanzas_Pricing_Usuario_Log`
(script `backend/sql/005_usuarios_roles.sql`, permisos en `backend/sql/manual/005_grants_usuarios_roles.sql`).

## Resolución del rol (Easy Auth), en este orden
1. **`ADMIN_USERS` del entorno = admins de arranque (break-glass).** Siempre ADMIN, aunque la tabla falle, no los
   tenga o los tenga inactivos. Es la puerta de emergencia: mantener 1 o 2 correos de TI.
2. **La tabla**, si `Activo = 1`. Un usuario registrado e inactivo recibe **403** (no cae al paso 3).
3. **Dominio permitido** (`DEFAULT_VIEWER_DOMAINS`, por defecto `agpglass.com`, separados por coma): quien **no** está en
   la tabla y cuyo correo viene de los claims de Easy Auth entra como **VIEWER**. El dominio **nunca** da ANALYST ni ADMIN.
   Coincidencia exacta del dominio (no subdominios ni sufijos).
4. Nada de lo anterior: **403**. Si la tabla no responde (y no es break-glass): **503**.

Con token MSAL (fase futura) los roles siguen viniendo de los app roles de Entra.

`ANALYST_USERS` y `VIEWER_USERS` quedan **obsoletas**: se ignoran y la API deja un warning al arrancar si están
definidas. Se pueden borrar del Web App.

Cache: el rol leído de la tabla se guarda en memoria hasta `ROLE_CACHE_SECONDS` (máximo 60 s) y se invalida al
modificar el usuario. Con varias instancias, las otras ven el cambio en 60 s como máximo.

## Roles
| Rol | Puede |
|---|---|
| VIEWER | ver cotizaciones, fórmulas y solicitudes de aprobación |
| ANALYST | además crear/editar cotizaciones, enviarlas a aprobación, cancelar las propias |
| ADMIN | además eliminar, administrar fórmulas, **usuarios y roles**, `/api/internal/*` |

**Aprobador:** columna `PuedeAprobar` (independiente del rol). Al enviar a aprobación, `AprobadorAsignado` = usuarios
`Activo = 1 AND PuedeAprobar = 1` en ese momento. Al decidir se valida que quien decide sea el aprobador asignado **y**
siga activo con `PuedeAprobar`; si se desactivó, la solicitud se cancela y se reenvía para asignar otro.
La clave `Aprobacion.Aprobadores` de `App_Finanzas_Pricing_Config` queda **obsoleta** (el script 005 solo la leyó para el seed).

## API (solo ADMIN, salvo `/api/me`)
| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/api/me` | correo, rol, fuente del rol (`break_glass`/`tabla`/`dominio`) y si puede aprobar (cualquier usuario con acceso) |
| GET | `/api/admin/usuarios?q=` | lista (incluye inactivos y qué correos son break-glass) |
| POST | `/api/admin/usuarios` | alta `{email, rol, puede_aprobar}` |
| PATCH | `/api/admin/usuarios/{email}` | cambiar `rol`, `activo`, `puede_aprobar` |
| GET | `/api/admin/usuarios/{email}/historial` | cambios del usuario |

Sin borrado físico (no hay `DELETE`). Validaciones: correo con formato válido (se guarda en minúsculas); no se puede
quitar ni degradar al **último ADMIN activo** de la tabla (409); un admin **no puede quitarse su propio** rol de ADMIN ni
desactivarse (403). Cada cambio deja una fila por campo en el log (quién, valor anterior, valor nuevo, cuándo).

## Consultas útiles
```sql
SELECT Email, Rol, Activo, PuedeAprobar, ModificadoPor, ModificadoEnUtc
FROM dbo.App_Finanzas_Pricing_Usuario ORDER BY Activo DESC, Email;

SELECT TOP 100 Email, Campo, ValorAnterior, ValorNuevo, CambiadoPor, CambiadoEnUtc
FROM dbo.App_Finanzas_Pricing_Usuario_Log ORDER BY IdLog DESC;
```
