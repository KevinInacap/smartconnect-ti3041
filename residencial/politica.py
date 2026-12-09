from django.db.models import Q

from .models import (
    CredencialRFID,
    Intento,
    Invitacion,
    Participacion,
    PermisoPunto,
    Persona,
    PuntoAcceso,
    Terreno,
    Vivienda,
)


def identidad(user):
    if not user or not user.is_authenticated:
        return None
    return getattr(user, "persona", None)


def terrenos_visibles(persona):
    return Terreno.objects.filter(
        Q(administrador=persona)
        | Q(viviendas__participaciones__persona=persona)
        | Q(empleos__persona=persona)
    ).distinct()


def visibles(modelo, user):
    base = modelo.objects.order_by("id")
    if user.is_staff:
        return base
    persona = identidad(user)
    if persona is None:
        return base.none()
    if modelo is Persona:
        return base.filter(pk=persona.pk)
    if modelo is Terreno:
        return terrenos_visibles(persona).order_by("id")
    if modelo is Vivienda:
        return base.filter(Q(terreno__administrador=persona) | Q(participaciones__persona=persona)).distinct()
    if modelo is PuntoAcceso:
        return base.filter(terreno__in=terrenos_visibles(persona))
    if modelo is CredencialRFID:
        return base.filter(
            Q(persona=persona)
            | Q(persona__participaciones__vivienda__terreno__administrador=persona)
            | Q(persona__empleos__terreno__administrador=persona)
        ).distinct()
    if modelo is Invitacion:
        return Invitacion.objects.filter(
            Q(solicitante=persona) | Q(acceso__terreno__administrador=persona)
        ).order_by("-emitida_en", "-id")
    raise ValueError("Modelo no soportado en consulta de visibilidad.")


def administra_vivienda(persona, vivienda):
    return persona is not None and Participacion.objects.filter(
        persona=persona,
        vivienda=vivienda,
        rol=Participacion.Rol.ADMIN,
    ).exists()


def puede_emitir_invitacion(persona, acceso):
    if persona is None:
        return False
    if acceso.terreno.administrador_id == persona.pk:
        return True
    es_propietario_admin = Participacion.objects.filter(
        persona=persona,
        vivienda__terreno_id=acceso.terreno_id,
        rol=Participacion.Rol.ADMIN,
    ).exists()
    tiene_permiso_acceso = PermisoPunto.objects.filter(
        persona=persona,
        punto=acceso,
        activo=True,
    ).exists()
    return es_propietario_admin and tiene_permiso_acceso


def intentos_visibles(user):
    registros = Intento.objects.order_by("-fecha", "-id")
    if user.is_staff:
        return registros
    persona = identidad(user)
    if persona is None:
        return registros.none()
    return registros.filter(
        Q(persona=persona)
        | Q(solicitante=persona)
        | Q(punto__terreno__administrador=persona)
    )
