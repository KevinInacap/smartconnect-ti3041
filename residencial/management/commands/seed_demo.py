import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from residencial.models import (
    Credencial,
    CredencialRFID,
    Empleo,
    Intento,
    Invitacion,
    LectorDispositivo,
    Participacion,
    PermisoPunto,
    Persona,
    PuntoAcceso,
    Terreno,
    Vivienda,
)

ZONA_CHILE = ZoneInfo("America/Santiago")

TOKEN_LECTOR_PUNTO_1 = "LECTOR-NORTE-P1-TOKEN-2026"
TOKEN_LECTOR_PUNTO_2 = "LECTOR-NORTE-P2-TOKEN-2026"
TOKEN_LECTOR_PUNTO_3 = "LECTOR-SUR-P3-TOKEN-2026"

CUENTAS_DEMO = [
    ("operador", "Alex Operaciones", "demo_operador", "Operador-TI3041!", True),
    ("gestora", "Inés Rojas", "demo_gestora", "Gestora-TI3041!", False),
    ("duena", "Alba Soto", "demo_duena", "Duena-TI3041!", False),
    ("residente", "Darío Vega", "demo_residente", "VecinoSur-TI3041!", False),
    ("trabajador", "Luz Mora", "demo_trabajador", "Trabajador-TI3041!", False),
    ("vecina", "Elena Vidal", "demo_vecina", "Residente-TI3041!", False),
    ("comun", "Mateo Silva", "demo_comun", "Comun-TI3041!", False),
    ("admin-sur", "Bruno Pizarro", "demo_admin_sur", "AdminSur-TI3041!", False),
]

NOMBRES_CATALOGO = [
    "Camila", "Sebastián", "Valentina", "Matías", "Francisca", "Benjamín",
    "Catalina", "Vicente", "Javiera", "Martín", "Fernanda", "Joaquín",
    "Constanza", "Diego", "Antonia", "Nicolás", "Isidora", "Tomás",
    "Florencia", "Lucas", "Sofía", "Gabriel", "Josefa", "Ignacio",
]

APELLIDOS_CATALOGO = [
    "Muñoz", "Rojas", "Díaz", "Pérez", "Soto", "Contreras",
    "Silva", "Martínez", "Sepúlveda", "Morales", "Rodríguez", "López",
    "Fuentes", "Hernández", "Torres", "Araya", "Flores", "Espinoza",
    "Valenzuela", "Castillo", "Tapia", "Reyes", "Gutiérrez", "Castro",
]

PREFIJOS_TERRENO = [
    "Condominio Los Alerces",
    "Parque Cordillera",
    "Mirador del Valle",
    "Jardines del Sur",
    "Altos del Bosque",
    "Portal Andino",
    "Brisas del Maipo",
    "Lomas de Peñalolén",
]


def cuenta_con_ficha(codigo, nombre, username, password, *, staff=False):
    persona, _ = Persona.objects.update_or_create(codigo=codigo, defaults={"nombre": nombre})
    cuenta, creada = get_user_model().objects.get_or_create(username=username)
    if creada:
        if persona.cuenta_id is not None:
            raise CommandError(f"La ficha {codigo} ya pertenece a otra cuenta.")
        cuenta.set_password(password)
        cuenta.is_staff = staff
        cuenta.is_active = True
        cuenta.save(update_fields=["password", "is_staff", "is_active"])
        persona.cuenta = cuenta
        persona.save(update_fields=["cuenta"])
    elif persona.cuenta_id != cuenta.pk:
        raise CommandError(f"La cuenta {username} ya existe fuera de la semilla.")
    return persona, creada


def registrar_intento_historico(*, persona, punto, medio, huella, permitido, motivo, fecha):
    existente = Intento.objects.filter(
        persona=persona,
        punto=punto,
        medio=medio,
        huella=huella,
        permitido=permitido,
        motivo=motivo,
        fecha=fecha,
    ).first()
    if existente is not None:
        return existente, False
    nuevo = Intento.objects.create(
        persona=persona,
        punto=punto,
        medio=medio,
        huella=huella,
        permitido=permitido,
        motivo=motivo,
    )
    Intento.objects.filter(pk=nuevo.pk).update(fecha=fecha)
    return nuevo, True


