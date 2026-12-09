import secrets

from django.conf import settings
from django.core.validators import MaxValueValidator, MinLengthValidator, MinValueValidator
from django.db import models
from django.utils.crypto import salted_hmac

PROTECT = models.PROTECT


def generar_codigo_qr():
    return secrets.token_urlsafe(32)


class Persona(models.Model):
    codigo = models.SlugField(unique=True)
    nombre = models.CharField(max_length=100, validators=[MinLengthValidator(3)])
    cuenta = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="persona",
    )

    def __str__(self):
        return self.nombre


class Terreno(models.Model):
    codigo = models.SlugField(unique=True)
    nombre = models.CharField(max_length=100, validators=[MinLengthValidator(3)])
    administrador = models.ForeignKey(Persona, on_delete=PROTECT, related_name="terrenos_administrados")
    duracion_invitacion_minutos = models.PositiveIntegerField(
        default=30,
        validators=[MinValueValidator(5), MaxValueValidator(1440)],
    )

    def __str__(self):
        return self.nombre


class Vivienda(models.Model):
    class Tipo(models.TextChoices):
        CASA = "casa", "Casa"
        DEPTO = "departamento", "Departamento"

    terreno = models.ForeignKey(Terreno, on_delete=PROTECT, related_name="viviendas")
    codigo = models.CharField(max_length=40)
    tipo = models.CharField(max_length=15, choices=Tipo)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["terreno", "codigo"], name="vivienda_por_terreno")]

    def __str__(self):
        return f"{self.terreno} / {self.codigo}"


class PuntoAcceso(models.Model):
    terreno = models.ForeignKey(Terreno, on_delete=PROTECT, related_name="puntos")
    codigo = models.CharField(max_length=40)
    nombre = models.CharField(max_length=100, validators=[MinLengthValidator(3)])
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["terreno", "codigo"], name="punto_por_terreno")]

    def __str__(self):
        return f"{self.terreno} / {self.nombre}"


class Participacion(models.Model):
    class Rol(models.TextChoices):
        ADMIN = "propietario_administrador", "Propietario administrador"
        PROPIETARIO = "propietario", "Propietario"
        ARRENDATARIO = "arrendatario", "Arrendatario"
        CONVIVIENTE = "conviviente", "Conviviente"

    persona = models.ForeignKey(Persona, on_delete=PROTECT, related_name="participaciones")
    vivienda = models.ForeignKey(Vivienda, on_delete=PROTECT, related_name="participaciones")
    rol = models.CharField(max_length=25, choices=Rol)
    creada = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["persona", "vivienda"], name="participacion_unica")]


class Empleo(models.Model):
    persona = models.ForeignKey(Persona, on_delete=PROTECT, related_name="empleos")
    terreno = models.ForeignKey(Terreno, on_delete=PROTECT, related_name="empleos")

    class Meta:
        constraints = [models.UniqueConstraint(fields=["persona", "terreno"], name="empleo_unico")]


class Credencial(models.Model):
    persona = models.ForeignKey(Persona, on_delete=PROTECT, related_name="credenciales")
    huella = models.CharField(max_length=64, unique=True, editable=False)
    activa = models.BooleanField(default=True)

    @staticmethod
    def identificar(uid):
        return salted_hmac("smartconnect.rfid.v1", uid, algorithm="sha256").hexdigest()


class CredencialRFID(models.Model):
    class Estado(models.TextChoices):
        ACTIVA = "activa", "Activa"
        BLOQUEADA = "bloqueada", "Bloqueada"
        INACTIVA = "inactiva", "Inactiva"

    uid = models.CharField(max_length=64, unique=True, validators=[MinLengthValidator(4)])
    persona = models.ForeignKey(Persona, on_delete=PROTECT, related_name="credenciales_rfid")
    estado = models.CharField(max_length=15, choices=Estado, default=Estado.ACTIVA)
    creada_en = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.uid} ({self.estado})"


