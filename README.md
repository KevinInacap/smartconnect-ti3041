# SmartConnect

**Control de acceso residencial · TI3041 · Unidad 3 · Semillas, control de accesos e historial**

Una persona puede administrar una casa en Parque Norte, arrendar un departamento en Mirador Sur y tener permiso para entrar por un único portón. SmartConnect conserva cada relación por separado para poder responder tres preguntas: quién puede asignar residentes, por dónde puede ingresar una persona y qué ocurrió en cada intento.

[![Verificar API](https://github.com/KevinInacap/smartconnect-ti3041/actions/workflows/verificar.yml/badge.svg)](https://github.com/KevinInacap/smartconnect-ti3041/actions/workflows/verificar.yml)

[Instalación y ejecución](#instalación-y-ejecución-local) · [Semillas idempotentes y cuentas de prueba](#semillas-idempotentes-y-cuentas-de-prueba) · [Control de accesos e historial](#control-de-accesos-e-historial-paginado) · [Modelo de datos](#modelo-de-datos) · [Referencia de la API](#referencia-de-la-api)

---

## Instalación y ejecución local

Con **Python 3.12 o 3.13** instalado en el equipo, abre una terminal en la raíz del repositorio y ejecuta:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000 --insecure
```

> En Windows también puedes iniciar con doble clic sobre [Iniciar SmartConnect.cmd](<Iniciar SmartConnect.cmd>). El flag `--insecure` permite que Django sirva localmente los archivos estáticos de Swagger y Django Admin con `DEBUG = False`.

Rutas principales con el servidor encendido:

- **URL base para Apidog:** `http://127.0.0.1:8000`
- **Swagger / OpenAPI interactivo:** http://127.0.0.1:8000/api/docs/
- **Panel web de Historial:** http://127.0.0.1:8000/historial/
- **Django Admin:** http://127.0.0.1:8000/admin/

---

## Semillas idempotentes y cuentas de prueba

El comando `python manage.py seed_demo` puebla datos ficticios reconocibles y relaciones válidas usando claves estables (`update_or_create` / `get_or_create`):

- **100 personas** (`Persona`), **100 terrenos** (`Terreno`), **100 viviendas** (`Vivienda`) y **100 puntos de acceso** (`PuntoAcceso`).
- **100 participaciones** en viviendas (`Participacion`), **100 permisos por punto** (`PermisoPunto`), **25 empleos** (`Empleo`) y **25 credenciales RFID** (`Credencial`).
- **45 intentos de acceso históricos** (`Intento`): **30 intentos variados en Parque Norte** (terreno de `demo_gestora`, equivalentes a 3 páginas de 10 resultados) y **15 intentos en Mirador Sur y otros terrenos** no administrados por ella.

### Cómo verificar que `seed_demo` es 100% idempotente

Ejecuta `seed_demo` dos veces seguidas y comprueba que los conteos permanecen idénticos sin duplicados ni errores:

```powershell
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py seed_demo
.\.venv\Scripts\python.exe manage.py shell -c "from residencial.models import Persona, Terreno, Vivienda, PuntoAcceso, Participacion, PermisoPunto, Intento; print({m.__name__: m.objects.count() for m in [Persona, Terreno, Vivienda, PuntoAcceso, Participacion, PermisoPunto, Intento]})"
```

Resultado esperado tras una, dos o más ejecuciones:

```text
{'Persona': 100, 'Terreno': 100, 'Vivienda': 100, 'PuntoAcceso': 100, 'Participacion': 100, 'PermisoPunto': 100, 'Intento': 45}
```

### Cuentas de prueba locales (`seed_demo`)

| Usuario (`username`) | Contraseña (`password`) | Escenario / Rol | Vínculo territorial | Puntos autorizados (ID) | Puntos denegados para probar (ID) |
|---|---|---|---|---|---|
| `demo_vecina` | `Residente-TI3041!` | **a) Residente autorizada** (arrendataria de `A-01`) | Vivienda `A-01` en Parque Norte (`id=1`) | `1` (`N-01` · Portón principal) | `2` (`N-02` · Puerta de servicio, `sin_permiso_punto`), `6` (`N-05`, `punto_inactivo`) |
| `demo_trabajador` | `Trabajador-TI3041!` | **b) Trabajadora autorizada sin vivienda** | Empleo en Parque Norte (`id=1`), **sin vivienda** | `1` (`N-01` · Portón principal) | `2` (`N-02` · Puerta de servicio, `sin_permiso_punto`), `3` (`S-01`, `sin_vinculo_territorial`) |
| `demo_gestora` | `Gestora-TI3041!` | **c) Administradora de terreno** | Administra solo Parque Norte (`id=1`); **no** administra Mirador Sur (`id=2`) | — | `1`, `2` (`sin_permiso_punto`), `3` (`sin_vinculo_territorial`) |
| `demo_comun` | `Comun-TI3041!` | **d) Usuario común sin autorización** | Ficha de Persona (`id=7`) sin vivienda, empleo ni permisos | Ninguno | `1` (`N-01`), `2` (`N-02`), `3` (`S-01`) (`sin_vinculo_territorial`) |
| `demo_duena` | `Duena-TI3041!` | **e) Propietaria administradora de vivienda** (no de terreno) | `propietario_administrador` en `A-01` y arrendataria en `S-02` | `1` (`N-01` · Portón principal) | `2` (`N-02` · Puerta de servicio, `sin_permiso_punto`) |
| `demo_admin_sur` | `AdminSur-TI3041!` | Administrador de otro terreno (Mirador Sur) | Administra Mirador Sur (`id=2`) | — | `1` (`sin_vinculo_territorial`), `3` (`sin_permiso_punto`) |
| `demo_residente` | `VecinoSur-TI3041!` | Residente de Mirador Sur sin intentos previos | `propietario_administrador` en `S-02` (`id=2`) | Ninguno | `1` (`sin_vinculo_territorial`), `3` (`sin_permiso_punto`) |
| `demo_operador` | `Operador-TI3041!` | Operador global del catálogo y lector RFID (`is_staff=True`) | Alcance global | Tarjeta RFID `DEMO-RFID-LUZ` en `1` | Tarjeta no registrada en `1` (`credencial_desconocida`) |

