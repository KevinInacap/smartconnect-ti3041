# SmartConnect

**Control de acceso residencial · TI3041 · Evaluación Sumativa 4 (Cierre SmartConnect)**

**Integrantes:** Scarlett Williams · Kevin Encina

API RESTful en Django + Django REST Framework para control de accesos residenciales mediante **UID (lector físico simulado)**, **aplicación móvil (JWT)** e **invitaciones temporales con código QR de un solo uso**, con permisos contextuales por rol/terreno, auditoría de duraciones, ordenamiento estable y paginación.

[![Verificar API](https://github.com/KevinInacap/smartconnect-ti3041/actions/workflows/verificar.yml/badge.svg)](https://github.com/KevinInacap/smartconnect-ti3041/actions/workflows/verificar.yml)

[Instalación y ejecución](#instalación-y-ejecución-local) · [Información pública](#1-información-pública-del-proyecto-get-apiinfo) · [Semillas, cuentas, lectores y UIDs](#2-semillas-idempotentes-cuentas-lectores-y-credenciales-rfid) · [Tres medios de acceso](#3-tres-medios-de-control-de-acceso) · [Invitaciones QR y duración](#4-invitaciones-temporales-qr-y-duración-configurable) · [Paginación y ordenamiento](#5-paginación-y-ordenamiento-estable-en-colecciones) · [Producción y variables de entorno](#6-variables-de-entorno-y-despliegue-en-producción)

---

## Instalación y ejecución local

Con **Python 3.12 o 3.13**, abre una terminal en la raíz del proyecto y ejecuta:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```

> Gracias a `WhiteNoise`, tanto Django Admin como Swagger sirven sus archivos estáticos automáticamente incluso con `DEBUG = False`.

Rutas principales:

- **Información pública:** http://127.0.0.1:8000/api/info/
- **Documentación Swagger / OpenAPI:** http://127.0.0.1:8000/api/docs/
- **Panel web de Historial:** http://127.0.0.1:8000/historial/
- **Django Admin:** http://127.0.0.1:8000/admin/

---

## 1. Información pública del proyecto (`GET /api/info/`)

Público (`AllowAny`), sin paginación (`HTTP 200`):

```json
{
  "autor": ["Scarlett Williams", "Kevin Encina"],
  "asignatura": "Programación Back End",
  "proyecto": "SmartConnect",
  "descripcion": "API RESTful para control de accesos residenciales mediante UID, móvil y QR con JWT y permisos contextuales.",
  "version": "1.0"
}
```

---

## 2. Semillas idempotentes, cuentas, lectores y credenciales RFID

El comando `python manage.py seed_demo` es **100% idempotente** (`update_or_create` / `get_or_create` con claves estables). Puede ejecutarse múltiples veces seguidas sin duplicar filas ni lanzar errores:

```powershell
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py seed_demo
```

Conteos exactos tras 1, 2 o más ejecuciones:

- `Persona`: **100** · `Terreno`: **100** · `Vivienda`: **100** · `PuntoAcceso`: **100**
- `Participacion`: **100** · `PermisoPunto`: **100** · `Empleo`: **25**
- `LectorDispositivo`: **4** · `CredencialRFID`: **25** · `Credencial` (legada): **25**
- `Invitacion`: **12** · `Intento`: **45** (30 en Parque Norte + 15 en terrenos ajenos)

### Cuentas de prueba locales (`POST /api/token/`)

| Usuario (`username`) | Contraseña (`password`) | Rol / Escenario | Autoridad y alcance |
|---|---|---|---|
| `demo_duena` | `Duena-TI3041!` | **Propietaria administradora de vivienda (`A-01`)** | Autorizada en `punto 1`; **puede emitir invitaciones QR en `punto 1`** y asignar residentes en `A-01`. Solo ve sus propios intentos e invitaciones. |
| `demo_gestora` | `Gestora-TI3041!` | **Administradora de terreno (`Parque Norte`, `id=1`)** | Administra `Parque Norte`, emite invitaciones, descarga QRs y **configura duraciones** (`terreno` e `invitacion`). No tiene acceso a `Mirador Sur` (`id=2`). |
| `demo_vecina` | `Residente-TI3041!` | **Residente autorizada** (arrendataria en `A-01`) | Entra por `punto 1`, recibe rechazo en `punto 2`, **no** puede emitir invitaciones (`403`). |
| `demo_trabajador` | `Trabajador-TI3041!` | **Trabajadora autorizada sin vivienda** | Empleo en `Parque Norte`, entra por `punto 1`, recibe rechazo en `punto 2`, **no** puede emitir invitaciones (`403`). |
| `demo_comun` | `Comun-TI3041!` | **Usuario común sin autorización** | Sin vivienda, empleo ni permisos. |
| `demo_admin_sur` | `AdminSur-TI3041!` | **Administrador de `Mirador Sur` (`id=2`)** | Administra `Mirador Sur` (aislamiento cruzado frente a `demo_gestora`). |
| `demo_operador` | `Operador-TI3041!` | **Operador global (`is_staff=True`)** | Gestión global de catálogos y lectura global. |

### Dispositivos lectores simulados (`POST /api/accesos/uid/`)

| Punto de acceso (`acceso`) | Nombre del lector | Cabecera `X-Lector-Token` | Estado |
|---|---|---|---|
| **`1`** (`N-01` · Portón principal, Parque Norte) | `Lector Portón Principal N-01` | `LECTOR-NORTE-P1-TOKEN-2026` | Activo |
| **`2`** (`N-02` · Puerta de servicio, Parque Norte) | `Lector Puerta Servicio N-02` | `LECTOR-NORTE-P2-TOKEN-2026` | Activo |
| **`3`** (`S-01` · Vestíbulo, Mirador Sur) | `Lector Vestíbulo Sur S-01` | `LECTOR-SUR-P3-TOKEN-2026` | Activo |
| **`6`** (`N-05` · Portón mantención norte) | `Lector Mantención N-05` | `LECTOR-NORTE-INACTIVO-2026` | Inactivo (`401`) |

### Credenciales RFID de prueba (`CredencialRFID`)

| `uid` | Titular | Estado | Resultado esperado |
|---|---|---|---|
| `UID-ACTIVA-VECINA` | `demo_vecina` | `activa` | **Permitido** en `acceso: 1` (`autorizado`); **Denegado** en `acceso: 2` (`sin_permiso_punto`). |
| `UID-ACTIVA-TRABAJADOR` | `demo_trabajador` | `activa` | **Permitido** en `acceso: 1` (`autorizado`, sin vivienda); **Denegado** en `acceso: 2`. |
| `UID-BLOQUEADA-001` | `demo_vecina` | `bloqueada` | **Denegado** en `acceso: 1` (`credencial_bloqueada`). |
| `UID-INACTIVA-001` | `demo_duena` | `inactiva` | **Denegado** en `acceso: 1` (`credencial_inactiva`). |
| `UID-SIN-PERMISO-P2` | Residente catálogo Norte | `activa` | **Denegado** en `acceso: 2` (`sin_permiso_punto`). |
| `UID-NO-REGISTRADA` | *(Ninguno)* | — | **Denegado** con `persona: null` (`uid_desconocido`). |

---

## 3. Tres medios de control de acceso

1. **Lector físico UID — `POST /api/accesos/uid/`**
   - Sin JWT de residente (un JWT de residente **no** autentica este endpoint). Exige cabecera `X-Lector-Token` de un `LectorDispositivo` activo (`401` si falta o es inválido; `404` si el `acceso` no existe; `403` si el lector pertenece a otra puerta).
   - Cuerpo: `{"uid": "UID-ACTIVA-VECINA", "acceso": 1}`. Responde `HTTP 201` guardando siempre el intento.

2. **Aplicación móvil — `POST /api/accesos/movil/`** *(y compatible `POST /api/accesos/solicitudes/`)*
   - Requiere `Authorization: Bearer <access>`. La persona se obtiene siempre desde `request.user`.
   - Cuerpo: `{"acceso": 1}` (acepta `"punto"` como alias y `"cerca": true` opcional). Responde `HTTP 201`.

3. **Invitación QR de un solo uso — `POST /api/accesos/invitacion/`** *(público con throttling `30/min`)*
   - Cuerpo: `{"codigo_qr": "...", "acceso": 1}`.
   - Usa `transaction.atomic()` + `select_for_update()` (junto a SQLite `IMMEDIATE`) para impedir doble canje concurrente.
   - Si el código es desconocido, vencido, revocado, ya utilizado o de otra puerta (la puerta incorrecta **no consume** la invitación), registra intento denegado (`201`) **sin exponer datos personales del invitado** y sin almacenar nunca el `codigo_qr` completo en `Intento`.
   - Si es válido, marca `utilizada`, registra el intento permitido y devuelve `201` con `intento_id`, `resultado: "permitido"`, `motivo: "Invitación vigente"`, `persona: {"nombre": "...", "tipo": "invitado"}`, `acceso: {"id": ..., "nombre": "..."}` e `invitacion_estado: "utilizada"`.
   - **Consulta opcional sin consumo:** `POST /api/accesos/invitacion/vigencia/` con `{"codigo_qr": "..."}`.

---

## 4. Invitaciones temporales, QR y duración configurable

- **`POST /api/invitaciones/` (JWT):** crea invitación para `{"nombre_invitado": "Camila Soto", "acceso": 1}`. Solo `propietario_administrador` con permiso activo en ese acceso (ej. `demo_duena` en `acceso: 1`) o el administrador del terreno (`demo_gestora`). Rechaza con `400` si el cliente intenta imponer `duracion_minutos` o `vence_en`. Devuelve `201` con `id`, `nombre_invitado`, `acceso`, `duracion_minutos`, `vence_en`, `link_qr` y `codigo_qr`.
- **`GET /api/invitaciones/<id>/qr/` (JWT):** devuelve imagen PNG real (`image/png`) generada con `qrcode` + `Pillow` que codifica exactamente `codigo_qr`. Solo accesible para el solicitante y el administrador del terreno (`403` para cualquier otro usuario autenticado).
- **`PATCH /api/terrenos/<id>/duracion-invitaciones/` (JWT):** exclusivo del administrador de ese terreno (`demo_gestora` en `terreno 1`). Valida entero entre `5` y `1440` minutos, actualiza `duracion_invitacion_minutos` para futuras invitaciones y guarda trazabilidad en `AuditoriaDuracion`.
- **`PATCH /api/invitaciones/<id>/duracion/` (JWT):** exclusivo del administrador del terreno sobre invitaciones `vigentes` (`400` si ya fue utilizada, revocada o vencida). Recalcula `vence_en` manteniendo `emitida_en` y `codigo_qr` intactos, y guarda registro en `AuditoriaDuracion`.
- **`POST /api/invitaciones/<id>/revocar/` (JWT):** permitido solo al solicitante de su invitación o al administrador del terreno (`403` a terceros). Marca la invitación como `revocada`.

---

## 5. Paginación y ordenamiento estable en colecciones

Todas las colecciones usan `PageNumberPagination` (`PAGE_SIZE = 10`, parámetro `?page=1`, `?page=2`, …) y `OrdenEstableFilter` (`OrderingFilter` con desempate automático por `id` / `-id`):

| Endpoint de colección | Campos soportados en `?ordering=` (prefijo `-` para descendente) | Orden por defecto |
|---|---|---|
| `GET /api/personas/` | `id`, `codigo`, `nombre` (ej. `?ordering=nombre`, `?ordering=-nombre`) | `id` |
| `GET /api/terrenos/` | `id`, `codigo`, `nombre`, `duracion_invitacion_minutos` | `id` |
| `GET /api/viviendas/` | `id`, `codigo`, `tipo`, `terreno` | `id` |
| `GET /api/puntos-acceso/` | `id`, `codigo`, `nombre`, `activo`, `terreno` | `id` |
| `GET /api/credenciales/` | `id`, `uid`, `estado`, `creada_en`, `persona` | `id` |
| `GET /api/invitaciones/` | `id`, `nombre_invitado`, `estado`, `emitida_en`, `vence_en`, `duracion_minutos`, `acceso` | `-emitida_en, -id` |
| `GET /api/historial/` | `id`, `fecha`, `permitido`, `medio`, `motivo`, `punto`, `persona` | `-fecha, -id` |

Filtros adicionales combinables en `GET /api/historial/`: `resultado` (`permitido`/`denegado`), `medio` (`uid`, `movil`, `qr`, `app`, `rfid`), `persona`, `punto` (o `acceso`), `terreno`, `fecha`, `fecha_desde`, `fecha_hasta` y `page`.

Las rutas y recursos inexistentes devuelven respuestas JSON limpias con `DEBUG = False` mediante `handler404` y `handler500` en [config/urls.py](config/urls.py).

---

## 6. Variables de entorno y despliegue en producción

Copia [.env.example](.env.example) a `.env` (nunca versionado) y define los valores reales:

| Variable | Uso | Valor local por defecto |
|---|---|---|
| `SECRET_KEY` | Clave criptográfica de Django y firma HMAC | Generada localmente en `.local-secret` |
| `DEBUG` | Modo depuración (`True` / `False`) | `False` |
| `ALLOWED_HOSTS` | Lista separada por comas de hosts permitidos | `127.0.0.1,localhost,[::1]` |
| `CSRF_TRUSTED_ORIGINS` | Orígenes confiables para CSRF | `http://127.0.0.1:8000,http://localhost:8000` |
| `SECURE_PROXY_SSL_HEADER` | Cabecera TLS detrás de proxy inverso | `HTTP_X_FORWARDED_PROTO,https` |
| `SMARTCONNECT_DB` | Ruta de la base SQLite | `db.sqlite3` |
| `SMARTCONNECT_QR_THROTTLE` | Límite de tasa en canje/vigencia QR | `30/min` |

Ejecución en producción Linux con **Gunicorn** + **WhiteNoise**:

```bash
python manage.py migrate --noinput
python manage.py collectstatic --noinput
gunicorn config.wsgi:application --bind 0.0.0.0:8000 --workers 2
```

## Verificación automatizada

```powershell
.\.venv\Scripts\python.exe manage.py test -v 2
.\.venv\Scripts\python.exe manage.py spectacular --validate --fail-on-warn --file esquema.yaml
```
