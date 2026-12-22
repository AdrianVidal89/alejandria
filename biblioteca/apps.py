import logging
import os
import sys
import threading

from django.apps import AppConfig
from django.conf import settings

log = logging.getLogger(__name__)


def _es_la_web():
    """Solo la web lleva vigilante dentro, y uno.

    `runserver` arranca dos procesos (el que recarga y el que sirve, este con
    RUN_MAIN=true): con uno en cada uno, los dos archivaban el mismo fichero a la
    vez. Y un `manage.py migrate` no tiene que ponerse a vigilar nada.
    """
    if os.path.basename(sys.argv[0]) != "manage.py":
        return True  # gunicorn
    if sys.argv[1:2] != ["runserver"]:
        return False
    return os.environ.get("RUN_MAIN") == "true" or "--noreload" in sys.argv


class BibliotecaConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "biblioteca"
    verbose_name = "Biblioteca"

    def ready(self):
        from . import senales  # noqa: F401

        # El vigilante puede ir como hilo dentro del proceso web (escritorio,
        # cuesta ~0 MB) o como proceso aparte (Docker). Nunca los dos: en Docker
        # la web arranca con ALEJANDRIA_VIGILANTE=0.
        if settings.VIGILANTE_ACTIVO and _es_la_web():
            from .vigilante import bucle

            if not any(h.name == "alejandria-vigilante" for h in threading.enumerate()):
                hilo = threading.Thread(
                    target=bucle, name="alejandria-vigilante", daemon=True
                )
                hilo.start()
                log.info("Vigilante del buzón arrancado dentro del proceso web.")
