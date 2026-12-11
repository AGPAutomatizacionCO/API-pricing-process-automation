# Correo de aprobación de cotizaciones (Microsoft Graph + Azure SQL)

Estado: código listo con pruebas unitarias (`tests/test_mail_service.py`, `test_mail_worker.py`,
`test_approval_routes.py`). **No probado aún contra Graph ni contra la base real.**

## Piezas
| Pieza | Dónde |
|---|---|
| Envío por Graph `sendMail` | `app/services/mail_service.py` — `ClientSecretCredential` con `GRAPH_*`, remitente `MAIL_SENDER` |
| Estados y solicitudes de aprobación | `app/services/approval_repository.py` — tablas de `sql/003_aprobacion_correos.sql` |
| Plantillas HTML (todo dato escapado) | `app/services/email_templates.py` |
| Proceso en segundo plano | `app/services/mail_worker.py` — envía la bandeja de salida y encola el resumen diario |
| Endpoints | `app/api/routes/approval_routes.py` |

Los correos se insertan en `dbo.App_Finanzas_Pricing_Correo` en la **misma transacción** que el cambio de estado;
el proceso los envía después. Un fallo de Graph no bloquea la aprobación: queda en `Estado='error'` con `UltimoError`
y `GraphRequestId`.

## Variables de entorno (App Service)
`GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET`, `MAIL_SENDER` (ya configuradas por TI) y
`MAIL_WORKER_ENABLED=true` (nueva; sin ella no sale ningún correo automático).
**No** crear `AZURE_CLIENT_ID` / `AZURE_TENANT_ID` / `AZURE_CLIENT_SECRET`: rompen la Managed Identity de SQL.

## Interruptores en SQL (`dbo.App_Finanzas_Pricing_Config`)
- `Correo.EnvioHabilitado`: `0` (inicial) = los correos se registran como `descartado` y no se envían. `1` = se envían.
- `Aprobacion.Aprobadores`, `Correo.Resumen.Destinatarios`: correos separados por `;`.
- `Correo.DominiosPermitidos`: cualquier destinatario fuera de estos dominios se rechaza.
- `Correo.Remitente` no se usa: el remitente es `MAIL_SENDER`.

## Endpoints
| Método | Ruta | Rol |
|---|---|---|
| POST | `/api/pricing/cotizaciones/{codigo}/aprobacion` | ANALYST |
| GET | `/api/pricing/cotizaciones/{codigo}/aprobaciones` | VIEWER |
| GET | `/api/pricing/aprobaciones/{id_publico}` | VIEWER (incluye `puede_decidir`) |
| POST | `/api/pricing/aprobaciones/{id_publico}/decision` | aprobador configurado (`aprobar` / `rechazar` + comentario) |
| POST | `/api/pricing/aprobaciones/{id_publico}/cancelar` | solicitante o ADMIN |
| GET | `/api/internal/mail-status` | ADMIN — qué variables faltan (nunca sus valores) |
| POST | `/api/internal/test-mail` `{"to": "..."}` | ADMIN — correo de prueba; devuelve el status de Graph |

## Prueba en Azure
1. Desplegar la imagen; en el log de arranque debe salir `Correo por Graph habilitado. Remitente: atcol@agpglass.com.`
2. `GET /api/internal/mail-status` → `configurado: true`.
3. `POST /api/internal/test-mail` con un correo `@agpglass.com` → `graph_status: 202` y el correo llega.
4. Con `Correo.EnvioHabilitado=1`, solicitar una aprobación de prueba y revisar la fila en `App_Finanzas_Pricing_Correo`.

## Seguimiento
```sql
SELECT TOP 50 IdCorreo, Tipo, Estado, Intentos, Para, Asunto, UltimoError, GraphRequestId, CreadoEnUtc, EnviadoEnUtc
FROM dbo.App_Finanzas_Pricing_Correo ORDER BY IdCorreo DESC;
```
Un correo que quede en `enviando` (caída del contenedor en pleno envío) no se reintenta solo, para no duplicar:
revisar en el buzón de enviados de `MAIL_SENDER` y, si no salió, `UPDATE ... SET Estado = 'pendiente'`.

## Pendiente
- Página `aprobacion.html` en el frontend (destino de los botones Aprobar / Rechazar del correo).
- Que el frontend llame a `POST .../aprobacion` en lugar del `mailto:` del piloto, y deje de hacer `PUT` de
  cotizaciones sin cambios reales (editar una `aprobada` la devuelve a `abierta`).
