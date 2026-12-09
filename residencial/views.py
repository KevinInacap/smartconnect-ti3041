import time
from datetime import timedelta
from io import BytesIO

import qrcode
from django.contrib.auth.models import AnonymousUser
from django.db import OperationalError, transaction
from django.db.models import ProtectedError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.extensions import OpenApiAuthenticationExtension
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import generics, mixins, status, viewsets
from rest_framework.authentication import BaseAuthentication
from rest_framework.decorators import action
from rest_framework.exceptions import APIException, NotAuthenticated, PermissionDenied, ValidationError
from rest_framework.filters import OrderingFilter
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView

from .models import (
    AuditoriaDuracion,
    Credencial,
    CredencialRFID,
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
from .politica import (
    administra_vivienda,
    identidad,
    intentos_visibles,
    puede_emitir_invitacion,
    terrenos_visibles,
    visibles,
)
from .serializers import (
    AccesoMovilSerializer,
    AccesoUIDSerializer,
    AsignacionSerializer,
    AuditoriaDuracionSerializer,
    CanjeInvitacionSerializer,
    CredencialRFIDSerializer,
    DuracionInvitacionSerializer,
    DuracionTerrenoSerializer,
    FiltrosHistorialSerializer,
    InfoProyectoSerializer,
    InicioSesionSerializer,
    IntentoSerializer,
    InvitacionCrearSerializer,
    InvitacionSerializer,
    ParticipacionSerializer,
    PersonaSerializer,
    PuntoSerializer,
    RegistroUsuarioSerializer,
    SolicitudSerializer,
    TerrenoSerializer,
    TokensInicioSesionSerializer,
    VigenciaInvitacionSerializer,
    ViviendaSerializer,
)


class Conflicto(APIException):
    status_code = status.HTTP_409_CONFLICT


class OrdenEstableFilter(OrderingFilter):
    """Garantiza orden determinista añadiendo siempre `id` o `-id` como desempate."""

    def get_ordering(self, request, queryset, view):
        orden = super().get_ordering(request, queryset, view)
        if orden:
            lista = list(orden)
            if not any(campo.lstrip("-") in {"id", "pk"} for campo in lista):
                desempate = "-id" if lista[0].startswith("-") else "id"
                lista.append(desempate)
            return lista
        return orden


class CanjeInvitacionThrottle(AnonRateThrottle):
    scope = "canje_invitacion"


SIN_SESION = OpenApiResponse(OpenApiTypes.OBJECT, "El token de acceso falta, expiró o es inválido.")
VIVIENDA_NO_ENCONTRADA = OpenApiResponse(OpenApiTypes.OBJECT, "La vivienda no está disponible para esta consulta.")

DATOS_INFO_PROYECTO = {
    "autor": ["Scarlett Williams", "Kevin Encina"],
    "asignatura": "Programación Back End",
    "proyecto": "SmartConnect",
    "descripcion": (
        "API RESTful para control de accesos residenciales mediante UID, móvil y QR con JWT y permisos contextuales."
    ),
    "version": "1.0",
}


class InfoAPIView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        description="Información institucional pública del proyecto SmartConnect.",
        responses={200: InfoProyectoSerializer},
    )
    def get(self, request):
        return Response(DATOS_INFO_PROYECTO, status=status.HTTP_200_OK)


@extend_schema_view(
    post=extend_schema(
        request=InicioSesionSerializer,
        responses={
            200: OpenApiResponse(TokensInicioSesionSerializer, "Credenciales verificadas."),
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Falta el nombre de usuario o la contraseña."),
            401: OpenApiResponse(OpenApiTypes.OBJECT, "Credenciales inválidas o cuenta inactiva."),
        },
    )
)
class InicioSesion(TokenObtainPairView):
    serializer_class = InicioSesionSerializer