> Opcionalmente, `python manage.py seed_demo --aula` habilita también las cuentas de demostración de clase `aula_scarlett` (`Scarlett-Aula-TI3041!`) y `aula_kevin` (`Kevin-Aula-TI3041!`).

---

## Control de accesos e historial paginado

### 1. Registrar intento de acceso: `POST /api/accesos/solicitudes/`

Requiere `Authorization: Bearer <access>` de una cuenta vinculada a una `Persona`. El servidor identifica **siempre** a la persona desde `request.user` (ignorando cualquier `persona`, `fecha`, `permitido` o `resultado` enviado por el cliente), verifica que el punto exista (`404` si no existe) y esté habilitado (`activo=True`), evalúa permisos vigentes, guarda tanto intentos permitidos como denegados y responde `HTTP 201`:

```json
{
  "punto": 1,
  "medio": "app",
  "cerca": true
}
```

> `medio` toma `"app"` por defecto y `cerca` toma `true` si se omiten, por lo que `{"punto": 1}` (o `{"acceso": 1}`) también es válido desde Apidog.

Ejemplo de respuesta `HTTP 201`:

```json
{
  "id": 46,
  "fecha": "2026-12-03T00:30:00-03:00",
  "punto": 1,
  "terreno": 1,
  "persona": 6,
  "medio": "app",
  "permitido": true,
  "resultado": "permitido",
  "motivo": "autorizado",
  "huella": ""
}
```

> Nota: el campo `permitido` es booleano (`true` / `false`), `resultado` devuelve `"permitido"` o `"denegado"`, y `motivo` detalla la causa exacta (`autorizado`, `sin_permiso_punto`, `sin_vinculo_territorial`, `fuera_de_proximidad`, `punto_inactivo`, `credencial_desconocida`, `credencial_inactiva`). Cualquier intento de modificar o borrar el historial (`PUT`, `PATCH`, `DELETE` en `/api/historial/` o `/api/historial/{id}/`) responde `HTTP 403`.

### 2. Consultar historial: `GET /api/historial/`

El servidor aplica **primero** el alcance de permisos del usuario autenticado (ningún filtro puede ampliar lo que el usuario tiene derecho a ver), luego los filtros combinables, ordena del más reciente al más antiguo desempatando por ID (`order_by("-fecha", "-id")`) y pagina de **10 en 10** (`PageNumberPagination`, `PAGE_SIZE = 10`).

- **Residente o trabajador (`demo_vecina`, `demo_trabajador`, `demo_comun`):** solo ve sus propios intentos.
- **Propietario administrador de vivienda (`demo_duena`):** solo ve sus propios intentos (administrar una vivienda **no** otorga acceso al historial del terreno).
- **Administrador de terreno (`demo_gestora`):** ve únicamente los intentos de los terrenos que administra (`Parque Norte`, sin acceso a `Mirador Sur`).
- **Operador (`demo_operador`):** lectura global.

#### Query params exactos disponibles en `GET /api/historial/`

| Query param | Tipo / Valores aceptados | Descripción | Ejemplo en Apidog |
|---|---|---|---|
| `page` | Entero (`>= 1`) | Número de página (10 resultados por página) | `?page=2` |
| `resultado` | `permitido` o `denegado` (también `true` / `false`) | Filtra por decisión del intento | `?resultado=denegado` |
| `persona` | Entero (`>= 1`) | Filtra por ID de `Persona` dentro del alcance visible | `?persona=6` |
| `punto` | Entero (`>= 1`) | Filtra por ID de `PuntoAcceso` | `?punto=1` |
| `acceso` | Entero (`>= 1`) | Alias equivalente de `punto` por comodidad | `?acceso=2` |
| `terreno` | Entero (`>= 1`) | Filtra por ID de `Terreno` | `?terreno=1` |
| `fecha_desde` | Fecha `AAAA-MM-DD` | Límite inferior inclusivo (hora de Chile continental) | `?fecha_desde=2026-03-05` |
| `fecha_hasta` | Fecha `AAAA-MM-DD` | Límite superior inclusivo (hora de Chile continental) | `?fecha_hasta=2026-03-20` |
| `fecha` | Fecha `AAAA-MM-DD` | Filtra por un día exacto | `?fecha=2026-03-10` |

