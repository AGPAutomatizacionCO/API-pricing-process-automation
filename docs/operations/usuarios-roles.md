# Usuarios y roles de Pricing

Los roles se administran desde la vista **"Usuarios y roles"** del cotizador (solo ADMIN), respaldada por
`dbo.App_Finanzas_Pricing_Usuario` y su historial `dbo.App_Finanzas_Pricing_Usuario_Log`
(script `backend/sql/005_usuarios_roles.sql`, permisos en `backend/sql/manual/005_grants_usuarios_roles.sql`).
El rol **COMERCIAL** y sus "nombres en cotizaciones" llegan con `backend/sql/007_rol_comercial.sql` (permisos en
`backend/sql/manual/007_grants_rol_comercial.sql`): **ejecutar ambos antes de desplegar la API que trae el rol.**

## Resolución del rol (Easy Auth), en este orden
1. **`ADMIN_USERS` del entorno = admins de arranque (break-glass).** Siempre ADMIN, aunque la tabla falle, no los
   tenga o los tenga inactivos. Es la puerta de emergencia: mantener 1 o 2 correos de TI.
2. **La tabla**, si `Activo = 1`. Un usuario registrado e inactivo recibe **403** (no cae al paso 3).
3. Nada de lo anterior: **403**. Si la tabla no responde (y no es break-glass): **503**.

Hasta el rol COMERCIAL (2026-12-18), quien no estaba en la tabla entraba como VIEWER por su dominio
(`DEFAULT_VIEWER_DOMAINS`) y veía todas las cotizaciones, también un comercial sin registrar. **El dominio ya no da
acceso**: cada persona tiene que estar en Usuarios y roles. `DEFAULT_VIEWER_DOMAINS` queda obsoleta (warning al arrancar).

Con token MSAL (fase futura) los roles siguen viniendo de los app roles de Entra.

`ANALYST_USERS`, `VIEWER_USERS` y `DEFAULT_VIEWER_DOMAINS` quedan **obsoletas**: se ignoran y la API deja un warning al arrancar si están
definidas. Se pueden borrar del Web App.

Cache: el rol leído de la tabla se guarda en memoria hasta `ROLE_CACHE_SECONDS` (máximo 60 s) y se invalida al
modificar el usuario. Con varias instancias, las otras ven el cambio en 60 s como máximo.

## Roles
| Rol | Puede |
|---|---|
| COMERCIAL | ver **solo sus** cotizaciones (Dashboard y Estado de Cotizaciones), sin costos; nunca "Puede aprobar" |
| VIEWER | ver cotizaciones, fórmulas y solicitudes de aprobación |
| ANALYST | además crear/editar cotizaciones, enviarlas a aprobación, cancelar las propias |
| ADMIN | además eliminar, administrar fórmulas, **usuarios y roles**, `/api/internal/*` |

**Aprobador:** columna `PuedeAprobar` (independiente del rol). Al enviar a aprobación, `AprobadorAsignado` = usuarios
`Activo = 1 AND PuedeAprobar = 1` en ese momento. Al decidir se valida que quien decide sea el aprobador asignado **y**
siga activo con `PuedeAprobar`; si se desactivó, la solicitud se cancela y se reenvía para asignar otro.
La clave `Aprobacion.Aprobadores` de `App_Finanzas_Pricing_Config` queda **obsoleta** (el script 005 solo la leyó para el seed).

## Rol COMERCIAL
El responsable de una cotización es su **Jefe de Proyecto** (`Pm`, texto libre del Excel del Brief). Cada comercial tiene
uno o varios **nombres en cotizaciones** (`dbo.App_Finanzas_Pricing_UsuarioNombre`); una cotización es suya si su `Pm`
coincide con uno de ellos. Se compara la **clave**: sin tildes, en minúsculas y con los espacios unificados
("Laura  GÓMEZ" = "laura gomez"). Un nombre pertenece a un solo correo.

La API filtra y recorta (`app/services/responsables.py`); la app solo oculta pantallas:
- `GET /api/pricing/cotizaciones`: solo las suyas.
- `GET /api/pricing/cotizaciones/{codigo}`: ajena → **404**. Suya → cabecera y piezas del Brief; del snapshot solo
  `savedAt` y, si su última solicitud está aprobada con los mismos precios (`huella`), `documento_precio` (el PDF de Precio).
- `GET /api/pricing/cotizaciones/{codigo}/aprobaciones`: solo de las suyas, sin costo, margen ni snapshot.
- Todo lo demás (crear, editar, enviar a aprobación, decidir, fórmulas, Config): **403**.

Al cambiar el rol de COMERCIAL a otro, sus nombres se liberan (vuelven a "Nombres sin correo").

## API (solo ADMIN, salvo `/api/me`)
| Método | Ruta | Qué hace |
|---|---|---|
| GET | `/api/me` | correo, rol, fuente del rol (`break_glass`/`tabla`) y si puede aprobar (cualquier usuario con acceso) |
| GET | `/api/admin/usuarios?q=` | lista (incluye inactivos y qué correos son break-glass) |
| POST | `/api/admin/usuarios` | alta `{email, rol, puede_aprobar, nombres}` (`nombres`: obligatorio para COMERCIAL) |
| PATCH | `/api/admin/usuarios/{email}` | cambiar `rol`, `activo`, `puede_aprobar` |
| GET | `/api/admin/usuarios/{email}/historial` | cambios del usuario |
| POST | `/api/admin/usuarios/{email}/nombres` | vincular un nombre `{nombre}` a un COMERCIAL (409 si ya es de otro) |
| DELETE | `/api/admin/usuarios/{email}/nombres?nombre=` | desvincular un nombre |
| GET | `/api/admin/nombres-sin-correo` | Jefes de Proyecto de cotizaciones sin comercial (con hasta 3 cotizaciones de ejemplo) |
| GET | `/api/pricing/responsables/claves` | claves vinculadas, sin correos (ADMIN/ANALYST: aviso en el Brief) |

Sin borrado físico (no hay `DELETE`). Validaciones: correo con formato válido (se guarda en minúsculas); no se puede
quitar ni degradar al **último ADMIN activo** de la tabla (409); un admin **no puede quitarse su propio** rol de ADMIN ni
desactivarse (403). Cada cambio deja una fila por campo en el log (quién, valor anterior, valor nuevo, cuándo).

## Consultas útiles
```sql
SELECT Email, Rol, Activo, PuedeAprobar, ModificadoPor, ModificadoEnUtc
FROM dbo.App_Finanzas_Pricing_Usuario ORDER BY Activo DESC, Email;

SELECT TOP 100 Email, Campo, ValorAnterior, ValorNuevo, CambiadoPor, CambiadoEnUtc
FROM dbo.App_Finanzas_Pricing_Usuario_Log ORDER BY IdLog DESC;

SELECT Email, Nombre, NombreClave, CreadoPor, CreadoEnUtc
FROM dbo.App_Finanzas_Pricing_UsuarioNombre ORDER BY Email, Nombre;
```
