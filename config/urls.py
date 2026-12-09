from django.contrib import admin
from django.contrib.auth.views import LoginView, LogoutView
from django.http import JsonResponse
from django.urls import include, path, reverse_lazy
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenRefreshView

from residencial.panel import historial_web
from residencial.views import (
    AccesoInvitacionView,
    AccesoMovilView,
    AccesoUIDView,
    CredencialRFIDViewSet,
    Historial,
    HistorialDetalle,
    InfoAPIView,
    InicioSesion,
    InvitacionViewSet,
    PersonaViewSet,
    PuntoViewSet,
    RegistrarUsuario,
    SolicitarAcceso,
    TerrenoViewSet,
    VigenciaInvitacionView,
    ViviendaViewSet,
)


def error_404_json(request, exception=None):
    return JsonResponse(
        {"detail": "La ruta o el recurso solicitado no existe.", "status_code": 404},
        status=404,
    )


def error_500_json(request):
    return JsonResponse(
        {"detail": "Error interno del servidor.", "status_code": 500},
        status=500,
    )


handler404 = "config.urls.error_404_json"
handler500 = "config.urls.error_500_json"

router = DefaultRouter()
router.register("personas", PersonaViewSet)
router.register("terrenos", TerrenoViewSet)
router.register("viviendas", ViviendaViewSet)
router.register("puntos-acceso", PuntoViewSet)
router.register("credenciales", CredencialRFIDViewSet, basename="credencial")
router.register("invitaciones", InvitacionViewSet, basename="invitacion")

urlpatterns = [
    path("", RedirectView.as_view(pattern_name="historial-web")),
    path("historial/", historial_web, name="historial-web"),
    path(
        "historial/ingresar/",
        LoginView.as_view(
            template_name="residencial/ingresar.html",
            next_page=reverse_lazy("historial-web"),
            redirect_authenticated_user=True,
        ),
        name="ingresar-historial",
    ),
    path("historial/salir/", LogoutView.as_view(next_page=reverse_lazy("ingresar-historial")), name="salir-historial"),
    path("admin/", admin.site.urls),
    path("api/info/", InfoAPIView.as_view(), name="api-info"),
    path("api/usuarios/", RegistrarUsuario.as_view()),
    path("api/token/", InicioSesion.as_view()),
    path("api/token/refresh/", TokenRefreshView.as_view()),
    path("api/accesos/uid/", AccesoUIDView.as_view(), name="acceso-uid"),
    path("api/accesos/movil/", AccesoMovilView.as_view(), name="acceso-movil"),
    path("api/accesos/invitacion/", AccesoInvitacionView.as_view(), name="acceso-invitacion"),
    path("api/accesos/invitacion/vigencia/", VigenciaInvitacionView.as_view(), name="vigencia-invitacion"),
    path("api/accesos/solicitudes/", SolicitarAcceso.as_view()),
    path("api/historial/", Historial.as_view()),
    path("api/historial/<int:pk>/", HistorialDetalle.as_view()),
    path("api/esquema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
    path("api/", include(router.urls)),
]