class RegistrarUsuario(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    @extend_schema(
        description="Crea una cuenta estándar para iniciar sesión. La vinculación con una persona "
        "y los permisos residenciales se gestionan por separado.",
        request=RegistroUsuarioSerializer,
        responses={
            201: OpenApiResponse(RegistroUsuarioSerializer, "Cuenta creada."),
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Nombre de usuario duplicado o datos inválidos."),
        },
    )
    @transaction.atomic
    def post(self, request):
        registro = RegistroUsuarioSerializer(data=request.data)
        registro.is_valid(raise_exception=True)
        registro.save()
        return Response(registro.data, status=status.HTTP_201_CREATED)


class MaestroViewSet(viewsets.ModelViewSet):
    lookup_value_regex = r"[0-9]+"
    filter_backends = [OrdenEstableFilter]
    ordering = ["id"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset.none()
        return visibles(self.queryset.model, self.request.user)

    def comprobar_escritura(self, terreno=None):
        user = self.request.user
        if user.is_staff:
            return
        persona = identidad(user)
        if terreno and persona and terreno.administrador_id == persona.pk:
            return
        raise PermissionDenied("La cuenta carece de autoridad para modificar este recurso.")

    def get_object(self):
        if self.action in {"update", "partial_update", "destroy"}:
            objeto = get_object_or_404(self.queryset, pk=self.kwargs["pk"])
            self.comprobar_escritura(getattr(objeto, "terreno", None))
            return objeto
        return super().get_object()

    def perform_create(self, serializer):
        self.comprobar_escritura(serializer.validated_data.get("terreno"))
        serializer.save()

    def perform_destroy(self, instance):
        try:
            instance.delete()
        except ProtectedError:
            raise Conflicto("El recurso tiene relaciones vigentes o historial asociado.") from None

    @transaction.atomic
    def dispatch(self, *args, **kwargs):
        return super().dispatch(*args, **kwargs)


class PersonaViewSet(MaestroViewSet):
    queryset = Persona.objects.all()
    serializer_class = PersonaSerializer
    ordering_fields = ["id", "codigo", "nombre"]


class TerrenoViewSet(MaestroViewSet):
    queryset = Terreno.objects.all()
    serializer_class = TerrenoSerializer
    ordering_fields = ["id", "codigo", "nombre", "duracion_invitacion_minutos"]

    @extend_schema(
        description="Actualiza la duración por defecto (5 a 1440 minutos) para futuras invitaciones del terreno "
        "y deja registro en AuditoriaDuracion. Exclusivo del administrador del terreno.",
        request=DuracionTerrenoSerializer,
        responses={
            200: TerrenoSerializer,
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Duración fuera de rango o inválida."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "Solo el administrador de este terreno puede cambiar la duración."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "El terreno no existe."),
        },
    )
    @action(detail=True, methods=["patch"], url_path="duracion-invitaciones")
    def duracion_invitaciones(self, request, pk=None):
        terreno = get_object_or_404(Terreno.objects.select_for_update(), pk=pk)
        persona = identidad(request.user)
        if persona is None or terreno.administrador_id != persona.pk:
            raise PermissionDenied("Solo el administrador de este terreno puede configurar la duración de invitaciones.")

        entrada = DuracionTerrenoSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        nuevo_valor = entrada.validated_data["duracion_invitacion_minutos"]
        anterior = terreno.duracion_invitacion_minutos

        terreno.duracion_invitacion_minutos = nuevo_valor
        terreno.save(update_fields=["duracion_invitacion_minutos"])
        AuditoriaDuracion.objects.create(
            usuario=request.user,
            alcance=AuditoriaDuracion.Alcance.TERRENO,
            terreno=terreno,
            valor_anterior=anterior,
            valor_nuevo=nuevo_valor,
        )
        return Response(TerrenoSerializer(terreno).data, status=status.HTTP_200_OK)


class PuntoViewSet(MaestroViewSet):
    queryset = PuntoAcceso.objects.all()
    serializer_class = PuntoSerializer
    ordering_fields = ["id", "codigo", "nombre", "activo", "terreno"]


class ViviendaViewSet(MaestroViewSet):
    queryset = Vivienda.objects.all()
    serializer_class = ViviendaSerializer
    ordering_fields = ["id", "codigo", "tipo", "terreno"]

    @extend_schema(
        description="Requiere el rol propietario_administrador en esta vivienda, incluso si la cuenta es operadora.",
        request=AsignacionSerializer,
        responses={
            201: OpenApiResponse(ParticipacionSerializer, "Participación creada."),
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Persona o rol de destino inválido."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "La cuenta carece del rol requerido en esta vivienda."),
            404: VIVIENDA_NO_ENCONTRADA,
            409: OpenApiResponse(OpenApiTypes.OBJECT, "La persona ya está vinculada a la vivienda."),
        },
    )
    @action(detail=True, methods=["post"], url_path="asignaciones")
    def asignaciones(self, request, pk=None):
        vivienda = get_object_or_404(Vivienda, pk=pk)
        if not administra_vivienda(identidad(request.user), vivienda):
            raise PermissionDenied("Se requiere ser propietario administrador de esta vivienda.")
        entrada = AsignacionSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        vinculo, creado = Participacion.objects.get_or_create(
            persona=entrada.validated_data["persona"],
            vivienda=vivienda,
            defaults={"rol": entrada.validated_data["rol"]},
        )
        if not creado:
            raise Conflicto("La persona ya está vinculada a esta vivienda.")
        return Response(ParticipacionSerializer(vinculo).data, status=status.HTTP_201_CREATED)

    @extend_schema(
        description="El operador y los administradores correspondientes ven todos los vínculos. "
        "Los demás residentes ven su propio vínculo.",
        responses={200: ParticipacionSerializer(many=True), 401: SIN_SESION, 404: VIVIENDA_NO_ENCONTRADA},
    )
    @asignaciones.mapping.get
    def listar_asignaciones(self, request, pk=None):
        vivienda = self.get_object()
        persona = identidad(request.user)
        registros = vivienda.participaciones.order_by("id")
        if not (
            request.user.is_staff
            or vivienda.terreno.administrador == persona
            or administra_vivienda(persona, vivienda)
        ):
            registros = registros.filter(persona=persona)
        return Response(ParticipacionSerializer(registros, many=True).data)


class CredencialRFIDViewSet(MaestroViewSet):
    queryset = CredencialRFID.objects.select_related("persona").all()
    serializer_class = CredencialRFIDSerializer
    ordering_fields = ["id", "uid", "estado", "creada_en", "persona"]

    def comprobar_escritura_credencial(self, persona_objetivo):
        if self.request.user.is_staff:
            return
        gestor = identidad(self.request.user)
        if gestor is not None and (
            Terreno.objects.filter(
                administrador=gestor,
                viviendas__participaciones__persona=persona_objetivo,
            ).exists()
            or Terreno.objects.filter(
                administrador=gestor,
                empleos__persona=persona_objetivo,
            ).exists()
        ):
            return
        raise PermissionDenied("Solo el operador o el administrador del terreno pueden gestionar credenciales RFID.")

    def get_object(self):
        if self.action in {"update", "partial_update", "destroy"}:
            objeto = get_object_or_404(self.queryset, pk=self.kwargs["pk"])
            self.comprobar_escritura_credencial(objeto.persona)
            return objeto
        return super().get_object()

    def perform_create(self, serializer):
        self.comprobar_escritura_credencial(serializer.validated_data["persona"])
        serializer.save()


class InvitacionViewSet(
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    lookup_value_regex = r"[0-9]+"
    queryset = Invitacion.objects.select_related("acceso__terreno", "solicitante").all()
    serializer_class = InvitacionSerializer
    filter_backends = [OrdenEstableFilter]
    ordering_fields = ["id", "nombre_invitado", "estado", "emitida_en", "vence_en", "duracion_minutos", "acceso"]
    ordering = ["-emitida_en", "-id"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return self.queryset.none()
        return visibles(Invitacion, self.request.user).select_related("acceso__terreno", "solicitante")

    @extend_schema(
        description="Emite una invitación temporal QR aplicando automáticamente la duración configurada en el terreno. "
        "Solo propietario_administrador con permiso activo en ese acceso o administrador del terreno.",
        request=InvitacionCrearSerializer,
        responses={
            201: InvitacionSerializer,
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Datos inválidos o intento de imponer duración manual."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "Sin autoridad sobre el punto de acceso para invitar."),
        },
    )
    @transaction.atomic
    def create(self, request, *args, **kwargs):
        persona = identidad(request.user)
        if persona is None:
            raise PermissionDenied("El usuario autenticado debe estar vinculado a una Persona.")

        entrada = InvitacionCrearSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        acceso = entrada.validated_data["acceso"]

        if not puede_emitir_invitacion(persona, acceso):
            raise PermissionDenied(
                "Solo un propietario administrador con permiso en este acceso o el administrador del terreno pueden emitir invitaciones."
            )

        ahora = timezone.now()
        duracion = acceso.terreno.duracion_invitacion_minutos
        invitacion = Invitacion.objects.create(
            solicitante=persona,
            nombre_invitado=entrada.validated_data["nombre_invitado"],
            acceso=acceso,
            duracion_minutos=duracion,
            vence_en=ahora + timedelta(minutes=duracion),
        )
        # Recalcular vence_en respecto a emitida_en exacto guardado en BD
        invitacion.vence_en = invitacion.emitida_en + timedelta(minutes=duracion)
        invitacion.save(update_fields=["vence_en"])
        return Response(
            InvitacionSerializer(invitacion, context={"request": request}).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(
        description="Genera y descarga la imagen PNG del código QR de la invitación. "
        "Solo accesible para el solicitante y el administrador del terreno.",
        responses={
            (200, "image/png"): OpenApiResponse(OpenApiTypes.BINARY, "Imagen PNG con el código QR."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "No autorizado para descargar el QR de esta invitación."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "La invitación no existe."),
        },
    )
    @action(detail=True, methods=["get"], url_path="qr", url_name="qr")
    def qr(self, request, pk=None):
        invitacion = get_object_or_404(Invitacion.objects.select_related("acceso__terreno"), pk=pk)
        persona = identidad(request.user)
        if persona is None or (
            invitacion.solicitante_id != persona.pk
            and invitacion.acceso.terreno.administrador_id != persona.pk
        ):
            raise PermissionDenied("Solo el solicitante o el administrador del terreno pueden descargar este QR.")

        qr_img = qrcode.QRCode(
            version=None,
            error_correction=qrcode.constants.ERROR_CORRECT_M,
            box_size=8,
            border=4,
        )
        qr_img.add_data(invitacion.codigo_qr)
        qr_img.make(fit=True)
        imagen = qr_img.make_image(fill_color="black", back_color="white")
        buffer = BytesIO()
        imagen.save(buffer, format="PNG")
        respuesta = HttpResponse(buffer.getvalue(), content_type="image/png")
        respuesta["Content-Disposition"] = f'inline; filename="invitacion-{invitacion.pk}.png"'
        return respuesta

    @extend_schema(
        description="Ajusta la duración (5 a 1440 min) de una invitación vigente manteniendo emitida_en y codigo_qr, "
        "y registra el cambio en AuditoriaDuracion. Exclusivo del administrador del terreno.",
        request=DuracionInvitacionSerializer,
        responses={
            200: InvitacionSerializer,
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Invitación no vigente o duración fuera de límites."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "Solo el administrador del terreno puede ajustar la duración."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "La invitación no existe."),
        },
    )
    @action(detail=True, methods=["patch"], url_path="duracion")
    @transaction.atomic
    def duracion(self, request, pk=None):
        invitacion = get_object_or_404(
            Invitacion.objects.select_for_update().select_related("acceso__terreno"),
            pk=pk,
        )
        persona = identidad(request.user)
        if persona is None or invitacion.acceso.terreno.administrador_id != persona.pk:
            raise PermissionDenied("Solo el administrador del terreno puede modificar la duración de una invitación.")

        ahora = timezone.now()
        if invitacion.estado == Invitacion.Estado.VIGENTE and ahora > invitacion.vence_en:
            invitacion.estado = Invitacion.Estado.VENCIDA
            invitacion.save(update_fields=["estado"])

        if invitacion.estado != Invitacion.Estado.VIGENTE:
            raise ValidationError(
                {"detail": f"Solo se puede ajustar una invitación vigente (estado actual: {invitacion.estado})."}
            )

        entrada = DuracionInvitacionSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        nuevo_valor = entrada.validated_data["duracion_minutos"]
        nuevo_vencimiento = invitacion.emitida_en + timedelta(minutes=nuevo_valor)
        if nuevo_vencimiento <= ahora:
            raise ValidationError(
                {"duracion_minutos": "La nueva duración dejaría la invitación inmediatamente vencida."}
            )

        anterior = invitacion.duracion_minutos
        invitacion.duracion_minutos = nuevo_valor
        invitacion.vence_en = nuevo_vencimiento
        invitacion.save(update_fields=["duracion_minutos", "vence_en"])

        AuditoriaDuracion.objects.create(
            usuario=request.user,
            alcance=AuditoriaDuracion.Alcance.INVITACION,
            terreno=invitacion.acceso.terreno,
            invitacion=invitacion,
            valor_anterior=anterior,
            valor_nuevo=nuevo_valor,
        )
        return Response(InvitacionSerializer(invitacion, context={"request": request}).data, status=status.HTTP_200_OK)

    @extend_schema(
        description="Revoca una invitación vigente. Permitido únicamente para su solicitante o el administrador del terreno.",
        request=None,
        responses={
            200: InvitacionSerializer,
            400: OpenApiResponse(OpenApiTypes.OBJECT, "La invitación ya fue utilizada o venció."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "Sin permiso para revocar esta invitación."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "La invitación no existe."),
        },
    )
    @action(detail=True, methods=["post"], url_path="revocar")
    @transaction.atomic
    def revocar(self, request, pk=None):
        invitacion = get_object_or_404(
            Invitacion.objects.select_for_update().select_related("acceso__terreno"),
            pk=pk,
        )
        persona = identidad(request.user)
        if persona is None or (
            invitacion.solicitante_id != persona.pk
            and invitacion.acceso.terreno.administrador_id != persona.pk
        ):
            raise PermissionDenied("Solo el solicitante o el administrador del terreno pueden revocar esta invitación.")

        ahora = timezone.now()
        if invitacion.estado == Invitacion.Estado.VIGENTE and ahora > invitacion.vence_en:
            invitacion.estado = Invitacion.Estado.VENCIDA
            invitacion.save(update_fields=["estado"])

        if invitacion.estado == Invitacion.Estado.UTILIZADA:
            raise ValidationError({"detail": "La invitación ya fue utilizada y no puede revocarse."})
        if invitacion.estado == Invitacion.Estado.VENCIDA:
            raise ValidationError({"detail": "La invitación ya se encuentra vencida."})

        if invitacion.estado != Invitacion.Estado.REVOCADA:
            invitacion.estado = Invitacion.Estado.REVOCADA
            invitacion.save(update_fields=["estado"])

        return Response(InvitacionSerializer(invitacion, context={"request": request}).data, status=status.HTTP_200_OK)


def evaluar_permiso_persona_en_punto(persona, punto):
    if not punto.activo:
        return "punto_inactivo"
    if not terrenos_visibles(persona).filter(pk=punto.terreno_id).exists():
        return "sin_vinculo_territorial"
    if not PermisoPunto.objects.filter(persona=persona, punto=punto, activo=True).exists():
        return "sin_permiso_punto"
    return ""


class LectorTokenAuthentication(BaseAuthentication):
    """Autenticación exclusiva por cabecera X-Lector-Token para dispositivos lectores RFID."""

    def authenticate(self, request):
        token_lector = request.headers.get("X-Lector-Token", "").strip()
        if not token_lector:
            raise NotAuthenticated("Se requiere cabecera X-Lector-Token válida de un lector activo.")
        clave_hash = LectorDispositivo.hash_token(token_lector)
        lector = (
            LectorDispositivo.objects.select_related("acceso")
            .filter(clave_dispositivo=clave_hash, activo=True)
            .first()
        )
        if lector is None:
            raise NotAuthenticated("Token de lector inválido o dispositivo deshabilitado.")
        return (AnonymousUser(), lector)

    def authenticate_header(self, request):
        return "LectorToken"


class LectorTokenScheme(OpenApiAuthenticationExtension):
    target_class = "residencial.views.LectorTokenAuthentication"
    name = "lectorTokenAuth"

    def get_security_definition(self, auto_schema):
        return {
            "type": "apiKey",
            "in": "header",
            "name": "X-Lector-Token",
            "description": "Token secreto del dispositivo lector vinculado al punto de acceso.",
        }


class AccesoUIDView(APIView):
    authentication_classes = [LectorTokenAuthentication]
    permission_classes = [AllowAny]

    @extend_schema(
        description="Registra un intento de acceso mediante tarjeta/llavero UID desde un lector físico simulado. "
        "Autenticado exclusivamente por cabecera `X-Lector-Token` (no acepta JWT de residente).",
        request=AccesoUIDSerializer,
        responses={
            201: IntentoSerializer,
            400: OpenApiResponse(OpenApiTypes.OBJECT, "UID o acceso inválido."),
            401: OpenApiResponse(OpenApiTypes.OBJECT, "Falta o es inválido X-Lector-Token."),
            403: OpenApiResponse(OpenApiTypes.OBJECT, "El lector autenticado no corresponde al punto de acceso."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "El punto de acceso no existe."),
        },
    )
    @transaction.atomic
    def post(self, request):
        lector = request.auth
        entrada = AccesoUIDSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data

        punto = get_object_or_404(PuntoAcceso, pk=datos["acceso"])
        if lector.acceso_id != punto.pk:
            raise PermissionDenied("El lector autenticado no corresponde al punto de acceso enviado.")

        uid = datos["uid"]
        huella = Credencial.identificar(uid)
        credencial = CredencialRFID.objects.select_related("persona").filter(uid=uid).first()
        persona = credencial.persona if credencial else None
        motivo = ""

        if credencial is None:
            motivo = "uid_desconocido"
        elif credencial.estado == CredencialRFID.Estado.BLOQUEADA:
            motivo = "credencial_bloqueada"
        elif credencial.estado == CredencialRFID.Estado.INACTIVA:
            motivo = "credencial_inactiva"
        else:
            motivo = evaluar_permiso_persona_en_punto(persona, punto)

        intento = Intento.objects.create(
            persona=persona,
            punto=punto,
            medio=Intento.Medio.UID,
            huella=huella,
            permitido=not motivo,
            motivo=motivo or "autorizado",
        )
        return Response(IntentoSerializer(intento).data, status=status.HTTP_201_CREATED)


class AccesoMovilView(APIView):
    @extend_schema(
        description="Registra un intento de acceso móvil identificando siempre a la persona desde el JWT.",
        request=AccesoMovilSerializer,
        responses={
            201: IntentoSerializer,
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Datos inválidos."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "Usuario sin ficha de Persona asociada."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "El punto de acceso no existe."),
        },
    )
    @transaction.atomic
    def post(self, request):
        persona = identidad(request.user)
        if persona is None:
            raise PermissionDenied("El usuario autenticado no está vinculado a una Persona.")

        entrada = AccesoMovilSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data

        punto = get_object_or_404(PuntoAcceso, pk=datos["acceso"])
        motivo = ""
        if not punto.activo:
            motivo = "punto_inactivo"
        elif not datos["cerca"]:
            motivo = "fuera_de_proximidad"
        else:
            motivo = evaluar_permiso_persona_en_punto(persona, punto)

        intento = Intento.objects.create(
            persona=persona,
            punto=punto,
            medio=Intento.Medio.MOVIL,
            huella="",
            permitido=not motivo,
            motivo=motivo or "autorizado",
        )
        return Response(IntentoSerializer(intento).data, status=status.HTTP_201_CREATED)


class AccesoInvitacionView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [CanjeInvitacionThrottle]

    @extend_schema(
        description="Canje público y atómico de una invitación QR de un solo uso con control de concurrencia "
        "(`select_for_update`) y límite de tasa (throttling).",
        auth=[],
        request=CanjeInvitacionSerializer,
        responses={
            201: OpenApiResponse(OpenApiTypes.OBJECT, "Intento QR registrado (permitido o denegado)."),
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Faltan parámetros obligatorios."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "El punto de acceso indicado no existe."),
            429: OpenApiResponse(OpenApiTypes.OBJECT, "Demasiadas solicitudes de validación QR."),
        },
    )
    def post(self, request):
        entrada = CanjeInvitacionSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        punto = get_object_or_404(PuntoAcceso, pk=datos["acceso"])

        for reintento in range(20):
            try:
                with transaction.atomic():
                    ahora = timezone.now()
                    invitacion = (
                        Invitacion.objects.select_for_update()
                        .select_related("solicitante", "acceso")
                        .filter(codigo_qr=datos["codigo_qr"])
                        .first()
                    )

                    motivo_rechazo = ""
                    if invitacion is None:
                        motivo_rechazo = "Código QR inválido o inexistente"
                    elif not punto.activo:
                        motivo_rechazo = "Punto de acceso inactivo"
                    elif invitacion.acceso_id != punto.pk:
                        # Puerta incorrecta: NO consume la invitación
                        motivo_rechazo = "El código QR no corresponde a este punto de acceso"
                    elif invitacion.estado == Invitacion.Estado.UTILIZADA:
                        motivo_rechazo = "Invitación ya utilizada"
                    elif invitacion.estado == Invitacion.Estado.REVOCADA:
                        motivo_rechazo = "Invitación revocada"
                    elif invitacion.estado == Invitacion.Estado.VENCIDA or ahora > invitacion.vence_en:
                        if invitacion.estado == Invitacion.Estado.VIGENTE:
                            invitacion.estado = Invitacion.Estado.VENCIDA
                            invitacion.save(update_fields=["estado"])
                        motivo_rechazo = "Invitación vencida"

                    if motivo_rechazo:
                        intento = Intento.objects.create(
                            persona=None,
                            punto=punto,
                            medio=Intento.Medio.QR,
                            huella="",
                            permitido=False,
                            motivo=motivo_rechazo,
                            invitacion=invitacion,
                            solicitante=invitacion.solicitante if invitacion else None,
                            nombre_invitado="",
                        )
                        return Response(
                            {
                                "intento_id": intento.pk,
                                "id": intento.pk,
                                "fecha": intento.fecha,
                                "resultado": "denegado",
                                "permitido": False,
                                "motivo": motivo_rechazo,
                                "acceso": {"id": punto.pk, "nombre": punto.nombre},
                            },
                            status=status.HTTP_201_CREATED,
                        )

                    invitacion.estado = Invitacion.Estado.UTILIZADA
                    invitacion.usada_en = ahora
                    invitacion.save(update_fields=["estado", "usada_en"])

                    intento = Intento.objects.create(
                        persona=None,
                        punto=punto,
                        medio=Intento.Medio.QR,
                        huella="",
                        permitido=True,
                        motivo="Invitación vigente",
                        invitacion=invitacion,
                        solicitante=invitacion.solicitante,
                        nombre_invitado=invitacion.nombre_invitado,
                    )
                    return Response(
                        {
                            "intento_id": intento.pk,
                            "id": intento.pk,
                            "fecha": intento.fecha,
                            "resultado": "permitido",
                            "permitido": True,
                            "motivo": "Invitación vigente",
                            "persona": {
                                "nombre": invitacion.nombre_invitado,
                                "tipo": "invitado",
                            },
                            "acceso": {
                                "id": punto.pk,
                                "nombre": punto.nombre,
                            },
                            "invitacion_estado": Invitacion.Estado.UTILIZADA,
                        },
                        status=status.HTTP_201_CREATED,
                    )
            except OperationalError as exc:
                if "locked" not in str(exc).lower() or reintento == 19:
                    raise
                time.sleep(0.015 * (reintento + 1))


class VigenciaInvitacionView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [CanjeInvitacionThrottle]

    @extend_schema(
        description="Consulta pública de vigencia de un código QR sin consumirlo ni exponer datos personales.",
        auth=[],
        request=VigenciaInvitacionSerializer,
        responses={
            200: OpenApiResponse(OpenApiTypes.OBJECT, "Estado de vigencia del código QR."),
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Código QR omitido o inválido."),
        },
    )
    def post(self, request):
        entrada = VigenciaInvitacionSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        invitacion = Invitacion.objects.filter(codigo_qr=entrada.validated_data["codigo_qr"]).first()
        if invitacion is None:
            return Response({"vigente": False, "estado": "desconocida", "acceso": None, "vence_en": None})

        ahora = timezone.now()
        estado = invitacion.estado
        if estado == Invitacion.Estado.VIGENTE and ahora > invitacion.vence_en:
            estado = Invitacion.Estado.VENCIDA
        return Response(
            {
                "vigente": estado == Invitacion.Estado.VIGENTE,
                "estado": estado,
                "acceso": invitacion.acceso_id,
                "vence_en": invitacion.vence_en,
            }
        )


class SolicitarAcceso(APIView):
    @extend_schema(
        description="Endpoint compatible de solicitud de acceso (móvil/app y RFID operador).",
        request=SolicitudSerializer,
        responses={
            201: OpenApiResponse(IntentoSerializer, "Intento guardado. La decisión puede ser autorizada o denegada."),
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Punto, medio o datos del medio inválidos."),
            401: SIN_SESION,
            403: OpenApiResponse(OpenApiTypes.OBJECT, "Usuario sin ficha de Persona o lector RFID sin rol operador."),
            404: OpenApiResponse(OpenApiTypes.OBJECT, "El punto de acceso indicado no existe."),
        },
    )
    @transaction.atomic
    def post(self, request):
        entrada = SolicitudSerializer(data=request.data)
        entrada.is_valid(raise_exception=True)
        datos = entrada.validated_data
        medio = datos["medio"]
        persona = identidad(request.user)

        if medio in {"rfid", "uid"}:
            if not request.user.is_staff:
                raise PermissionDenied("El lector RFID simulado requiere una cuenta de operación.")
        elif persona is None:
            raise PermissionDenied("El usuario autenticado no está vinculado a una Persona.")

        punto = get_object_or_404(PuntoAcceso, pk=datos["punto"])
        huella = ""
        motivo = ""

        if medio in {"rfid", "uid"}:
            huella = Credencial.identificar(datos["uid"])
            credencial = Credencial.objects.filter(huella=huella).select_related("persona").first()
            persona = credencial.persona if credencial else None
            if not credencial:
                motivo = "credencial_desconocida"
            elif not credencial.activa:
                motivo = "credencial_inactiva"

        if not motivo and not punto.activo:
            motivo = "punto_inactivo"

        if not motivo and medio in {"app", "movil"} and not datos["cerca"]:
            motivo = "fuera_de_proximidad"

        if not motivo:
            motivo = evaluar_permiso_persona_en_punto(persona, punto)

        intento = Intento.objects.create(
            persona=persona,
            punto=punto,
            medio=medio,
            huella=huella,
            permitido=not motivo,
            motivo=motivo or "autorizado",
        )
        return Response(IntentoSerializer(intento).data, status=status.HTTP_201_CREATED)

    @extend_schema(exclude=True)
    def put(self, request, *args, **kwargs):
        raise PermissionDenied("El historial de accesos no puede modificarse.")

    @extend_schema(exclude=True)
    def patch(self, request, *args, **kwargs):
        raise PermissionDenied("El historial de accesos no puede modificarse.")

    @extend_schema(exclude=True)
    def delete(self, request, *args, **kwargs):
        raise PermissionDenied("El historial de accesos no puede eliminarse.")


@extend_schema_view(
    get=extend_schema(
        description="Consulta paginada (10 registros por página) del historial de intentos de acceso con "
        "ordenamiento estable y filtros combinables.",
        parameters=[FiltrosHistorialSerializer],
        responses={
            200: IntentoSerializer(many=True),
            400: OpenApiResponse(OpenApiTypes.OBJECT, "Filtro inválido."),
            401: SIN_SESION,
        },
    )
)
class Historial(generics.ListAPIView):
    serializer_class = IntentoSerializer
    filter_backends = [OrdenEstableFilter]
    ordering_fields = ["id", "fecha", "permitido", "medio", "motivo", "punto", "persona"]
    ordering = ["-fecha", "-id"]

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return Intento.objects.none()
        filtros = FiltrosHistorialSerializer(data=self.request.query_params)
        filtros.is_valid(raise_exception=True)
        datos = filtros.validated_data

        # 1. Aplicar SIEMPRE el alcance de permisos antes que cualquier filtro
        registros = intentos_visibles(self.request.user).select_related("punto")

        # 2. Aplicar filtros combinables sin ampliar el alcance
        if "resultado" in datos:
            registros = registros.filter(permitido=(datos["resultado"] == "permitido"))
        if "medio" in datos:
            registros = registros.filter(medio=datos["medio"])
        if "persona" in datos:
            registros = registros.filter(persona_id=datos["persona"])
        if "punto" in datos:
            registros = registros.filter(punto_id=datos["punto"])
        if "acceso" in datos:
            registros = registros.filter(punto_id=datos["acceso"])
        if "terreno" in datos:
            registros = registros.filter(punto__terreno_id=datos["terreno"])
        if "fecha" in datos:
            registros = registros.filter(fecha__date=datos["fecha"])
        if "fecha_desde" in datos:
            registros = registros.filter(fecha__date__gte=datos["fecha_desde"])
        if "fecha_hasta" in datos:
            registros = registros.filter(fecha__date__lte=datos["fecha_hasta"])

        return registros

    @extend_schema(exclude=True)
    def post(self, request, *args, **kwargs):
        raise PermissionDenied("Use los endpoints de /api/accesos/ para registrar intentos.")

    @extend_schema(exclude=True)
    def put(self, request, *args, **kwargs):
        raise PermissionDenied("El historial de accesos no puede modificarse.")

    @extend_schema(exclude=True)
    def patch(self, request, *args, **kwargs):
        raise PermissionDenied("El historial de accesos no puede modificarse.")

    @extend_schema(exclude=True)
    def delete(self, request, *args, **kwargs):
        raise PermissionDenied("El historial de accesos no puede eliminarse.")


class HistorialDetalle(APIView):
    @extend_schema(
        description="Consulta el detalle de un intento visible para el usuario autenticado.",
        responses={
            200: IntentoSerializer,
            401: SIN_SESION,
            404: OpenApiResponse(OpenApiTypes.OBJECT, "El intento no existe o está fuera del alcance permitido."),
        },
    )
    def get(self, request, pk):
        intento = get_object_or_404(intentos_visibles(request.user).select_related("punto"), pk=pk)
        return Response(IntentoSerializer(intento).data)

    @extend_schema(exclude=True)
    def put(self, request, pk):
        raise PermissionDenied("El historial de accesos no puede modificarse.")

    @extend_schema(exclude=True)
    def patch(self, request, pk):
        raise PermissionDenied("El historial de accesos no puede modificarse.")

    @extend_schema(exclude=True)
    def delete(self, request, pk):
        raise PermissionDenied("El historial de accesos no puede eliminarse.")
