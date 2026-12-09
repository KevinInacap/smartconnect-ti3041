import re
from collections.abc import Mapping

from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from .models import (
    AuditoriaDuracion,
    CredencialRFID,
    Intento,
    Invitacion,
    Participacion,
    Persona,
    PuntoAcceso,
    Terreno,
    Vivienda,
)

Cuenta = get_user_model()
PATRON_UID = re.compile(r"^[A-Z0-9][A-Z0-9:_-]{3,63}$")


def validar_texto_minimo(valor: str, minimo: int = 3, etiqueta: str = "nombre") -> str:
    limpio = valor.strip()
    if len(limpio) < minimo:
        raise serializers.ValidationError(f"El {etiqueta} debe tener al menos {minimo} caracteres válidos.")
    return limpio


class InfoProyectoSerializer(serializers.Serializer):
    autor = serializers.ListField(child=serializers.CharField(), read_only=True)
    asignatura = serializers.CharField(read_only=True)
    proyecto = serializers.CharField(read_only=True)
    descripcion = serializers.CharField(read_only=True)
    version = serializers.CharField(read_only=True)


class RegistroUsuarioSerializer(serializers.ModelSerializer):
    password = serializers.CharField(write_only=True, min_length=8, max_length=128, trim_whitespace=False)

    class Meta:
        model = Cuenta
        fields = ["id", "username", "password"]

    def to_internal_value(self, data):
        if isinstance(data, Mapping) and isinstance(data.get("username"), str):
            data = data.copy()
            data["username"] = Cuenta.normalize_username(data["username"])
        return super().to_internal_value(data)

    def create(self, validated_data):
        return Cuenta.objects.create_user(**validated_data)