Ejemplo combinando filtros y paginación:

```text
GET http://127.0.0.1:8000/api/historial/?resultado=permitido&punto=1&fecha_desde=2026-03-01&fecha_hasta=2026-03-30&page=2
```

---

## Modelo de datos

El ER de la implementación se divide en dos vistas que comparten **Persona** y **Terreno**. Las etiquetas indican las cardinalidades. **PK** identifica la clave primaria, **FK** una referencia y **UQ** una restricción de unicidad.

### Residencia y administración

![Diagrama ER de cuentas, personas, terrenos, viviendas, empleos y participaciones](docs/diagramas/residencia.svg)

Cada vivienda pertenece a un solo terreno. Una persona puede administrar varios terrenos y cada terreno tiene una administradora o administrador responsable. La relación muchos a muchos entre persona y vivienda se materializa en **Participación**. El par persona–vivienda es único y su rol puede ser propietario administrador, propietario, arrendatario o conviviente. **Empleo** conserva el vínculo laboral aunque la persona carezca de vivienda.

### Autorización y trazabilidad

![Diagrama ER de credenciales RFID, permisos por punto e intentos de acceso](docs/diagramas/accesos.svg)

Cada punto pertenece a un terreno e incluye el indicador booleano `activo` para habilitar o deshabilitar el acceso físico. **Permiso por punto** vincula una persona con un punto concreto e incorpora `activo` para controlar su vigencia. La autorización requiere un vínculo territorial vigente (residencia, empleo o administración) y un permiso activo para ese punto.

```mermaid
flowchart TD
    JWT["Solicitud POST /api/accesos/solicitudes/"] --> T{"¿Token JWT válido?"}
    T -->|No| R401["401 · requiere sesión"]
    T -->|Sí| P{"¿Usuario vinculado a Persona?"}
    P -->|No| R403["403 · requiere ficha de Persona"]
    P -->|Sí| E{"¿Existe el PuntoAcceso?"}
    E -->|No| R404["404 · punto no existe"]
    E -->|Sí| H{"¿Punto activo?"}
    H -->|No| D["201 · Guardar intento denegado"]
    H -->|Sí| C{"¿Proximidad válida?"}
    C -->|No| D
    C -->|Sí| V{"¿Vínculo con el terreno<br/>(vivienda, empleo o admin)?"}
    V -->|No| D
    V -->|Sí| G{"¿PermisoPunto activo<br/>para persona y punto?"}
    G -->|No| D
    G -->|Sí| A["201 · Guardar intento permitido"]
    classDef ok fill:#e0f4ee,stroke:#186556,color:#143c33
    classDef stop fill:#fff0eb,stroke:#9a402a,color:#632d20
    class A ok
    class R401,R403,R404,D stop
```

Fuentes editables de los diagramas y migraciones: [residencia.dot](docs/diagramas/residencia.dot), [accesos.dot](docs/diagramas/accesos.dot), [0001_initial.py](residencial/migrations/0001_initial.py) y [0002_permisopunto_activo_puntoacceso_activo.py](residencial/migrations/0002_permisopunto_activo_puntoacceso_activo.py).

---

## Referencia de la API

El registro y el inicio de sesión son públicos. Las rutas de negocio requieren `Authorization: Bearer <access>`.

| Ruta bajo `/api/` | Alcance |
|---|---|
| `usuarios/` | `POST` crea una cuenta estándar con `username` y `password`. |
| `token/` y `token/refresh/` | `POST` inicia sesión o renueva el access JWT. |
| `personas/` | El operador gestiona el catálogo. Cada persona puede consultar su propia ficha. |
| `terrenos/` | El operador mantiene los terrenos. Administradores, residentes y trabajadores consultan los vinculados. |
| `viviendas/` | El operador y el administrador del terreno mantienen viviendas. Los residentes consultan las que les corresponden. |
| `puntos-acceso/` | El operador y el administrador del terreno mantienen los puntos (`codigo`, `nombre`, `activo`). Las personas vinculadas ven los de su terreno. |
| `viviendas/{id}/asignaciones/` | `POST` asigna un rol (`arrendatario` o `conviviente`). `GET` devuelve los vínculos visibles. |
| `accesos/solicitudes/` | `POST` registra intento de acceso identificando a la persona desde `request.user` (o `uid` RFID desde cuenta operadora). |
| `historial/` y `historial/{id}/` | `GET` consulta el historial paginado (`PAGE_SIZE = 10`) con filtros combinables y alcance estricto. Métodos de escritura devuelven `403`. |

## Pruebas automatizadas

```powershell
.\.venv\Scripts\python.exe manage.py test -v 2
.\.venv\Scripts\python.exe manage.py spectacular --validate --fail-on-warn --file esquema.yaml
```