class LectorDispositivo(models.Model):
    acceso = models.ForeignKey(PuntoAcceso, on_delete=PROTECT, related_name="lectores")
    nombre = models.CharField(max_length=100, validators=[MinLengthValidator(3)])
    clave_dispositivo = models.CharField(max_length=64, unique=True, editable=False)
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    @staticmethod
    def hash_token(token_plano: str) -> str:
        return salted_hmac("smartconnect.lector.v1", token_plano, algorithm="sha256").hexdigest()

    def __str__(self):
        return f"{self.nombre} -> {self.acceso}"


class PermisoPunto(models.Model):
    persona = models.ForeignKey(Persona, on_delete=PROTECT, related_name="permisos")
    punto = models.ForeignKey(PuntoAcceso, on_delete=PROTECT, related_name="permisos")
    activo = models.BooleanField(default=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["persona", "punto"], name="permiso_punto_unico")]


class Invitacion(models.Model):
    class Estado(models.TextChoices):
        VIGENTE = "vigente", "Vigente"
        UTILIZADA = "utilizada", "Utilizada"
        REVOCADA = "revocada", "Revocada"
        VENCIDA = "vencida", "Vencida"

    solicitante = models.ForeignKey(Persona, on_delete=PROTECT, related_name="invitaciones_emitidas")
    nombre_invitado = models.CharField(max_length=100, validators=[MinLengthValidator(3)])
    acceso = models.ForeignKey(PuntoAcceso, on_delete=PROTECT, related_name="invitaciones")
    codigo_qr = models.CharField(max_length=80, unique=True, default=generar_codigo_qr)
    duracion_minutos = models.PositiveIntegerField(validators=[MinValueValidator(5), MaxValueValidator(1440)])
    emitida_en = models.DateTimeField(auto_now_add=True)
    vence_en = models.DateTimeField()
    estado = models.CharField(max_length=15, choices=Estado, default=Estado.VIGENTE)
    usada_en = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.nombre_invitado} ({self.estado})"


class AuditoriaDuracion(models.Model):
    class Alcance(models.TextChoices):
        TERRENO = "terreno", "Terreno"
        INVITACION = "invitacion", "Invitación"

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=PROTECT, related_name="auditorias_duracion")
    fecha = models.DateTimeField(auto_now_add=True)
    alcance = models.CharField(max_length=15, choices=Alcance)
    terreno = models.ForeignKey(
        Terreno,
        null=True,
        blank=True,
        on_delete=PROTECT,
        related_name="auditorias_duracion",
    )
    invitacion = models.ForeignKey(
        Invitacion,
        null=True,
        blank=True,
        on_delete=PROTECT,
        related_name="auditorias_duracion",
    )
    valor_anterior = models.PositiveIntegerField()
    valor_nuevo = models.PositiveIntegerField()


class Intento(models.Model):
    class Medio(models.TextChoices):
        UID = "uid", "UID"
        MOVIL = "movil", "Móvil"
        QR = "qr", "QR"
        APP = "app", "App"
        RFID = "rfid", "RFID"

    persona = models.ForeignKey(Persona, null=True, blank=True, on_delete=PROTECT, related_name="intentos")
    punto = models.ForeignKey(PuntoAcceso, on_delete=PROTECT, related_name="intentos")
    medio = models.CharField(max_length=10, choices=Medio)
    huella = models.CharField(max_length=64, blank=True)
    permitido = models.BooleanField()
    motivo = models.CharField(max_length=80)
    invitacion = models.ForeignKey(
        Invitacion,
        null=True,
        blank=True,
        on_delete=PROTECT,
        related_name="intentos",
    )
    solicitante = models.ForeignKey(
        Persona,
        null=True,
        blank=True,
        on_delete=PROTECT,
        related_name="intentos_invitados",
    )
    nombre_invitado = models.CharField(max_length=100, blank=True)
    fecha = models.DateTimeField(auto_now_add=True, db_index=True)


IntentoAcceso = Intento