class InicioSesionSerializer(TokenObtainPairSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["password"].trim_whitespace = False

    def validate(self, attrs):
        attrs[self.username_field] = Cuenta.normalize_username(attrs[self.username_field])
        return super().validate(attrs)


class TokensInicioSesionSerializer(serializers.Serializer):
    access = serializers.CharField(read_only=True)
    refresh = serializers.CharField(read_only=True)


class PersonaSerializer(serializers.ModelSerializer):
    nombre = serializers.CharField(min_length=3, max_length=100)

    class Meta:
        model = Persona
        fields = ["id", "codigo", "nombre"]

    def validate_nombre(self, value):
        return validar_texto_minimo(value, 3, "nombre")


class TerrenoSerializer(serializers.ModelSerializer):
    nombre = serializers.CharField(min_length=3, max_length=100)
    duracion_invitacion_minutos = serializers.IntegerField(min_value=5, max_value=1440, required=False, default=30)

    class Meta:
        model = Terreno
        fields = ["id", "codigo", "nombre", "administrador", "duracion_invitacion_minutos"]

    def validate_nombre(self, value):
        return validar_texto_minimo(value, 3, "nombre")


class EnTerrenoSerializer(serializers.ModelSerializer):
    def validate_terreno(self, terreno):
        if self.instance and self.instance.terreno_id != terreno.pk:
            raise serializers.ValidationError("El terreno se conserva para mantener vínculos e historial.")
        return terreno


class ViviendaSerializer(EnTerrenoSerializer):
    codigo = serializers.CharField(min_length=1, max_length=40)

    class Meta:
        model = Vivienda
        fields = ["id", "terreno", "codigo", "tipo"]

    def validate_codigo(self, value):
        limpio = value.strip()
        if not limpio:
            raise serializers.ValidationError("El código no puede estar vacío.")
        return limpio


class ProximidadSimulada(serializers.BooleanField):
    # En formularios HTML/multipart, la ausencia del campo significa «omitido».
    default_empty_html = serializers.empty


class PuntoSerializer(EnTerrenoSerializer):
    nombre = serializers.CharField(min_length=3, max_length=100)
    activo = ProximidadSimulada(default=True, required=False)

    class Meta:
        model = PuntoAcceso
        fields = ["id", "terreno", "codigo", "nombre", "activo"]

    def validate_nombre(self, value):
        return validar_texto_minimo(value, 3, "nombre")


class CredencialRFIDSerializer(serializers.ModelSerializer):
    uid = serializers.CharField(min_length=4, max_length=64)

    class Meta:
        model = CredencialRFID
        fields = ["id", "uid", "persona", "estado", "creada_en"]
        read_only_fields = ["id", "creada_en"]

    def validate_uid(self, value):
        normalizado = value.strip().upper()
        if not PATRON_UID.match(normalizado):
            raise serializers.ValidationError(
                "El UID debe tener entre 4 y 64 caracteres alfanuméricos (se admiten '-', '_' y ':')."
            )
        consulta = CredencialRFID.objects.filter(uid=normalizado)
        if self.instance is not None:
            consulta = consulta.exclude(pk=self.instance.pk)
        if consulta.exists():
            raise serializers.ValidationError("Ya existe una credencial registrada con este UID.")
        return normalizado


class ParticipacionSerializer(serializers.ModelSerializer):
    class Meta:
        model = Participacion
        fields = ["id", "persona", "vivienda", "rol", "creada"]
        read_only_fields = fields


class AsignacionSerializer(serializers.Serializer):
    persona = serializers.PrimaryKeyRelatedField(queryset=Persona.objects.all())
    rol = serializers.ChoiceField(choices=[Participacion.Rol.ARRENDATARIO, Participacion.Rol.CONVIVIENTE])


class AccesoUIDSerializer(serializers.Serializer):
    uid = serializers.CharField(min_length=1, max_length=128)
    acceso = serializers.IntegerField(min_value=1, required=False)
    punto = serializers.IntegerField(min_value=1, required=False, write_only=True)

    def validate_uid(self, value):
        limpio = value.strip().upper()
        if not limpio:
            raise serializers.ValidationError("El UID es obligatorio.")
        return limpio

    def validate(self, attrs):
        if "acceso" not in attrs and "punto" not in attrs:
            raise serializers.ValidationError({"acceso": "Este campo es obligatorio."})
        if "acceso" not in attrs:
            attrs["acceso"] = attrs["punto"]
        elif "punto" in attrs and attrs["punto"] != attrs["acceso"]:
            raise serializers.ValidationError({"punto": "Debe coincidir con el campo acceso."})
        return attrs


class AccesoMovilSerializer(serializers.Serializer):
    acceso = serializers.IntegerField(min_value=1, required=False)
    punto = serializers.IntegerField(min_value=1, required=False, write_only=True)
    cerca = ProximidadSimulada(required=False)

    def validate(self, attrs):
        if "acceso" not in attrs and "punto" not in attrs:
            raise serializers.ValidationError({"acceso": "Este campo es obligatorio."})
        if "acceso" not in attrs:
            attrs["acceso"] = attrs["punto"]
        elif "punto" in attrs and attrs["punto"] != attrs["acceso"]:
            raise serializers.ValidationError({"punto": "Debe coincidir con el campo acceso."})
        attrs.setdefault("cerca", True)
        return attrs


class CanjeInvitacionSerializer(serializers.Serializer):
    codigo_qr = serializers.CharField(min_length=1, max_length=200)
    acceso = serializers.IntegerField(min_value=1, required=False)
    punto = serializers.IntegerField(min_value=1, required=False, write_only=True)

    def validate_codigo_qr(self, value):
        limpio = value.strip()
        if not limpio:
            raise serializers.ValidationError("El código QR es obligatorio.")
        return limpio

    def validate(self, attrs):
        if "acceso" not in attrs and "punto" not in attrs:
            raise serializers.ValidationError({"acceso": "Este campo es obligatorio."})
        if "acceso" not in attrs:
            attrs["acceso"] = attrs["punto"]
        elif "punto" in attrs and attrs["punto"] != attrs["acceso"]:
            raise serializers.ValidationError({"punto": "Debe coincidir con el campo acceso."})
        return attrs


class VigenciaInvitacionSerializer(serializers.Serializer):
    codigo_qr = serializers.CharField(min_length=1, max_length=200)

    def validate_codigo_qr(self, value):
        limpio = value.strip()
        if not limpio:
            raise serializers.ValidationError("El código QR es obligatorio.")
        return limpio


class InvitacionCrearSerializer(serializers.Serializer):
    nombre_invitado = serializers.CharField(min_length=3, max_length=100)
    acceso = serializers.PrimaryKeyRelatedField(queryset=PuntoAcceso.objects.select_related("terreno"))
    duracion_minutos = serializers.IntegerField(required=False, write_only=True)
    vence_en = serializers.DateTimeField(required=False, write_only=True)

    def validate_nombre_invitado(self, value):
        return validar_texto_minimo(value, 3, "nombre del invitado")

    def validate(self, attrs):
        if "duracion_minutos" in self.initial_data or "vence_en" in self.initial_data:
            raise serializers.ValidationError(
                {"detail": "La duración y el vencimiento se calculan exclusivamente en el servidor."}
            )
        acceso = attrs["acceso"]
        if not acceso.activo:
            raise serializers.ValidationError({"acceso": "El punto de acceso indicado está deshabilitado."})
        return attrs


class InvitacionSerializer(serializers.ModelSerializer):
    estado = serializers.SerializerMethodField()
    link_qr = serializers.SerializerMethodField()

    class Meta:
        model = Invitacion
        fields = [
            "id",
            "solicitante",
            "nombre_invitado",
            "acceso",
            "duracion_minutos",
            "emitida_en",
            "vence_en",
            "estado",
            "usada_en",
            "link_qr",
            "codigo_qr",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.ChoiceField(choices=Invitacion.Estado.choices))
    def get_estado(self, obj) -> str:
        if obj.estado == Invitacion.Estado.VIGENTE and timezone.now() > obj.vence_en:
            return Invitacion.Estado.VENCIDA
        return obj.estado

    @extend_schema_field(serializers.URLField())
    def get_link_qr(self, obj) -> str:
        ruta = reverse("invitacion-qr", args=[obj.pk])
        request = self.context.get("request")
        return request.build_absolute_uri(ruta) if request else ruta


class DuracionTerrenoSerializer(serializers.Serializer):
    duracion_invitacion_minutos = serializers.IntegerField(min_value=5, max_value=1440, required=False)
    duracion_minutos = serializers.IntegerField(min_value=5, max_value=1440, required=False, write_only=True)

    def validate(self, attrs):
        valor = attrs.get("duracion_invitacion_minutos", attrs.get("duracion_minutos"))
        if valor is None:
            raise serializers.ValidationError(
                {"duracion_invitacion_minutos": "Indique una duración entera entre 5 y 1440 minutos."}
            )
        attrs["duracion_invitacion_minutos"] = valor
        return attrs


class DuracionInvitacionSerializer(serializers.Serializer):
    duracion_minutos = serializers.IntegerField(min_value=5, max_value=1440, required=False)
    duracion_invitacion_minutos = serializers.IntegerField(min_value=5, max_value=1440, required=False, write_only=True)

    def validate(self, attrs):
        valor = attrs.get("duracion_minutos", attrs.get("duracion_invitacion_minutos"))
        if valor is None:
            raise serializers.ValidationError(
                {"duracion_minutos": "Indique una duración entera entre 5 y 1440 minutos."}
            )
        attrs["duracion_minutos"] = valor
        return attrs


class AuditoriaDuracionSerializer(serializers.ModelSerializer):
    class Meta:
        model = AuditoriaDuracion
        fields = ["id", "usuario", "fecha", "alcance", "terreno", "invitacion", "valor_anterior", "valor_nuevo"]
        read_only_fields = fields


class SolicitudSerializer(serializers.Serializer):
    punto = serializers.IntegerField(min_value=1, required=False)
    acceso = serializers.IntegerField(min_value=1, required=False, write_only=True)
    medio = serializers.ChoiceField(choices=["app", "rfid", "movil", "uid"], default="app", required=False)
    cerca = ProximidadSimulada(required=False)
    uid = serializers.CharField(max_length=128, required=False, write_only=True)

    def validate(self, attrs):
        if "punto" not in attrs and "acceso" not in attrs:
            raise serializers.ValidationError({"punto": "Este campo es obligatorio."})
        if "punto" not in attrs:
            attrs["punto"] = attrs["acceso"]
        elif "acceso" in attrs and attrs["acceso"] != attrs["punto"]:
            raise serializers.ValidationError({"acceso": "Debe coincidir con el campo punto."})

        es_movil = attrs.get("medio", "app") in {"app", "movil"}
        if es_movil:
            if "uid" in attrs:
                raise serializers.ValidationError("Para acceso móvil/app, omita uid.")
            attrs.setdefault("cerca", True)
        else:
            if "uid" not in attrs or "cerca" in attrs:
                raise serializers.ValidationError("Para acceso RFID/UID, envíe uid y omita cerca.")
        return attrs


class IntentoSerializer(serializers.ModelSerializer):
    acceso = serializers.IntegerField(source="punto_id", read_only=True)
    terreno = serializers.IntegerField(source="punto.terreno_id", read_only=True)
    resultado = serializers.SerializerMethodField()

    class Meta:
        model = Intento
        fields = [
            "id",
            "fecha",
            "punto",
            "acceso",
            "terreno",
            "persona",
            "solicitante",
            "invitacion",
            "nombre_invitado",
            "medio",
            "permitido",
            "resultado",
            "motivo",
            "huella",
        ]
        read_only_fields = fields

    @extend_schema_field(serializers.ChoiceField(choices=["permitido", "denegado"]))
    def get_resultado(self, obj) -> str:
        return "permitido" if obj.permitido else "denegado"


class ResultadoFiltroField(serializers.ChoiceField):
    def to_internal_value(self, data):
        if isinstance(data, str):
            normalizado = data.strip().lower()
            mapa = {
                "permitido": "permitido",
                "true": "permitido",
                "1": "permitido",
                "autorizado": "permitido",
                "denegado": "denegado",
                "false": "denegado",
                "0": "denegado",
            }
            if normalizado in mapa:
                data = mapa[normalizado]
        return super().to_internal_value(data)


class FiltrosHistorialSerializer(serializers.Serializer):
    resultado = ResultadoFiltroField(choices=["permitido", "denegado"], required=False)
    medio = serializers.ChoiceField(choices=Intento.Medio.choices, required=False)
    persona = serializers.IntegerField(min_value=1, required=False)
    punto = serializers.IntegerField(min_value=1, required=False)
    acceso = serializers.IntegerField(min_value=1, required=False)
    terreno = serializers.IntegerField(min_value=1, required=False)
    fecha = serializers.DateField(required=False)
    fecha_desde = serializers.DateField(required=False)
    fecha_hasta = serializers.DateField(required=False)

    def validate(self, attrs):
        desde = attrs.get("fecha_desde")
        hasta = attrs.get("fecha_hasta")
        if desde and hasta and desde > hasta:
            raise serializers.ValidationError({"fecha_desde": "fecha_desde no puede ser posterior a fecha_hasta."})
        return attrs
