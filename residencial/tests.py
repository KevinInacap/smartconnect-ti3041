import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from .management.commands.seed_demo import TOKEN_LECTOR_PUNTO_1, TOKEN_LECTOR_PUNTO_2
from .models import (
    AuditoriaDuracion,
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


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PruebaAPI(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("seed_demo", stdout=StringIO())
        cls.duena = Persona.objects.get(codigo="duena")
        cls.luz = Persona.objects.get(codigo="trabajador")
        cls.norte = Terreno.objects.get(codigo="norte")
        cls.casa = Vivienda.objects.get(codigo="A-01")
        cls.depto = Vivienda.objects.get(codigo="S-02")
        cls.porton = PuntoAcceso.objects.get(codigo="N-01")
        cls.servicio = PuntoAcceso.objects.get(codigo="N-02")

    def autenticar(self, usuario):
        cuenta = get_user_model().objects.get(username=usuario)
        token = RefreshToken.for_user(cuenta).access_token
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    def test_cuatro_ciclos_crud_y_persistencia(self):
        self.autenticar("demo_operador")
        for ruta, datos, cambios in [
            ("personas", {"codigo": "nueva", "nombre": "Ana"}, {"nombre": "Ana Sol"}),
            ("terrenos", {"codigo": "oeste", "nombre": "Oeste", "administrador": self.duena.pk}, {"nombre": "Oeste Alto"}),
            ("viviendas", {"terreno": self.norte.pk, "codigo": "B-42", "tipo": "casa"}, {"tipo": "departamento"}),
            ("puntos-acceso", {"terreno": self.norte.pk, "codigo": "O-1", "nombre": "Patio"}, {"nombre": "Patio Este"}),
        ]:
            with self.subTest(ruta=ruta):
                base = f"/api/{ruta}/"
                creado = self.client.post(base, datos)
                self.assertEqual(creado.status_code, 201, creado.data)
                pk = creado.data["id"]
                url = f"{base}{pk}/"
                listado = self.client.get(base, {"ordering": "-id"}).data["results"]
                self.assertIn(pk, [fila["id"] for fila in listado])
                self.assertEqual(self.client.get(url).status_code, 200)
                self.assertEqual(self.client.put(url, {**datos, **cambios}).status_code, 200)
                self.assertEqual(self.client.patch(url, cambios).status_code, 200)
                for campo, valor in cambios.items():
                    self.assertEqual(self.client.get(url).data[campo], valor)
                self.assertEqual(self.client.delete(url).status_code, 204)
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_jwt_login_renovacion_y_acceso(self):
        ruta = "/api/personas/"
        self.assertEqual(self.client.get(ruta).status_code, 401)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer invalido")
        self.assertEqual(self.client.get(ruta).status_code, 401)
        self.client.credentials()
        user = self.duena.cuenta
        user.set_password("SoloPruebaTemporal")
        user.save()
        tokens = self.client.post("/api/token/", {"username": user.username, "password": "SoloPruebaTemporal"})
        self.assertEqual(tokens.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + tokens.data["access"])
        self.assertEqual([p["id"] for p in self.client.get(ruta).data["results"]], [self.duena.pk])
        self.client.credentials()
        nuevo = self.client.post("/api/token/refresh/", {"refresh": tokens.data["refresh"]})
        self.assertEqual(nuevo.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + nuevo.data["access"])
        self.assertEqual(self.client.get(ruta).status_code, 200)

    def test_registro_publico_guarda_la_cuenta_sin_privilegios(self):
        usuario = "registro.nuevo+1"
        clave = "  Sol y patio 28!  "
        credenciales = {"username": usuario, "password": clave}
        registro = self.client.post(
            "/api/usuarios/", {**credenciales, "is_staff": True, "is_superuser": True}, format="json"
        )
        self.assertEqual(registro.status_code, 201, registro.data)
        cuenta = get_user_model().objects.get(username=usuario)
        self.assertEqual(registro.data, {"id": cuenta.pk, "username": usuario})
        self.assertNotEqual(cuenta.password, clave)
        self.assertTrue(cuenta.check_password(clave))
        self.assertTrue(cuenta.is_active)
        self.assertFalse(cuenta.is_staff)
        self.assertFalse(cuenta.is_superuser)
        self.assertFalse(Persona.objects.filter(cuenta=cuenta).exists())

        login = self.client.post("/api/token/", credenciales, format="json")
        self.assertEqual(login.status_code, 200, login.data)
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {login.data['access']}")
        viviendas = self.client.get("/api/viviendas/")
        self.assertEqual(viviendas.status_code, 200)
        self.assertEqual(viviendas.data["results"], [])
        crear_persona = self.client.post("/api/personas/", {"codigo": "nueva-ficha", "nombre": "Nueva ficha"})
        self.assertEqual(crear_persona.status_code, 403)

    def test_registro_rechaza_datos_invalidos_y_conserva_la_cuenta_duplicada(self):
        usuarios = get_user_model().objects
        cuenta = usuarios.create_user("cuenta_existente", password="ClaveOriginal28!")
        total = usuarios.count()
        for datos, campo in [
            ({"password": "ClaveNueva28!"}, "username"),
            ({"username": "sin_clave"}, "password"),
            ({"username": "clave_vacia", "password": ""}, "password"),
            ({"username": "clave_corta", "password": "1234567"}, "password"),
            ({"username": "clave_larga", "password": "a" * 129}, "password"),
            ({"username": "nombre inválido", "password": "ClaveNueva28!"}, "username"),
            ({"username": "u" * 151, "password": "ClaveNueva28!"}, "username"),
            ({"username": cuenta.username, "password": "ClaveNueva28!"}, "username"),
            ({"username": "ｃuenta_existente", "password": "ClaveNueva28!"}, "username"),
        ]:
            with self.subTest(campo=campo, usuario=datos.get("username")):
                respuesta = self.client.post("/api/usuarios/", datos, format="json")
                self.assertEqual(respuesta.status_code, 400, respuesta.data)
                self.assertIn(campo, respuesta.data)
        self.assertEqual(usuarios.count(), total)
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.check_password("ClaveOriginal28!"))
        self.assertFalse(cuenta.check_password("ClaveNueva28!"))

    def test_asignar_y_comprobar_estado_tras_cada_rechazo(self):
        self.autenticar("demo_duena")
        ruta = f"/api/viviendas/{self.casa.pk}/asignaciones/"
        body = {"persona": self.luz.pk, "rol": "arrendatario"}
        self.assertEqual(self.client.post(ruta, body).status_code, 201)
        antes = list(Participacion.objects.order_by("id").values())
        self.assertTrue(any(r["persona_id"] == self.luz.pk and r["rol"] == "arrendatario" for r in antes))
        for url, cambio, esperado in [
            (ruta, {"rol": "conviviente"}, 409),
            (f"/api/viviendas/{self.depto.pk}/asignaciones/", {}, 403),
            (ruta, {"rol": "propietario_administrador"}, 400),
        ]:
            self.assertEqual(self.client.post(url, {**body, **cambio}).status_code, esperado)
            self.assertEqual(list(Participacion.objects.order_by("id").values()), antes)
        self.autenticar("demo_gestora")
        self.assertEqual(self.client.post(ruta, body).status_code, 403)
        self.assertEqual(list(Participacion.objects.order_by("id").values()), antes)

    def test_alcance_y_baja_protegida(self):
        self.autenticar("demo_trabajador")
        self.assertEqual(self.client.post("/api/viviendas/inexistente/asignaciones/", {}).status_code, 404)
        self.assertEqual(self.client.get("/api/viviendas/").data["results"], [])
        self.assertEqual([v["id"] for v in self.client.get("/api/terrenos/").data["results"]], [self.norte.pk])
        self.assertEqual(self.client.get(f"/api/viviendas/{self.depto.pk}/").status_code, 404)
        self.assertEqual(self.client.patch(f"/api/viviendas/{self.depto.pk}/", {"tipo": "casa"}).status_code, 403)
        self.autenticar("demo_operador")
        self.assertEqual(self.client.delete(f"/api/terrenos/{self.norte.pk}/").status_code, 409)
        self.assertTrue(Terreno.objects.filter(pk=self.norte.pk).exists())
        self.assertEqual(
            self.client.patch(f"/api/viviendas/{self.casa.pk}/", {"terreno": self.depto.terreno_id}).status_code,
            400,
        )

    def test_autoridad_territorial_de_creacion(self):
        self.autenticar("demo_gestora")
        body = {"terreno": self.norte.pk, "codigo": "C-02", "tipo": "casa"}
        self.assertEqual(self.client.post("/api/viviendas/", body).status_code, 201)
        ajeno = Terreno.objects.create(codigo="este", nombre="Este", administrador=self.duena)
        body["terreno"] = ajeno.pk
        self.assertEqual(self.client.post("/api/viviendas/", body).status_code, 403)
        self.assertFalse(Vivienda.objects.filter(terreno=ajeno).exists())

    def test_accesos_e_historial(self):
        iniciales = Intento.objects.count()
        self.autenticar("demo_trabajador")
        ruta = "/api/accesos/solicitudes/"
        app = {"punto": self.porton.pk, "medio": "app", "cerca": True}
        rfid = {"punto": self.porton.pk, "medio": "rfid", "uid": "DEMO-RFID-LUZ"}
        for datos, esperado in [
            (app, "autorizado"),
            ({**app, "cerca": False}, "fuera_de_proximidad"),
            ({**app, "punto": self.servicio.pk}, "sin_permiso_punto"),
        ]:
            resultado = self.client.post(ruta, datos, format="json")
            self.assertEqual(resultado.status_code, 201)
            self.assertEqual(resultado.data["motivo"], esperado)
            self.assertEqual(resultado.data["permitido"], esperado == "autorizado")
            self.assertEqual(resultado.data["resultado"], "permitido" if esperado == "autorizado" else "denegado")
        self.assertEqual(self.client.post(ruta, rfid).status_code, 403)
        self.autenticar("demo_operador")
        conocido = self.client.post(ruta, rfid)
        self.assertEqual(conocido.data["persona"], self.luz.pk)
        self.assertTrue(conocido.data["permitido"])
        desconocido = self.client.post(ruta, {**rfid, "uid": "NO-REGISTRADA"})
        self.assertIsNone(desconocido.data["persona"])
        self.assertEqual(desconocido.data["motivo"], "credencial_desconocida")
        self.assertEqual(len(desconocido.data["huella"]), 64)
        self.assertEqual(Intento.objects.count(), iniciales + 5)
        filtros = {
            "persona": self.luz.pk,
            "terreno": self.norte.pk,
            "punto": self.porton.pk,
            "fecha": timezone.localdate().isoformat(),
        }
        filtrado = self.client.get("/api/historial/", filtros)
        self.assertEqual(filtrado.data["count"], 3)
        self.assertEqual(len(filtrado.data["results"]), 3)
        self.autenticar("demo_residente")
        self.assertEqual(self.client.get("/api/historial/").data["results"], [])

    def test_arrendataria_entra_sin_administrar(self):
        vecina = Persona.objects.get(codigo="vecina")
        self.assertFalse(vecina.cuenta.is_staff)
        self.autenticar("demo_vecina")
        casa = f"/api/viviendas/{self.casa.pk}/asignaciones/"
        self.assertEqual([p["rol"] for p in self.client.get(casa).data], ["arrendatario"])
        intento = self.client.post(
            "/api/accesos/solicitudes/",
            {"punto": self.porton.pk, "medio": "app", "cerca": True},
            format="json",
        )
        self.assertEqual(intento.status_code, 201)
        self.assertTrue(intento.data["permitido"])
        self.assertEqual(intento.data["persona"], vecina.pk)
        asignaciones = list(Participacion.objects.order_by("pk").values())
        self.assertEqual(self.client.post(casa, {"persona": self.luz.pk, "rol": "conviviente"}).status_code, 403)
        self.assertEqual(list(Participacion.objects.order_by("pk").values()), asignaciones)

    def test_revocacion_de_vinculo_y_tarjeta(self):
        self.autenticar("demo_operador")
        datos = {"punto": self.porton.pk, "medio": "rfid", "uid": "DEMO-RFID-LUZ"}
        Empleo.objects.filter(persona=self.luz).delete()
        self.assertEqual(self.client.post("/api/accesos/solicitudes/", datos).data["motivo"], "sin_vinculo_territorial")
        Credencial.objects.update(activa=False)
        self.assertEqual(self.client.post("/api/accesos/solicitudes/", datos).data["motivo"], "credencial_inactiva")

    def test_semilla_repetible(self):
        modelos = [
            get_user_model(),
            Persona,
            Terreno,
            Vivienda,
            PuntoAcceso,
            Participacion,
            Empleo,
            Credencial,
            CredencialRFID,
            LectorDispositivo,
            PermisoPunto,
            Invitacion,
            Intento,
        ]
        antes = [m.objects.count() for m in modelos]
        self.assertGreaterEqual(Persona.objects.count(), 100)
        self.assertGreaterEqual(Terreno.objects.count(), 100)
        self.assertGreaterEqual(Vivienda.objects.count(), 100)
        self.assertGreaterEqual(PuntoAcceso.objects.count(), 100)
        self.assertGreaterEqual(Intento.objects.filter(punto__terreno=self.norte).count(), 25)
        call_command("seed_demo", stdout=StringIO())
        self.assertEqual([m.objects.count() for m in modelos], antes)

    def test_solicitudes_validaciones_punto_inactivo_e_inmutabilidad(self):
        ruta = "/api/accesos/solicitudes/"
        self.assertEqual(self.client.post(ruta, {"punto": self.porton.pk}).status_code, 401)

        sin_ficha = get_user_model().objects.create_user("usuario_sin_persona", password="ClaveTemporal99!")
        self.autenticar(sin_ficha.username)
        self.assertEqual(self.client.post(ruta, {"punto": self.porton.pk}, format="json").status_code, 403)

        vecina = Persona.objects.get(codigo="vecina")
        self.autenticar("demo_vecina")
        for invalido in [{}, {"punto": "abc"}, {"punto": 0}, {"punto": 1, "acceso": 2}]:
            self.assertEqual(self.client.post(ruta, invalido, format="json").status_code, 400)
        self.assertEqual(self.client.post(ruta, {"punto": 999999}, format="json").status_code, 404)

        suplantado = self.client.post(
            ruta,
            {
                "acceso": self.servicio.pk,
                "persona": self.duena.pk,
                "permitido": True,
                "resultado": "permitido",
                "fecha": "2020-01-01T00:00:00Z",
            },
            format="json",
        )
        self.assertEqual(suplantado.status_code, 201)
        self.assertEqual(suplantado.data["persona"], vecina.pk)
        self.assertFalse(suplantado.data["permitido"])
        self.assertEqual(suplantado.data["resultado"], "denegado")
        self.assertEqual(suplantado.data["motivo"], "sin_permiso_punto")

        inactivo = PuntoAcceso.objects.get(codigo="N-05")
        resp_inactivo = self.client.post(ruta, {"punto": inactivo.pk}, format="json")
        self.assertEqual(resp_inactivo.status_code, 201)
        self.assertFalse(resp_inactivo.data["permitido"])
        self.assertEqual(resp_inactivo.data["motivo"], "punto_inactivo")

        intento_id = suplantado.data["id"]
        for metodo in ["put", "patch", "delete"]:
            self.assertEqual(getattr(self.client, metodo)("/api/historial/", {}).status_code, 403)
            self.assertEqual(getattr(self.client, metodo)(f"/api/historial/{intento_id}/", {}).status_code, 403)
        self.assertEqual(self.client.post("/api/historial/", {}).status_code, 403)
        self.assertTrue(Intento.objects.filter(pk=intento_id).exists())

    def test_historial_alcance_filtros_orden_y_paginacion(self):
        sur = Terreno.objects.get(codigo="sur")

        self.autenticar("demo_gestora")
        pag1 = self.client.get("/api/historial/")
        self.assertEqual(pag1.status_code, 200)
        self.assertEqual(pag1.data["count"], 30)
        self.assertEqual(len(pag1.data["results"]), 10)
        self.assertIsNotNone(pag1.data["next"])

        pag2 = self.client.get("/api/historial/", {"page": 2})
        self.assertEqual(pag2.status_code, 200)
        self.assertEqual(len(pag2.data["results"]), 10)

        parejas = [(fila["fecha"], fila["id"]) for fila in pag1.data["results"] + pag2.data["results"]]
        self.assertEqual(parejas, sorted(parejas, reverse=True))

        ajeno = self.client.get("/api/historial/", {"terreno": sur.pk})
        self.assertEqual(ajeno.data["count"], 0)
        self.assertEqual(ajeno.data["results"], [])

        denegados = self.client.get("/api/historial/", {"resultado": "denegado", "acceso": self.servicio.pk})
        self.assertGreater(denegados.data["count"], 0)
        self.assertTrue(all(not f["permitido"] and f["punto"] == self.servicio.pk for f in denegados.data["results"]))

        rango = self.client.get("/api/historial/", {"fecha_desde": "2026-03-05", "fecha_hasta": "2026-03-10"})
        self.assertEqual(rango.data["count"], 6)
        self.assertEqual(
            self.client.get("/api/historial/", {"fecha_desde": "2026-03-20", "fecha_hasta": "2026-03-10"}).status_code,
            400,
        )

        self.autenticar("demo_duena")
        propios_duena = self.client.get("/api/historial/")
        self.assertTrue(
            all(f["persona"] == self.duena.pk or f["solicitante"] == self.duena.pk for f in propios_duena.data["results"])
        )
        self.assertEqual(
            self.client.get("/api/historial/", {"persona": self.luz.pk}).data["count"],
            0,
        )

    def test_cuentas_de_aula_scarlett_entra_y_kevin_ve_el_resultado(self):
        call_command("seed_demo", aula=True, stdout=StringIO())
        login = self.client.post("/api/token/", {"username": "aula_scarlett", "password": "Scarlett-Aula-TI3041!"})
        self.assertEqual(login.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["access"])
        for codigo, permitido in [("N-01", True), ("N-02", False)]:
            punto = PuntoAcceso.objects.get(codigo=codigo, terreno=self.norte)
            intento = self.client.post(
                "/api/accesos/solicitudes/",
                {"punto": punto.pk, "medio": "app", "cerca": True},
                format="json",
            )
            self.assertEqual(intento.status_code, 201)
            self.assertIs(intento.data["permitido"], permitido)
        intento_id = intento.data["id"]
        url = f"/api/viviendas/{self.casa.pk}/asignaciones/"
        body = {"persona": self.luz.pk, "rol": "conviviente"}
        self.assertEqual(self.client.post(url, body).status_code, 403)
        self.assertEqual(self.client.get("/api/historial/").data["results"][0]["id"], intento_id)
        self.client.credentials()
        login = self.client.post("/api/token/", {"username": "aula_kevin", "password": "Kevin-Aula-TI3041!"})
        self.assertEqual(login.status_code, 200)
        self.client.credentials(HTTP_AUTHORIZATION="Bearer " + login.data["access"])
        self.assertEqual(self.client.post(url, body).status_code, 201)
        self.assertTrue(self.client.login(username="aula_kevin", password="Kevin-Aula-TI3041!"))
        self.assertContains(self.client.get(reverse("admin:residencial_intento_changelist")), "Scarlett (aula)")
        kevin = get_user_model().objects.get(username="aula_kevin")
        self.assertFalse(kevin.is_superuser)
        self.assertFalse(kevin.has_perm("residencial.change_intento"))

    def test_aula_es_explicita_y_conserva_las_claves_existentes(self):
        usuarios = get_user_model().objects
        self.assertFalse(usuarios.filter(username__startswith="aula_").exists())
        anteriores = dict(usuarios.values_list("username", "password"))
        call_command("seed_demo", aula=True, stdout=StringIO())
        scarlett = usuarios.get(username="aula_scarlett")
        scarlett.set_password("ElegidaParaLaPrueba")
        scarlett.save(update_fields=["password"])
        call_command("seed_demo", aula=True, stdout=StringIO())
        self.assertTrue(usuarios.get(pk=scarlett.pk).check_password("ElegidaParaLaPrueba"))
        self.assertEqual(dict(usuarios.filter(username__in=anteriores).values_list("username", "password")), anteriores)

    def test_aula_rechaza_una_cuenta_preexistente_sin_vinculo(self):
        usuarios = get_user_model().objects
        usuarios.create_user("aula_scarlett", password="PruebaDeColision")
        with self.assertRaises(CommandError):
            call_command("seed_demo", aula=True, stdout=StringIO())
        self.assertFalse(usuarios.filter(username="aula_kevin").exists())
        self.assertTrue(usuarios.get(username="aula_scarlett").check_password("PruebaDeColision"))

    # --- Nuevas pruebas Evaluación Sumativa 4 ---

    def test_endpoint_publico_info(self):
        self.client.credentials()
        respuesta = self.client.get("/api/info/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotIn("results", respuesta.data)
        self.assertEqual(
            respuesta.data,
            {
                "autor": ["Scarlett Williams", "Kevin Encina"],
                "asignatura": "Programación Back End",
                "proyecto": "SmartConnect",
                "descripcion": (
                    "API RESTful para control de accesos residenciales mediante UID, móvil y QR con JWT y permisos contextuales."
                ),
                "version": "1.0",
            },
        )

    def test_acceso_uid_lector_autenticacion_y_reglas(self):
        ruta = "/api/accesos/uid/"
        # Sin cabecera X-Lector-Token -> 401
        self.assertEqual(self.client.post(ruta, {"uid": "UID-ACTIVA-VECINA", "acceso": self.porton.pk}).status_code, 401)

        # Un JWT de residente NO sirve para autenticar /api/accesos/uid/
        self.autenticar("demo_vecina")
        self.assertEqual(self.client.post(ruta, {"uid": "UID-ACTIVA-VECINA", "acceso": self.porton.pk}).status_code, 401)
        self.client.credentials()

        # Token de lector inválido -> 401
        self.assertEqual(
            self.client.post(
                ruta,
                {"uid": "UID-ACTIVA-VECINA", "acceso": self.porton.pk},
                HTTP_X_LECTOR_TOKEN="TOKEN-FALSO",
            ).status_code,
            401,
        )

        # Acceso inexistente -> 404; lector correspondiente a otra puerta -> 403
        self.assertEqual(
            self.client.post(
                ruta,
                {"uid": "UID-ACTIVA-VECINA", "acceso": 999999},
                HTTP_X_LECTOR_TOKEN=TOKEN_LECTOR_PUNTO_1,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                ruta,
                {"uid": "UID-ACTIVA-VECINA", "acceso": self.servicio.pk},
                HTTP_X_LECTOR_TOKEN=TOKEN_LECTOR_PUNTO_1,
            ).status_code,
            403,
        )

        # Credencial activa autorizada en punto 1 -> 201 permitido
        ok = self.client.post(
            ruta,
            {"uid": "UID-ACTIVA-VECINA", "acceso": self.porton.pk},
            format="json",
            HTTP_X_LECTOR_TOKEN=TOKEN_LECTOR_PUNTO_1,
        )
        self.assertEqual(ok.status_code, 201)
        self.assertTrue(ok.data["permitido"])
        self.assertEqual(ok.data["resultado"], "permitido")
        self.assertEqual(ok.data["medio"], "uid")

        # Credencial bloqueada -> 201 denegado
        bloq = self.client.post(
            ruta,
            {"uid": "UID-BLOQUEADA-001", "acceso": self.porton.pk},
            format="json",
            HTTP_X_LECTOR_TOKEN=TOKEN_LECTOR_PUNTO_1,
        )
        self.assertEqual(bloq.status_code, 201)
        self.assertFalse(bloq.data["permitido"])
        self.assertEqual(bloq.data["motivo"], "credencial_bloqueada")

        # Titular activo sin permiso en punto 2 -> 201 denegado
        sin_perm = self.client.post(
            ruta,
            {"uid": "UID-ACTIVA-VECINA", "acceso": self.servicio.pk},
            format="json",
            HTTP_X_LECTOR_TOKEN=TOKEN_LECTOR_PUNTO_2,
        )
        self.assertEqual(sin_perm.status_code, 201)
        self.assertFalse(sin_perm.data["permitido"])
        self.assertEqual(sin_perm.data["motivo"], "sin_permiso_punto")

        # UID desconocido -> 201 denegado con persona=None
        desc = self.client.post(
            ruta,
            {"uid": "UID-NO-EXISTE-999", "acceso": self.porton.pk},
            format="json",
            HTTP_X_LECTOR_TOKEN=TOKEN_LECTOR_PUNTO_1,
        )
        self.assertEqual(desc.status_code, 201)
        self.assertFalse(desc.data["permitido"])
        self.assertIsNone(desc.data["persona"])
        self.assertEqual(desc.data["motivo"], "uid_desconocido")

    def test_acceso_movil_jwt_residente_y_trabajador_sin_vivienda(self):
        ruta = "/api/accesos/movil/"
        self.client.credentials()
        self.assertEqual(self.client.post(ruta, {"acceso": self.porton.pk}).status_code, 401)

        # Trabajador autorizado sin vivienda asociada entra en punto 1 y es rechazado en punto 2
        self.autenticar("demo_trabajador")
        ok = self.client.post(ruta, {"acceso": self.porton.pk}, format="json")
        self.assertEqual(ok.status_code, 201)
        self.assertTrue(ok.data["permitido"])
        self.assertEqual(ok.data["medio"], "movil")
        self.assertEqual(ok.data["persona"], self.luz.pk)

        denegado = self.client.post(ruta, {"acceso": self.servicio.pk}, format="json")
        self.assertEqual(denegado.status_code, 201)
        self.assertFalse(denegado.data["permitido"])
        self.assertEqual(denegado.data["motivo"], "sin_permiso_punto")

        self.assertEqual(self.client.post(ruta, {"acceso": 999999}, format="json").status_code, 404)

    def test_invitaciones_qr_duracion_auditoria_revocacion_y_canje(self):
        # Arrendatarios, trabajadores y propietarios normales reciben 403 al intentar invitar
        for usuario_sin_autoridad in ["demo_vecina", "demo_trabajador", "demo_comun"]:
            self.autenticar(usuario_sin_autoridad)
            self.assertEqual(
                self.client.post(
                    "/api/invitaciones/",
                    {"nombre_invitado": "Camila Soto", "acceso": self.porton.pk},
                    format="json",
                ).status_code,
                403,
            )

        # demo_duena (propietaria administradora de A-01 con permiso en punto 1) crea invitación de 30 min
        self.autenticar("demo_duena")
        # Rechazar intento de imponer duracion_minutos desde cliente
        self.assertEqual(
            self.client.post(
                "/api/invitaciones/",
                {"nombre_invitado": "Camila Soto", "acceso": self.porton.pk, "duracion_minutos": 500},
                format="json",
            ).status_code,
            400,
        )
        # Sin permiso en punto 2 -> 403
        self.assertEqual(
            self.client.post(
                "/api/invitaciones/",
                {"nombre_invitado": "Camila Soto", "acceso": self.servicio.pk},
                format="json",
            ).status_code,
            403,
        )

        creada = self.client.post(
            "/api/invitaciones/",
            {"nombre_invitado": "Camila Soto", "acceso": self.porton.pk},
            format="json",
        )
        self.assertEqual(creada.status_code, 201, creada.data)
        inv_id = creada.data["id"]
        codigo_qr = creada.data["codigo_qr"]
        self.assertEqual(creada.data["duracion_minutos"], 30)
        self.assertIn(f"/api/invitaciones/{inv_id}/qr/", creada.data["link_qr"])
        self.assertGreaterEqual(len(codigo_qr), 32)

        # Descarga de imagen QR PNG: permitida a solicitante y admin del terreno, 403 a terceros
        qr_duena = self.client.get(f"/api/invitaciones/{inv_id}/qr/")
        self.assertEqual(qr_duena.status_code, 200)
        self.assertEqual(qr_duena["Content-Type"], "image/png")
        self.assertTrue(qr_duena.content.startswith(b"\x89PNG\r\n\x1a\n"))

        self.autenticar("demo_vecina")
        self.assertEqual(self.client.get(f"/api/invitaciones/{inv_id}/qr/").status_code, 403)

        self.autenticar("demo_gestora")
        self.assertEqual(self.client.get(f"/api/invitaciones/{inv_id}/qr/").status_code, 200)

        # Cambio de duración default del terreno con auditoría (solo admin del terreno)
        self.autenticar("demo_duena")
        self.assertEqual(
            self.client.patch(
                f"/api/terrenos/{self.norte.pk}/duracion-invitaciones/",
                {"duracion_invitacion_minutos": 45},
                format="json",
            ).status_code,
            403,
        )
        self.autenticar("demo_gestora")
        for invalida in [0, 4, -10, 1500]:
            self.assertEqual(
                self.client.patch(
                    f"/api/terrenos/{self.norte.pk}/duracion-invitaciones/",
                    {"duracion_invitacion_minutos": invalida},
                    format="json",
                ).status_code,
                400,
            )
        cambio_terreno = self.client.patch(
            f"/api/terrenos/{self.norte.pk}/duracion-invitaciones/",
            {"duracion_invitacion_minutos": 45},
            format="json",
        )
        self.assertEqual(cambio_terreno.status_code, 200)
        self.assertTrue(
            AuditoriaDuracion.objects.filter(
                alcance="terreno",
                terreno=self.norte,
                valor_anterior=30,
                valor_nuevo=45,
            ).exists()
        )

        # Nueva invitación toma automáticamente los 45 min del terreno
        self.autenticar("demo_duena")
        segunda = self.client.post(
            "/api/invitaciones/",
            {"nombre_invitado": "Roberto Díaz", "acceso": self.porton.pk},
            format="json",
        )
        self.assertEqual(segunda.status_code, 201)
        self.assertEqual(segunda.data["duracion_minutos"], 45)

        # Ajuste puntual de invitación vigente por admin del terreno conserva emitida_en y codigo_qr
        inv_original = Invitacion.objects.get(pk=inv_id)
        self.assertEqual(
            self.client.patch(
                f"/api/invitaciones/{inv_id}/duracion/",
                {"duracion_minutos": 60},
                format="json",
            ).status_code,
            403,
        )
        self.autenticar("demo_gestora")
        ajustada = self.client.patch(
            f"/api/invitaciones/{inv_id}/duracion/",
            {"duracion_minutos": 60},
            format="json",
        )
        self.assertEqual(ajustada.status_code, 200)
        inv_actualizada = Invitacion.objects.get(pk=inv_id)
        self.assertEqual(inv_actualizada.emitida_en, inv_original.emitida_en)
        self.assertEqual(inv_actualizada.codigo_qr, codigo_qr)
        self.assertEqual(inv_actualizada.vence_en, inv_original.emitida_en + timedelta(minutes=60))
        self.assertTrue(
            AuditoriaDuracion.objects.filter(
                alcance="invitacion",
                invitacion=inv_actualizada,
                valor_anterior=30,
                valor_nuevo=60,
            ).exists()
        )

        # Canje público sin JWT: puerta incorrecta NO consume la invitación ni filtra datos personales
        self.client.credentials()
        puerta_erronea = self.client.post(
            "/api/accesos/invitacion/",
            {"codigo_qr": codigo_qr, "acceso": self.servicio.pk},
            format="json",
        )
        self.assertEqual(puerta_erronea.status_code, 201)
        self.assertEqual(puerta_erronea.data["resultado"], "denegado")
        self.assertNotIn("persona", puerta_erronea.data)
        self.assertNotIn("Camila Soto", str(puerta_erronea.data))
        inv_actualizada.refresh_from_db()
        self.assertEqual(inv_actualizada.estado, Invitacion.Estado.VIGENTE)

        # Consulta de vigencia pública sin consumir ni revelar nombre
        vigencia = self.client.post(
            "/api/accesos/invitacion/vigencia/",
            {"codigo_qr": codigo_qr},
            format="json",
        )
        self.assertEqual(vigencia.status_code, 200)
        self.assertTrue(vigencia.data["vigente"])
        self.assertNotIn("Camila Soto", str(vigencia.data))

        # Canje válido en puerta correcta
        canje_ok = self.client.post(
            "/api/accesos/invitacion/",
            {"codigo_qr": codigo_qr, "acceso": self.porton.pk},
            format="json",
        )
        self.assertEqual(canje_ok.status_code, 201)
        self.assertEqual(canje_ok.data["resultado"], "permitido")
        self.assertEqual(canje_ok.data["motivo"], "Invitación vigente")
        self.assertEqual(canje_ok.data["persona"], {"nombre": "Camila Soto", "tipo": "invitado"})
        self.assertEqual(canje_ok.data["acceso"], {"id": self.porton.pk, "nombre": self.porton.nombre})
        self.assertEqual(canje_ok.data["invitacion_estado"], "utilizada")

        # Nunca se guarda el codigo_qr completo en Intento
        intento_bd = Intento.objects.get(pk=canje_ok.data["intento_id"])
        self.assertNotIn(codigo_qr, intento_bd.huella)
        self.assertNotIn(codigo_qr, intento_bd.motivo)

        # Reintentar invitación ya utilizada -> denegado sin datos personales; ajustar duración -> 400
        repetido = self.client.post(
            "/api/accesos/invitacion/",
            {"codigo_qr": codigo_qr, "acceso": self.porton.pk},
            format="json",
        )
        self.assertEqual(repetido.status_code, 201)
        self.assertEqual(repetido.data["resultado"], "denegado")
        self.assertNotIn("Camila Soto", str(repetido.data))

        self.autenticar("demo_gestora")
        self.assertEqual(
            self.client.patch(
                f"/api/invitaciones/{inv_id}/duracion/",
                {"duracion_minutos": 90},
                format="json",
            ).status_code,
            400,
        )

        # Revocar la segunda invitación y comprobar rechazo
        seg_id = segunda.data["id"]
        self.autenticar("demo_vecina")
        self.assertEqual(self.client.post(f"/api/invitaciones/{seg_id}/revocar/").status_code, 403)
        self.autenticar("demo_duena")
        self.assertEqual(self.client.post(f"/api/invitaciones/{seg_id}/revocar/").status_code, 200)

        self.client.credentials()
        canje_rev = self.client.post(
            "/api/accesos/invitacion/",
            {"codigo_qr": segunda.data["codigo_qr"], "acceso": self.porton.pk},
            format="json",
        )
        self.assertEqual(canje_rev.status_code, 201)
        self.assertEqual(canje_rev.data["resultado"], "denegado")

        # Invitación vencida y código desconocido
        vencida = Invitacion.objects.filter(estado=Invitacion.Estado.VENCIDA).first()
        canje_venc = self.client.post(
            "/api/accesos/invitacion/",
            {"codigo_qr": vencida.codigo_qr, "acceso": vencida.acceso_id},
            format="json",
        )
        self.assertEqual(canje_venc.status_code, 201)
        self.assertEqual(canje_venc.data["resultado"], "denegado")

        desc_qr = self.client.post(
            "/api/accesos/invitacion/",
            {"codigo_qr": "QR-INEXISTENTE-000", "acceso": self.porton.pk},
            format="json",
        )
        self.assertEqual(desc_qr.status_code, 201)
        self.assertEqual(desc_qr.data["resultado"], "denegado")
        self.assertIsNone(Intento.objects.get(pk=desc_qr.data["intento_id"]).persona)

    @override_settings(DEBUG=False)
    def test_ordenamiento_colecciones_validaciones_y_handler404_json(self):
        self.autenticar("demo_operador")

        # Ordenamiento ascendente y descendente en todas las colecciones paginadas
        for url, campo in [
            ("/api/personas/", "nombre"),
            ("/api/terrenos/", "nombre"),
            ("/api/viviendas/", "codigo"),
            ("/api/puntos-acceso/", "nombre"),
            ("/api/credenciales/", "uid"),
            ("/api/invitaciones/", "nombre_invitado"),
            ("/api/historial/", "fecha"),
        ]:
            with self.subTest(url=url):
                asc = self.client.get(url, {"ordering": campo})
                desc = self.client.get(url, {"ordering": f"-{campo}"})
                self.assertEqual(asc.status_code, 200)
                self.assertEqual(desc.status_code, 200)
                self.assertIn("results", asc.data)
                self.assertLessEqual(len(asc.data["results"]), 10)
                self.assertNotEqual(asc.data["results"][0]["id"], desc.data["results"][0]["id"])

        # Validaciones de longitud mínima (3 chars) y UID único
        self.assertEqual(
            self.client.post("/api/personas/", {"codigo": "ab-corto", "nombre": "Ab"}, format="json").status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                "/api/credenciales/",
                {"uid": "UID-ACTIVA-VECINA", "persona": self.duena.pk, "estado": "activa"},
                format="json",
            ).status_code,
            400,
        )

        # handler404 JSON limpio con DEBUG=False
        self.client.credentials()
        no_existe = self.client.get("/api/ruta-que-no-existe/")
        self.assertEqual(no_existe.status_code, 404)
        self.assertEqual(no_existe["Content-Type"], "application/json")
        self.assertEqual(no_existe.json()["status_code"], 404)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PruebasConcurrenciaQR(TransactionTestCase):
    def test_dos_canjes_simultaneos_solo_uno_tiene_exito(self):
        gestora = Persona.objects.create(codigo="gestora-conc", nombre="Gestora Concurrencia")
        terreno = Terreno.objects.create(codigo="norte-conc", nombre="Norte Concurrencia", administrador=gestora)
        punto = PuntoAcceso.objects.create(terreno=terreno, codigo="P-CONC", nombre="Portón Concurrencia", activo=True)
        invitacion = Invitacion.objects.create(
            solicitante=gestora,
            nombre_invitado="Invitada Simultánea",
            acceso=punto,
            duracion_minutos=30,
            vence_en=timezone.now() + timedelta(minutes=30),
        )

        barrera = threading.Barrier(2)

        def canjear():
            try:
                cliente = APIClient()
                barrera.wait(timeout=5)
                resp = cliente.post(
                    "/api/accesos/invitacion/",
                    {"codigo_qr": invitacion.codigo_qr, "acceso": punto.pk},
                    format="json",
                )
                return resp.status_code, resp.data["resultado"]
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futuros = [pool.submit(canjear) for _ in range(2)]
            resultados = [f.result() for f in futuros]

        codigos_http = [r[0] for r in resultados]
        decisiones = sorted(r[1] for r in resultados)
        self.assertEqual(codigos_http, [201, 201])
        self.assertEqual(decisiones, ["denegado", "permitido"])
        invitacion.refresh_from_db()
        self.assertEqual(invitacion.estado, Invitacion.Estado.UTILIZADA)
        self.assertEqual(Intento.objects.filter(invitacion=invitacion, permitido=True).count(), 1)
        self.assertEqual(Intento.objects.filter(invitacion=invitacion, permitido=False).count(), 1)
