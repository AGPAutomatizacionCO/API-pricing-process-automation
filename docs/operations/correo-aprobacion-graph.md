# Correo de aprobación de cotizaciones (Microsoft Graph + Azure SQL)

Estado: código listo con pruebas unitarias (`tests/test_mail_service.py`, `test_mail_worker.py`,
`test_approval_routes.py`, `test_approval_token.py`). **No probado aún contra Graph ni contra la base real.**

## Piezas
| Pieza | Dónde |
|---|---|
| Envío por Graph `sendMail` | `app/services/mail_service.py` — `ClientSecretCredential` con `GRAPH_*`, remitente `MAIL_SENDER` |
| Estados, solicitudes y token del enlace | `app/services/approval_repository.py` — tablas de `sql/003_*.sql` y `sql/004_*.sql` |
| Plantillas HTML (todo dato escapado) | `app/services/email_templates.py` |
| Proceso en segundo plano | `app/services/mail_worker.py` — envía la bandeja de salida y encola el resumen diario |
| Endpoints | `app/api/routes/approval_routes.py` |
| Contrato para el frontend | `docs/development/spec-frontend-aprobacion.md` |

Los correos se insertan en `dbo.App_Finanzas_Pricing_Correo` en la **misma transacción** que el cambio de estado;
el proceso los envía después. Un fallo de Graph no bloquea la aprobación: queda en `Estado='error'` con `UltimoError`
y `GraphRequestId`.

## Requisitos del Web App
- **Always On = activado** (Configuración → General). El proceso de correos es un ciclo dentro de la API: si App Service
  descarga el sitio por inactividad, el ciclo se detiene y **ni la bandeja de salida ni el resumen de las 7:00 salen**
  hasta que alguien abra la aplicación. Always On no existe en el plan F1/Free: requiere B1 o superior.
- Variables (App Service → Variables de entorno):
  - `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET`, `MAIL_SENDER` (ya configuradas por TI).
  - `MAIL_WORKER_ENABLED=true` (sin ella no sale ningún correo automático).
  - **No** crear `AZURE_CLIENT_ID` / `AZURE_TENANT_ID` / `AZURE_CLIENT_SECRET` como app settings: rompen la Managed
    Identity de SQL. (Las variables `AZURE_*` de GitHub Actions son otra cosa: solo las usa el pipeline para OIDC.)
- Zona horaria: el contenedor corre en UTC. El resumen usa `zoneinfo` con **`America/Bogota` explícito**
  (`Correo.Resumen.ZonaHoraria`); el paquete `tzdata` va en `requirements.txt` y el `Dockerfile` falla al construir si
  la zona no carga. No hace falta `WEBSITE_TIME_ZONE` ni `TZ`.

## Enlaces del correo y Defender Safe Links
Safe Links (y otros escáneres) abren los enlaces del correo automáticamente. Por eso:
1. Abrir un enlace (**GET**) solo carga `aprobacion.html`. **Ningún GET cambia estado** (no existe ruta GET de decisión).
2. La decisión es un **POST autenticado** a `/api/pricing/aprobaciones/{id}/decision` que exige:
   - usuario autenticado (Easy Auth) que sea el **aprobador asignado** a esa solicitud (`AprobadorAsignado`, fijado al
     solicitar; el rol de la app no da permiso de aprobar);
   - el **token del enlace**: 256 bits aleatorios, se guarda solo su SHA-256, **de un solo uso** (se borra en la misma
     sentencia que registra la decisión) y **con expiración** (`Aprobacion.TokenHoras`, 72 h por defecto);
   - la solicitud en `pendiente`.
3. El token va en el **fragmento** (`#t=…`), que el navegador no envía a servidores, proxies ni logs.
4. Cada envío del correo genera un token nuevo e invalida el anterior. `POST …/reenviar` vuelve a mandar el correo
   (útil si el enlace venció). Los intentos rechazados quedan en `App_Finanzas_Pricing_Auditoria`.

Por qué un token opaco guardado como hash y no un token firmado (HMAC/JWT): da las mismas garantías de no
falsificación, y además permite un solo uso e invalidación inmediata (reenviar, cancelar) sin manejar otro secreto.

## Interruptores en SQL (`dbo.App_Finanzas_Pricing_Config`)
- `Correo.EnvioHabilitado`: `0` (inicial) = los correos se registran como `descartado` y no se envían. `1` = se envían.
- `Aprobacion.Aprobadores`, `Correo.Resumen.Destinatarios`: correos separados por `;`.
- `Aprobacion.TokenHoras`: vigencia del enlace (1 a 720 h).
- `Correo.DominiosPermitidos`: cualquier destinatario fuera de estos dominios se rechaza.
- `Correo.Remitente` no se usa: el remitente es `MAIL_SENDER`.

