# Especificación para el frontend: aprobación desde el correo

Destino: repo `AGP-Corp/pricing-process-automation` (HTML vanilla). Contrato de la API en
`docs/operations/correo-aprobacion-graph.md`. Todas las llamadas son al mismo origen (`/api/...`, proxy de nginx),
con la sesión de Easy Auth (`credentials: 'same-origin'`).

## 1. Página `aprobacion.html` (nueva, en la raíz del sitio)

URL que llega en el correo:
`/aprobacion.html?id=<id_publico>&accion=aprobar|rechazar#t=<token>`

### Reglas obligatorias
1. **Al cargar no se cambia nada.** La página solo lee (GET). Safe Links abre el enlace automáticamente: cualquier
   decisión automática al cargar es un defecto bloqueante.
2. Leer el token de `location.hash` (`t=`), guardarlo **solo en memoria** (variable JS; nunca `localStorage`,
   `sessionStorage`, cookies ni logs) y quitarlo de la barra de direcciones de inmediato:
   `history.replaceState(null, '', location.pathname + location.search)`.
3. `accion` solo preselecciona el botón; la decisión exige un **clic explícito** en "Confirmar".
4. No enviar el token en la URL de ninguna petición: va en el body del POST.
5. Mostrar todo dato con `textContent` (nunca `innerHTML` con datos de la API).

### Flujo
1. `GET /api/pricing/aprobaciones/{id}` → mostrar cotización, cliente, programa, PM, piezas, costo total, precio
   mínimo / target, margen, escenario, solicitante, fecha, estado y `enlace_expira_en`.
   - 401 / redirección de login: Easy Auth se encarga; al volver, el fragmento se pierde → mostrar
     "Abre de nuevo el enlace del correo".
   - 403: "No tienes acceso a esta solicitud". 404: "La solicitud no existe".
2. Si `estado != 'pendiente'` → solo mostrar el resultado (quién, cuándo, comentario). Sin botones.
3. Si `puede_decidir == false` → "Solo el aprobador asignado puede decidir". Sin botones.
4. Si falta el token → "Usa el enlace del correo" + botón **Reenviar correo** (`POST .../reenviar`).
5. Botones **Aprobar** / **Rechazar** + caja de comentario (obligatorio al rechazar, máx. 2000) + **Confirmar**:
   `POST /api/pricing/aprobaciones/{id}/decision`
   body `{"decision": "aprobar"|"rechazar", "comentario": "...", "token": "<token>"}`.
   Deshabilitar el botón mientras la petición está en curso (un solo envío).
6. Respuestas:
   | Código | Mostrar |
   |---|---|
   | 200 | Resultado final (aprobada / rechazada). Descartar el token. |
   | 403 | "Enlace inválido o no eres el aprobador asignado." |
   | 409 | "La solicitud cambió; recarga." |
   | 410 | `detail` de la API (enlace usado, vencido o solicitud ya decidida) + botón **Reenviar correo** si sigue pendiente. |
   | 422 | Validación (p. ej. rechazo sin comentario). |

## 2. Cotizador (`pricing_vidrio_laminado_v4_50.html` / `approval.js`)
- "Enviar a aprobación" deja de usar `mailto:` y llama
  `POST /api/pricing/cotizaciones/{codigo}/aprobacion` con
  `{costo_total, precio_min, precio_target, margen_pct, escenario: 'minimo'|'target', huella, snapshot}`
  (mismos valores que hoy arma `approval.js`; `huella` = huella de precios por pieza).
  Requiere que la cotización exista en la API (sincronización de `pricing-api.js` activa).
- Estado y decisión se leen de la API (`GET .../aprobaciones`), no del objeto `aprobacion` local.
- La aprobación ya no se puede hacer desde el cotizador: solo desde `aprobacion.html` con el enlace del correo.
- **No hacer `PUT` de una cotización sin cambios reales**: editar una `aprobada` la devuelve a `abierta`; en
  `en_aprobacion` la API responde 409.
- Bloqueo de descarga de precios: igual que el piloto, pero con el estado `aprobada` de la API.

## 3. Criterios de aceptación (frontend)
- [ ] Abrir el enlace del correo (también con un cliente que siga redirecciones, como Safe Links) no cambia el estado.
- [ ] El token no queda en la barra de direcciones, en el historial, en el almacenamiento del navegador ni en logs.
- [ ] Un usuario distinto del aprobador asignado ve la solicitud pero no puede decidir.
- [ ] Un enlace usado o vencido muestra el mensaje de la API y permite reenviar.
- [ ] El rechazo exige comentario.

## 4. Autoaprobación de un ADMIN (2026-12-16)

`POST /api/pricing/cotizaciones/{codigo}/autoaprobacion` — solo ADMIN. Para que un ADMIN que arma su propia
cotización pueda descargar el PDF de Precio sin esperar a otro aprobador (decisión de IT, 2026-12-16).

- Cuerpo: la misma foto de precios que `/aprobacion` (`precio_min` y `precio_target` > 0, `huella`, `snapshot`)
  más `comentario` obligatorio. Sin `para` / `cc` / `asunto` / `nota`: no se envía correo.
- Solo cotizaciones `abierta` (409 si no). Crea la solicitud ya `aprobada` con Solicitante = aprobador asignado =
  `DecididoPor` = el ADMIN, y deja la cotización `aprobada` con su precio mínimo / target.
- Auditoría: `APROBACION_AUTOAPROBADA` con `via: autoaprobacion-admin`.
- La regla "nadie decide su propia solicitud" no cambia para las solicitudes enviadas a aprobación.