def registrar_invitacion_historica(*, codigo_qr, solicitante, nombre_invitado, acceso, duracion, emitida, estado):
    vence = emitida + timedelta(minutes=duracion)
    usada = emitida + timedelta(minutes=10) if estado == Invitacion.Estado.UTILIZADA else None
    inv, creada = Invitacion.objects.get_or_create(
        codigo_qr=codigo_qr,
        defaults={
            "solicitante": solicitante,
            "nombre_invitado": nombre_invitado,
            "acceso": acceso,
            "duracion_minutos": duracion,
            "vence_en": vence,
            "estado": estado,
            "usada_en": usada,
        },
    )
    if creada:
        Invitacion.objects.filter(pk=inv.pk).update(emitida_en=emitida, vence_en=vence, usada_en=usada)
    return inv, creada


class Command(BaseCommand):
    help = "Puebla ~100 registros idempotentes por tabla maestra, lectores, credenciales RFID, invitaciones e historial."

    def add_arguments(self, parser):
        parser.add_argument(
            "--aula",
            action="store_true",
            help="Añade las cuentas de clase con claves públicas de ejemplo para el servidor local.",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        clave_forzada = os.environ.get("SMARTCONNECT_DEMO_PASSWORD")
        nuevos = []
        personas = {}

        # 1. Personas con cuenta para los escenarios de evaluación (8 personas)
        for codigo, nombre, username, clave_fija, es_staff in CUENTAS_DEMO:
            clave = clave_forzada or clave_fija
            persona, creada = cuenta_con_ficha(codigo, nombre, username, clave, staff=es_staff)
            if creada:
                nuevos.append(username)
            personas[codigo] = persona

        # Completar hasta 100 registros en Persona (92 personas de catálogo adicionales)
        personas_catalogo = []
        for indice in range(9, 101):
            codigo = f"persona-{indice:03d}"
            nombre_pila = NOMBRES_CATALOGO[(indice - 9) % len(NOMBRES_CATALOGO)]
            apellido_1 = APELLIDOS_CATALOGO[((indice - 9) // 3) % len(APELLIDOS_CATALOGO)]
            apellido_2 = APELLIDOS_CATALOGO[(indice * 5) % len(APELLIDOS_CATALOGO)]
            nombre = f"{nombre_pila} {apellido_1} {apellido_2}"
            ficha, _ = Persona.objects.update_or_create(codigo=codigo, defaults={"nombre": nombre})
            personas_catalogo.append(ficha)

        # 2. Terrenos: 100 registros (norte administrado por gestora; sur y demás por otros administradores)
        norte, _ = Terreno.objects.update_or_create(
            codigo="norte",
            defaults={
                "nombre": "Parque Norte",
                "administrador": personas["gestora"],
                "duracion_invitacion_minutos": 30,
            },
        )
        sur, _ = Terreno.objects.update_or_create(
            codigo="sur",
            defaults={
                "nombre": "Mirador Sur",
                "administrador": personas["admin-sur"],
                "duracion_invitacion_minutos": 30,
            },
        )
        terrenos_extra = []
        for indice in range(3, 101):
            codigo = f"terreno-{indice:03d}"
            prefijo = PREFIJOS_TERRENO[(indice - 3) % len(PREFIJOS_TERRENO)]
            encargado = personas_catalogo[(indice - 3) % 40]
            terreno_item, _ = Terreno.objects.update_or_create(
                codigo=codigo,
                defaults={
                    "nombre": f"{prefijo} {indice:03d}",
                    "administrador": encargado,
                    "duracion_invitacion_minutos": 30,
                },
            )
            terrenos_extra.append(terreno_item)

        # 3. Viviendas: 100 registros con códigos únicos y reconocibles
        casa, _ = Vivienda.objects.update_or_create(
            terreno=norte,
            codigo="A-01",
            defaults={"tipo": Vivienda.Tipo.CASA},
        )
        depto, _ = Vivienda.objects.update_or_create(
            terreno=sur,
            codigo="S-02",
            defaults={"tipo": Vivienda.Tipo.DEPTO},
        )
        viviendas_norte_extra = []
        for num in range(2, 10):
            tipo = Vivienda.Tipo.CASA if num % 2 == 0 else Vivienda.Tipo.DEPTO
            viv, _ = Vivienda.objects.update_or_create(
                terreno=norte,
                codigo=f"A-{num:02d}",
                defaults={"tipo": tipo},
            )
            viviendas_norte_extra.append(viv)

        viviendas_sur_extra = []
        for num in range(3, 11):
            tipo = Vivienda.Tipo.DEPTO if num % 2 == 0 else Vivienda.Tipo.CASA
            viv, _ = Vivienda.objects.update_or_create(
                terreno=sur,
                codigo=f"S-{num:02d}",
                defaults={"tipo": tipo},
            )
            viviendas_sur_extra.append(viv)

        viviendas_catalogo = []
        for idx in range(82):
            terreno_dest = terrenos_extra[idx]
            tipo = Vivienda.Tipo.CASA if idx % 2 == 0 else Vivienda.Tipo.DEPTO
            viv, _ = Vivienda.objects.update_or_create(
                terreno=terreno_dest,
                codigo=f"V-{idx + 3:03d}",
                defaults={"tipo": tipo},
            )
            viviendas_catalogo.append(viv)

        # 4. Puntos de acceso: 100 registros (incluyendo N-01 autorizado, N-02 sin permiso y N-05 inactivo)
        principal, _ = PuntoAcceso.objects.update_or_create(
            terreno=norte,
            codigo="N-01",
            defaults={"nombre": "Portón principal", "activo": True},
        )
        servicio, _ = PuntoAcceso.objects.update_or_create(
            terreno=norte,
            codigo="N-02",
            defaults={"nombre": "Puerta de servicio", "activo": True},
        )
        vestibulo_sur, _ = PuntoAcceso.objects.update_or_create(
            terreno=sur,
            codigo="S-01",
            defaults={"nombre": "Vestíbulo", "activo": True},
        )
        peatonal_norte, _ = PuntoAcceso.objects.update_or_create(
            terreno=norte,
            codigo="N-03",
            defaults={"nombre": "Acceso peatonal norte", "activo": True},
        )
        vehicular_norte, _ = PuntoAcceso.objects.update_or_create(
            terreno=norte,
            codigo="N-04",
            defaults={"nombre": "Portón estacionamiento norte", "activo": True},
        )
        mantencion_norte, _ = PuntoAcceso.objects.update_or_create(
            terreno=norte,
            codigo="N-05",
            defaults={"nombre": "Portón mantención norte", "activo": False},
        )
        vehicular_sur, _ = PuntoAcceso.objects.update_or_create(
            terreno=sur,
            codigo="S-P02",
            defaults={"nombre": "Portón vehicular sur", "activo": True},
        )
        puntos_catalogo = []
        for idx in range(93):
            terreno_dest = terrenos_extra[idx]
            pto, _ = PuntoAcceso.objects.update_or_create(
                terreno=terreno_dest,
                codigo=f"P-{idx + 3:03d}",
                defaults={"nombre": f"Portón principal {terreno_dest.codigo}", "activo": True},
            )
            puntos_catalogo.append(pto)

        # 5. Participaciones en viviendas: 100 registros
        # demo_duena es propietario_administrador de A-01 -> tiene autoridad para crear invitaciones en punto 1
        for codigo, vivienda, rol in [
            ("duena", casa, Participacion.Rol.ADMIN),
            ("vecina", casa, Participacion.Rol.ARRENDATARIO),
            ("duena", depto, Participacion.Rol.ARRENDATARIO),
            ("residente", depto, Participacion.Rol.ADMIN),
        ]:
            Participacion.objects.update_or_create(
                persona=personas[codigo],
                vivienda=vivienda,
                defaults={"rol": rol},
            )

        viviendas_para_poblar = viviendas_norte_extra + viviendas_sur_extra + viviendas_catalogo[:80]
        roles_ciclo = [
            Participacion.Rol.ADMIN,
            Participacion.Rol.ARRENDATARIO,
            Participacion.Rol.PROPIETARIO,
            Participacion.Rol.CONVIVIENTE,
        ]
        for idx, viv in enumerate(viviendas_para_poblar):
            ficha = personas_catalogo[idx % len(personas_catalogo)]
            rol = roles_ciclo[idx % len(roles_ciclo)]
            Participacion.objects.update_or_create(
                persona=ficha,
                vivienda=viv,
                defaults={"rol": rol},
            )

        # 6. Empleos: trabajador sin vivienda en Parque Norte + personal en otros terrenos
        Empleo.objects.get_or_create(persona=personas["trabajador"], terreno=norte)
        for idx in range(24):
            ficha_emp = personas_catalogo[60 + idx]
            terreno_emp = sur if idx < 4 else terrenos_extra[idx - 4]
            Empleo.objects.get_or_create(persona=ficha_emp, terreno=terreno_emp)

        # 7. Permisos por punto: 100 registros (demo_duena, demo_trabajador y demo_vecina activos en punto 1)
        for codigo in ["duena", "trabajador", "vecina"]:
            PermisoPunto.objects.update_or_create(
                persona=personas[codigo],
                punto=principal,
                defaults={"activo": True},
            )
        for idx in range(8):
            PermisoPunto.objects.update_or_create(
                persona=personas_catalogo[idx],
                punto=principal,
                defaults={"activo": True},
            )
            PermisoPunto.objects.update_or_create(
                persona=personas_catalogo[idx],
                punto=peatonal_norte,
                defaults={"activo": True},
            )
        for idx in range(8, 16):
            PermisoPunto.objects.update_or_create(
                persona=personas_catalogo[idx],
                punto=vestibulo_sur,
                defaults={"activo": True},
            )
        for idx in range(73):
            ficha_perm = personas_catalogo[16 + (idx % 76)]
            pto_perm = puntos_catalogo[idx]
            PermisoPunto.objects.update_or_create(
                persona=ficha_perm,
                punto=pto_perm,
                defaults={"activo": True},
            )

        # 8. Lectores simulados (LectorDispositivo) con X-Lector-Token conocidos
        for token_plano, pto_lector, nombre_lector, estado_lector in [
            (TOKEN_LECTOR_PUNTO_1, principal, "Lector Portón Principal N-01", True),
            (TOKEN_LECTOR_PUNTO_2, servicio, "Lector Puerta Servicio N-02", True),
            (TOKEN_LECTOR_PUNTO_3, vestibulo_sur, "Lector Vestíbulo Sur S-01", True),
            ("LECTOR-NORTE-INACTIVO-2026", mantencion_norte, "Lector Mantención N-05", False),
        ]:
            LectorDispositivo.objects.update_or_create(
                clave_dispositivo=LectorDispositivo.hash_token(token_plano),
                defaults={"acceso": pto_lector, "nombre": nombre_lector, "activo": estado_lector},
            )

        # 9. Credenciales RFID para endpoint /api/accesos/uid/ y colección /api/credenciales/ (25 registros)
        for uid_demo, pers_demo, estado_demo in [
            ("UID-ACTIVA-TRABAJADOR", personas["trabajador"], CredencialRFID.Estado.ACTIVA),
            ("UID-ACTIVA-VECINA", personas["vecina"], CredencialRFID.Estado.ACTIVA),
            ("UID-BLOQUEADA-001", personas["vecina"], CredencialRFID.Estado.BLOQUEADA),
            ("UID-INACTIVA-001", personas["duena"], CredencialRFID.Estado.INACTIVA),
            ("UID-SIN-PERMISO-P2", personas_catalogo[0], CredencialRFID.Estado.ACTIVA),
        ]:
            CredencialRFID.objects.update_or_create(
                uid=uid_demo,
                defaults={"persona": pers_demo, "estado": estado_demo},
            )
        estados_ciclo = [
            CredencialRFID.Estado.ACTIVA,
            CredencialRFID.Estado.ACTIVA,
            CredencialRFID.Estado.BLOQUEADA,
            CredencialRFID.Estado.INACTIVA,
        ]
        for idx in range(20):
            CredencialRFID.objects.update_or_create(
                uid=f"UID-CATALOGO-{idx + 1:03d}",
                defaults={
                    "persona": personas_catalogo[idx + 1],
                    "estado": estados_ciclo[idx % len(estados_ciclo)],
                },
            )

        # Credenciales legadas por huella HMAC (compatibilidad con /api/accesos/solicitudes/)
        Credencial.objects.update_or_create(
            huella=Credencial.identificar("DEMO-RFID-LUZ"),
            defaults={"persona": personas["trabajador"], "activa": True},
        )
        for idx in range(24):
            Credencial.objects.update_or_create(
                huella=Credencial.identificar(f"DEMO-RFID-{idx + 2:03d}"),
                defaults={"persona": personas_catalogo[idx], "activa": idx != 23},
            )

        # 10. Invitaciones de ejemplo idempotentes (12 registros en Parque Norte -> 2 páginas en /api/invitaciones/)
        estados_inv = [
            Invitacion.Estado.UTILIZADA,
            Invitacion.Estado.VENCIDA,
            Invitacion.Estado.REVOCADA,
        ]
        for idx in range(1, 13):
            instante_emision = datetime(2026, 3, idx, 10 + (idx % 6), 15, 0, tzinfo=ZONA_CHILE)
            registrar_invitacion_historica(
                codigo_qr=f"SEED_QR_DEMO_NORTE_{idx:03d}_TOKEN_FIJO_IDEMPOTENTE",
                solicitante=personas["duena"] if idx % 2 == 1 else personas["gestora"],
                nombre_invitado=f"Invitado Demo {idx:02d}",
                acceso=principal,
                duracion=30,
                emitida=instante_emision,
                estado=estados_inv[idx % len(estados_inv)],
            )

        # 11. Cuentas opcionales de aula (--aula)
        if options["aula"]:
            kevin, creado = cuenta_con_ficha(
                "aula-kevin", "Kevin (aula)", "aula_kevin", "Kevin-Aula-TI3041!", staff=True
            )
            if creado:
                lectura = Permission.objects.filter(
                    content_type__app_label="residencial",
                    codename__in=[
                        "view_persona",
                        "view_terreno",
                        "view_vivienda",
                        "view_puntoacceso",
                        "view_participacion",
                        "view_intento",
                    ],
                )
                kevin.cuenta.user_permissions.add(*lectura)
            scarlett, _ = cuenta_con_ficha(
                "aula-scarlett", "Scarlett (aula)", "aula_scarlett", "Scarlett-Aula-TI3041!"
            )
            for persona, rol in [
                (kevin, Participacion.Rol.ADMIN),
                (scarlett, Participacion.Rol.ARRENDATARIO),
            ]:
                Participacion.objects.update_or_create(
                    persona=persona,
                    vivienda=casa,
                    defaults={"rol": rol},
                )
            PermisoPunto.objects.update_or_create(
                persona=scarlett,
                punto=principal,
                defaults={"activo": True},
            )
            self.stdout.write("Cuentas de clase: aula_kevin (operador) y aula_scarlett (arrendataria).")

        # 12. Historial determinista e idempotente (30 en Parque Norte + 15 en terrenos ajenos = 45 intentos)
        plantilla_norte = [
            (personas["vecina"], principal, "app", "", True, "autorizado"),
            (personas["vecina"], servicio, "app", "", False, "sin_permiso_punto"),
            (personas["trabajador"], principal, "app", "", True, "autorizado"),
            (personas["trabajador"], servicio, "app", "", False, "sin_permiso_punto"),
            (personas["trabajador"], principal, "rfid", Credencial.identificar("DEMO-RFID-LUZ"), True, "autorizado"),
            (personas["duena"], principal, "app", "", True, "autorizado"),
            (personas["duena"], vehicular_norte, "app", "", False, "sin_permiso_punto"),
            (personas["comun"], principal, "app", "", False, "sin_vinculo_territorial"),
            (personas["vecina"], principal, "app", "", False, "fuera_de_proximidad"),
            (personas["vecina"], mantencion_norte, "app", "", False, "punto_inactivo"),
            (personas_catalogo[0], principal, "app", "", True, "autorizado"),
            (personas_catalogo[0], peatonal_norte, "app", "", True, "autorizado"),
            (personas_catalogo[1], principal, "app", "", True, "autorizado"),
            (personas_catalogo[1], servicio, "app", "", False, "sin_permiso_punto"),
            (personas_catalogo[2], peatonal_norte, "app", "", True, "autorizado"),
            (personas_catalogo[2], vehicular_norte, "app", "", False, "sin_permiso_punto"),
            (personas_catalogo[3], principal, "app", "", True, "autorizado"),
            (personas_catalogo[4], peatonal_norte, "app", "", True, "autorizado"),
            (personas_catalogo[5], principal, "app", "", True, "autorizado"),
            (personas_catalogo[6], principal, "app", "", False, "fuera_de_proximidad"),
            (personas_catalogo[7], peatonal_norte, "app", "", True, "autorizado"),
            (None, principal, "rfid", Credencial.identificar("TARJETA-EXTERNA-01"), False, "credencial_desconocida"),
            (personas["vecina"], principal, "app", "", True, "autorizado"),
            (personas["trabajador"], principal, "app", "", True, "autorizado"),
            (personas["duena"], principal, "app", "", True, "autorizado"),
            (personas["comun"], servicio, "app", "", False, "sin_vinculo_territorial"),
            (personas_catalogo[0], servicio, "app", "", False, "sin_permiso_punto"),
            (personas_catalogo[3], peatonal_norte, "app", "", True, "autorizado"),
            (personas_catalogo[4], principal, "app", "", True, "autorizado"),
            (personas_catalogo[5], peatonal_norte, "app", "", True, "autorizado"),
        ]
        for dia_idx, (pers, pto, medio, huella, perm, motivo) in enumerate(plantilla_norte, start=1):
            instante = datetime(2026, 3, dia_idx, 8 + (dia_idx % 10), (dia_idx * 7) % 60, 0, tzinfo=ZONA_CHILE)
            registrar_intento_historico(
                persona=pers,
                punto=pto,
                medio=medio,
                huella=huella,
                permitido=perm,
                motivo=motivo,
                fecha=instante,
            )

        plantilla_ajenos = [
            (personas_catalogo[8], vestibulo_sur, "app", "", True, "autorizado"),
            (personas_catalogo[9], vestibulo_sur, "app", "", True, "autorizado"),
            (personas_catalogo[10], vehicular_sur, "app", "", False, "sin_permiso_punto"),
            (personas_catalogo[11], vestibulo_sur, "app", "", True, "autorizado"),
            (personas_catalogo[12], vehicular_sur, "app", "", False, "fuera_de_proximidad"),
            (personas_catalogo[13], vestibulo_sur, "app", "", True, "autorizado"),
            (personas_catalogo[14], vestibulo_sur, "app", "", True, "autorizado"),
            (personas_catalogo[15], vehicular_sur, "app", "", False, "sin_permiso_punto"),
            (personas["comun"], vestibulo_sur, "app", "", False, "sin_vinculo_territorial"),
            (None, vestibulo_sur, "rfid", Credencial.identificar("TARJETA-SUR-99"), False, "credencial_desconocida"),
            (personas_catalogo[16], puntos_catalogo[0], "app", "", True, "autorizado"),
            (personas_catalogo[17], puntos_catalogo[1], "app", "", True, "autorizado"),
            (personas_catalogo[18], puntos_catalogo[2], "app", "", True, "autorizado"),
            (personas_catalogo[19], puntos_catalogo[3], "app", "", False, "fuera_de_proximidad"),
            (personas_catalogo[20], puntos_catalogo[4], "app", "", True, "autorizado"),
        ]
        for idx, (pers, pto, medio, huella, perm, motivo) in enumerate(plantilla_ajenos, start=1):
            instante = datetime(2026, 3, idx, 14 + (idx % 6), (idx * 11) % 60, 0, tzinfo=ZONA_CHILE)
            registrar_intento_historico(
                persona=pers,
                punto=pto,
                medio=medio,
                huella=huella,
                permitido=perm,
                motivo=motivo,
                fecha=instante,
            )

        if nuevos:
            self.stdout.write("Cuentas creadas: " + ", ".join(nuevos))
        self.stdout.write(
            self.style.SUCCESS(
                f"Datos de demostración disponibles: "
                f"{Persona.objects.count()} personas, "
                f"{Terreno.objects.count()} terrenos, "
                f"{Vivienda.objects.count()} viviendas, "
                f"{PuntoAcceso.objects.count()} puntos, "
                f"{CredencialRFID.objects.count()} credenciales RFID, "
                f"{LectorDispositivo.objects.count()} lectores, "
                f"{Invitacion.objects.count()} invitaciones, "
                f"{Intento.objects.count()} intentos."
            )
        )
