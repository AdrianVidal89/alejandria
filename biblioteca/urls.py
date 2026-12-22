from django.templatetags.static import static
from django.urls import path
from django.shortcuts import redirect

from . import vistas

app_name = "biblioteca"


def _estatico(nombre):
    # Se resuelve al pedirlo: el nombre lleva una huella que no se conoce hasta
    # que collectstatic ha corrido, y a collectstatic le toca importar esto.
    return lambda peticion: redirect(static(nombre))


urlpatterns = [
    path("", vistas.biblioteca, name="biblioteca"),
    path("doc/<int:pk>/", vistas.documento, name="documento"),
    path("doc/<int:pk>/panel/", vistas.panel, name="panel"),
    path("doc/<int:pk>/afines/", vistas.afines, name="afines"),
    path("doc/<int:pk>/guardar/", vistas.guardar, name="guardar"),
    path("doc/<int:pk>/fichero/", vistas.fichero, name="fichero"),
    path("doc/<int:pk>/descargar/", vistas.fichero, {"adjunto": True}, name="descargar"),
    path("doc/<int:pk>/ver/", vistas.ver, name="ver"),
    path("doc/<int:pk>/vista/", vistas.vista, name="vista"),
    path("doc/<int:pk>/miniatura/", vistas.miniatura, name="miniatura"),
    path("doc/<int:pk>/mover/", vistas.mover, name="mover"),
    path("rapido/", vistas.rapido, name="rapido"),
    path("acciones/", vistas.acciones, name="acciones"),
    path("descargar-varios/", vistas.descargar_varios, name="descargar_varios"),
    path("subir/", vistas.subir, name="subir"),
    path("organizar/", vistas.organizar, name="organizar"),
    path("organizar/guardar/", vistas.organizar_guardar, name="organizar_guardar"),
    path("estado/", vistas.estado, name="estado"),
    path("salud/", vistas.salud, name="salud"),
    path("estado/escanear/", vistas.escanear_ahora, name="escanear"),
    path("acceder/", vistas.acceder, name="acceder"),
    path("salir/", vistas.salir, name="salir"),

    # El icono, también en la raíz: el navegador y el iPad lo piden ahí a pelo
    # cuando guardan un marcador, sin mirar las etiquetas de la página.
    path("favicon.ico", _estatico("biblioteca/favicon.ico")),
    path("apple-touch-icon.png", _estatico("biblioteca/icono-180.png")),
    path("apple-touch-icon-precomposed.png", _estatico("biblioteca/icono-180.png")),
]
