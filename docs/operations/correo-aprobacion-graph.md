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

## Enlace del correo y decisión en la app
Desde 2026-12-14 el correo de solicitud lleva **un solo botón**, "Revisar y decidir en Pricing Studio", a
`{App.UrlBase}/?revisar={id_publico}`. Abre Estado de Cotizaciones con la revisión completa de la solicitud
(datos, piezas, Escenarios Base, Análisis Narrativo, Precio Promedio de Mercado) y la barra para aprobar o rechazar.
El correo de resultado ("Ver en Pricing Studio") lleva al mismo enlace.

1. Abrir el enlace (**GET**) solo carga la app. **Ningún GET cambia estado**: Safe Links y otros escáneres pueden
   abrirlo sin efecto. El enlace no lleva token ni vence: sin sesión y permiso no se puede decidir.
2. La decisión es un **POST autenticado** (Easy Auth) a `/api/pricing/aprobaciones/{id}/decision-app`. Decide:
   - el **aprobador asignado** a esa solicitud (`AprobadorAsignado`, fijado al solicitar) que siga activo con
     "Puede aprobar" en Usuarios y roles; o
   - un **ADMIN**, con **comentario obligatorio** (queda en la solicitud y en la auditoría con `via: app-admin`).
   - **Nadie decide su propia solicitud** (ni siendo ADMIN): `APROBACION_PROPIA_DENEGADA` en la auditoría.
   - El rechazo siempre pide comentario. La solicitud debe estar en `pendiente`.
3. `GET /api/pricing/aprobaciones/pendientes` devuelve lo que el usuario puede decidir (aviso "Por decidir" de la app).
4. `GET /api/pricing/cotizaciones` y `/{codigo}` incluyen `aprobacion`: la **última solicitud** de cada cotización
   (quién la envió, a quién, estado, quién decidió, comentario, precios y huella aprobada). La base es la fuente de
   verdad: todos los navegadores ven lo mismo.
5. Los intentos rechazados quedan en `App_Finanzas_Pricing_Auditoria`.

**Correos anteriores (con Aprobar/Rechazar y token).** `aprobacion.html` redirige a `/?revisar={id}`. El POST
`…/decision` con token sigue existiendo por compatibilidad (aprobador asignado + token vigente de un solo uso; tampoco
permite aprobar la propia solicitud), pero la app ya no lo usa. Los correos nuevos no generan token.

## Interruptores en SQL (`dbo.App_Finanzas_Pricing_Config`)
- `Correo.EnvioHabilitado`: `0` (inicial) = los correos se registran como `descartado` y no se envían. `1` = se envían.
- `Correo.Resumen.Destinatarios`: correos separados por `;`. (`Aprobacion.Aprobadores` quedó obsoleta: ver `usuarios-roles.md`.)
- `Aprobacion.TokenHoras`: vigencia del enlace con token de correos anteriores (1 a 720 h). Los correos nuevos no llevan token.
- `Correo.DominiosPermitidos`: cualquier destinatario fuera de estos dominios se rechaza.
- `Correo.Remitente` no se usa: el remitente es `MAIL_SENDER`.

## Endpoints
| Método | Ruta | Quién |
|---|---|---|
| GET | `/api/pricing/aprobadores` | ANALYST — usuarios activos con "Puede aprobar" (opciones de "Para") |
| POST | `/api/pricing/cotizaciones/{codigo}/aprobacion` | ANALYST |
| GET | `/api/pricing/cotizaciones/{codigo}/aprobaciones` | VIEWER |
| GET | `/api/pricing/aprobaciones/{id_publico}` | VIEWER (incluye `puede_decidir`) |
| POST | `/api/pricing/aprobaciones/{id_publico}/decision` | aprobador asignado + token del correo |
| POST | `/api/pricing/aprobaciones/{id_publico}/reenviar` | solicitante, aprobador o ADMIN |
| POST | `/api/pricing/aprobaciones/{id_publico}/cancelar` | solicitante o ADMIN |
| GET | `/api/internal/mail-status` | ADMIN — qué variables faltan (nunca sus valores) |
| POST | `/api/internal/test-mail` `{"to": "..."}` | ADMIN — correo de prueba; devuelve el status de Graph |

### Correo editable en la solicitud (ventana "Enviar a aprobación")

`POST .../aprobacion` acepta, opcionales, los campos que la persona edita antes de enviar:

| Campo | Regla | Si se omite |
|---|---|---|
| `para` (lista) | Cada correo debe ser usuario activo con "Puede aprobar". Queda como aprobador asignado: solo ellos pueden decidir. Máx. 256 caracteres en total. | Todos los aprobadores vigentes |
| `cc` (lista) | Cualquier correo de `Correo.DominiosPermitidos`; se quitan duplicados y los que ya van en `para`. | El solicitante |
| `asunto` | Una línea, máx. 400. | `Aprobacion requerida: {codigo} - {cliente}` |
| `nota` | Texto libre, máx. 2000. Se guarda en el `SnapshotJson` de la solicitud (`nota_solicitante`) y aparece escapada al inicio del correo. | Sin nota |

Errores de destinatarios: 409 con el mensaje para el usuario. "Reenviar" usa los mismos Para, CC y asunto.
La auditoría `APROBACION_SOLICITADA` registra `para`, `cc` y `asunto`.

### Análisis en el correo (Escenarios Base, narrativa, Precio Promedio de Mercado)

El cotizador puede mandar `snapshot.analisis` con lo que se ve en la pestaña Análisis al enviar:

| Clave | Forma | Límite |
|---|---|---|
| `escenarios`, `mercado` | Filas `{tono, celdas}`: 11 celdas de texto (columnas fijas en la API) y un `tono` de la lista blanca de colores | 10 filas, 160 caracteres por celda |
| `escenarios_nota` | Texto (mercado y GM Eq P) | 300 caracteres |
| `narrativa`, `vinetas` | Bloques de segmentos `{t, b}` (texto, negrita) | 12 bloques, 60 segmentos y 3000 caracteres por bloque |

`email_templates.analisis_seguro` lo normaliza al solicitar y otra vez al armar el correo; todo el texto se escapa.
Sin `analisis`, el correo sale como antes. Va después de la tabla de resumen y antes del botón "Revisar y decidir en Pricing Studio".

## Prueba en Azure
1. Desplegar la imagen; en el log de arranque debe salir `Correo por Graph habilitado. Remitente: atcol@agpglass.com.`
2. `GET /api/internal/mail-status` → `configurado: true`, `proceso_activo: true`.
3. `POST /api/internal/test-mail` con un correo `@agpglass.com` → `graph_status: 202` y el correo llega.
4. Con `Correo.EnvioHabilitado=1`, solicitar una aprobación de prueba, revisar la fila en `App_Finanzas_Pricing_Correo`
   y comprobar que abrir el enlace no cambia el estado de la solicitud.
5. Con otro usuario (el aprobador), abrir el botón del correo: debe ver la revisión completa y poder decidir;
   quien envió la solicitud no debe ver los botones de decisión.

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

### Roles de la API
Se administran en la vista "Usuarios y roles" (tabla SQL); ver `usuarios-roles.md`. En el entorno solo queda
`ADMIN_USERS` (admins de arranque, break-glass); `DEFAULT_VIEWER_DOMAINS` quedó obsoleta (el dominio ya no da acceso). El aprobador es quien tenga
`PuedeAprobar` activo en esa vista.

### Credenciales federadas (OIDC) de GitHub
Solo hacen login a Azure el job `deploy` de `cd.yml` (entorno `prod`, o `prod-auto` si `AUTO_DEPLOY_ENABLED=true`) y
`db-migrate.yml` (entorno `prod`). Ningún job sin entorno inicia sesión.
| Credencial (subject) | ¿Se usa? |
|---|---|
| `repo:AGPAutomatizacionCO/API-pricing-process-automation:environment:prod` | Sí (con aprobación de revisores) |
| `...:environment:prod-auto` | Solo si se activa el ADR-001 (`AUTO_DEPLOY_ENABLED=true`). Hoy está apagado: **eliminarla** y recrearla si el ADR se aprueba |
| `...:ref:refs/heads/main` | **No** (el build se movió al job de `prod`): **eliminarla** |

## Foto de perfil en el menú de usuario (`GET /api/me/foto`)

La misma App Registration lee la foto de Microsoft 365 del usuario con sesión para el avatar del menú de usuario.

- **Permiso:** de aplicación `ProfilePhoto.Read.All` (o `User.Read.All`), con consentimiento de administrador en Entra ID.
  No cambia ninguna variable: usa las mismas `GRAPH_*`.
- **Mientras falta el permiso**, Graph responde 403 y la API devuelve 204 (sin foto). La app muestra las iniciales,
  el log registra una advertencia por hora y no se vuelve a consultar Graph durante esa hora. Nada más se ve afectado.
- **Cuando IT otorga el permiso**, la foto aparece sola en máximo una hora, sin desplegar.
- Solo se entrega la foto propia (la ruta no recibe correo). Caché en memoria del servidor: 24 h con foto,
  6 h sin foto, 5 min si Graph no responde. Solo JPEG, PNG, GIF o WebP de hasta 1 MB.