## Endpoints
| Método | Ruta | Quién |
|---|---|---|
| POST | `/api/pricing/cotizaciones/{codigo}/aprobacion` | ANALYST |
| GET | `/api/pricing/cotizaciones/{codigo}/aprobaciones` | VIEWER |
| GET | `/api/pricing/aprobaciones/{id_publico}` | VIEWER (incluye `puede_decidir`) |
| POST | `/api/pricing/aprobaciones/{id_publico}/decision` | aprobador asignado + token del correo |
| POST | `/api/pricing/aprobaciones/{id_publico}/reenviar` | solicitante, aprobador o ADMIN |
| POST | `/api/pricing/aprobaciones/{id_publico}/cancelar` | solicitante o ADMIN |
| GET | `/api/internal/mail-status` | ADMIN — qué variables faltan (nunca sus valores) |
| POST | `/api/internal/test-mail` `{"to": "..."}` | ADMIN — correo de prueba; devuelve el status de Graph |

## Prueba en Azure
1. Desplegar la imagen; en el log de arranque debe salir `Correo por Graph habilitado. Remitente: atcol@agpglass.com.`
2. `GET /api/internal/mail-status` → `configurado: true`, `proceso_activo: true`.
3. `POST /api/internal/test-mail` con un correo `@agpglass.com` → `graph_status: 202` y el correo llega.
4. Con `Correo.EnvioHabilitado=1`, solicitar una aprobación de prueba, revisar la fila en `App_Finanzas_Pricing_Correo`
   y comprobar que abrir el enlace no cambia el estado de la solicitud.

## Seguimiento
```sql
SELECT TOP 50 IdCorreo, Tipo, Estado, Intentos, Para, Asunto, UltimoError, GraphRequestId, CreadoEnUtc, EnviadoEnUtc
FROM dbo.App_Finanzas_Pricing_Correo ORDER BY IdCorreo DESC;
```
Un correo que quede en `enviando` (caída del contenedor en pleno envío) no se reintenta solo, para no duplicar:
revisar en el buzón de enviados de `MAIL_SENDER` y, si no salió, `UPDATE ... SET Estado = 'pendiente'`.

## Seguridad del despliegue
### Easy Auth
- `/api/*` y `/auth/me` **no** van en `excludedPaths` (ver `runbook-primer-despliegue.md` §3). Sin Easy Auth en la ruta,
  `x-ms-client-principal` podría falsificarse: nginx lo reenvía tal cual.
- Con `EASY_AUTH_ENABLED=true`, una petición sin ese header recibe 401. El usuario local de desarrollo solo existe con
  `EASY_AUTH_ENABLED=false`, `APP_ENV=local` y fuera de App Service (`WEBSITE_SITE_NAME` ausente).
- `WEBSITE_AUTH_PRESERVE_URL_FRAGMENT=true`: conserva el `#t=` del enlace del correo tras el login de Easy Auth.

### Roles de la API (app settings)
Listas de correos **separadas por coma** (sin espacios significativos, sin comillas, mayúsculas indiferentes). Si un
correo aparece en varias, gana el rol mayor. Quien no esté en ninguna recibe 403 en toda la API.
```
ADMIN_USERS=correo1@agpglass.com,correo2@agpglass.com
ANALYST_USERS=correo3@agpglass.com,correo4@agpglass.com
VIEWER_USERS=correo5@agpglass.com
```
| Rol | Puede |
|---|---|
| VIEWER | ver cotizaciones, fórmulas y solicitudes de aprobación |
| ANALYST | además crear/editar cotizaciones, enviarlas a aprobación, cancelar las propias |
| ADMIN | además eliminar, administrar fórmulas, cancelar cualquiera, `/api/internal/*` |

Aprobar no depende del rol: solo el aprobador asignado (`Aprobacion.Aprobadores` al solicitar), que debe estar en
alguna lista (al menos VIEWER) para poder entrar a la API. `ACCESS_POLICY_ENABLED` debe quedar en `true` (con `false`
todo usuario autenticado sería ADMIN).

### Credenciales federadas (OIDC) de GitHub
Solo hacen login a Azure el job `deploy` de `cd.yml` (entorno `prod`, o `prod-auto` si `AUTO_DEPLOY_ENABLED=true`) y
`db-migrate.yml` (entorno `prod`). Ningún job sin entorno inicia sesión.
| Credencial (subject) | ¿Se usa? |
|---|---|
| `repo:AGPAutomatizacionCO/API-pricing-process-automation:environment:prod` | Sí (con aprobación de revisores) |
| `...:environment:prod-auto` | Solo si se activa el ADR-001 (`AUTO_DEPLOY_ENABLED=true`). Hoy está apagado: **eliminarla** y recrearla si el ADR se aprueba |
| `...:ref:refs/heads/main` | **No** (el build se movió al job de `prod`): **eliminarla** |
