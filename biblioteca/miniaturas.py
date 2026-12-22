"""Miniaturas: se generan bajo demanda, en un subproceso, y se cachean en disco.

Nunca se carga una imagen en el proceso de Django (nada de Pillow): tira de
`pdftoppm` (poppler) y `vipsthumbnail` (o ImageMagick), con límite de memoria y
de tiempo, de forma que un escaneo de 600 ppp no pueda tumbar el NAS.
"""
import logging
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

from django.conf import settings

log = logging.getLogger(__name__)

PDFTOPPM = shutil.which("pdftoppm")
# vipsthumbnail es la opción preferida para imágenes: hace el trabajo en streaming
# y con una fracción de la memoria de ImageMagick (importa en un NAS de 4 GB).
VIPS = shutil.which("vipsthumbnail")
CONVERT = shutil.which("convert") or shutil.which("magick")
PRLIMIT = shutil.which("prlimit")

ANCHO_GRANDE = 1600   # la vista previa de los formatos que el navegador no pinta

# Cuántas a la vez. La rejilla pide sesenta de golpe: sin tope, cuatro procesos
# de 220 MB no caben en el contenedor, y además ocupan los cuatro hilos de la
# web y la aplicación entera se queda parada hasta que terminan.
_turno = threading.BoundedSemaphore(max(1, settings.MINIATURAS_A_LA_VEZ))


class Ocupado(Exception):
    """Ya se están haciendo todas las que caben: que vuelva a pedirla."""


def _limitar_memoria():
    import resource

    tope = settings.MINIATURA_LIMITE_MB * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (tope, tope))


def _correr(orden):
    # prlimit pone el tope desde fuera; preexec_fn obliga a duplicar el proceso
    # de Django y no es seguro con hilos. Se deja solo para donde no exista.
    extra = {}
    if PRLIMIT:
        orden = [PRLIMIT, f"--as={settings.MINIATURA_LIMITE_MB * 1024 * 1024}", *orden]
    else:
        extra["preexec_fn"] = _limitar_memoria
    try:
        subprocess.run(
            orden, check=True, timeout=settings.MINIATURA_TIMEOUT,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **extra,
        )
        return True
    except (subprocess.SubprocessError, OSError) as e:
        log.info("Miniatura fallida (%s): %s", orden[0], e)
        return False


def ruta_cache(documento, grande=False):
    clave = documento.hash or f"id{documento.pk}"
    return Path(settings.MINIATURAS_DIR) / clave[:2] / f"{clave}{'-g' if grande else ''}.jpg"


def _orden(documento, origen, destino, ancho):
    """La orden que genera la miniatura en `destino`, o None si no hay forma."""
    if documento.es_pdf and PDFTOPPM:
        return [
            PDFTOPPM, "-jpeg", "-f", "1", "-l", "1",
            "-scale-to-x", str(ancho), "-scale-to-y", "-1",
            "-singlefile", str(origen), str(destino.with_suffix("")),
        ]
    if documento.es_imagen and VIPS:
        return [VIPS, str(origen), "--size", f"{ancho}x{ancho}",
                "--output", f"{destino}[Q=78,strip]"]
    if documento.es_imagen and CONVERT:
        return [
            CONVERT, "-limit", "memory", f"{settings.MINIATURA_LIMITE_MB // 2}MiB",
            "-limit", "map", f"{settings.MINIATURA_LIMITE_MB}MiB",
            f"{origen}[0]", "-auto-orient", "-thumbnail", f"{ancho}x{ancho}>",
            "-quality", "78", str(destino),
        ]
    return None


def obtener(documento, grande=False):
    """Devuelve la ruta de la miniatura, generándola si hace falta. None si no hay.

    Lanza `Ocupado` si hay que generarla y no queda turno.
    """
    if not settings.MINIATURAS_ACTIVAS:
        return None
    destino = ruta_cache(documento, grande)
    if destino.is_file():
        return destino
    # De los que no se dejan (PDF roto o con contraseña) se apunta el fracaso:
    # si no, cada visita volvía a gastar hasta 25 segundos en intentarlo.
    fallida = destino.with_suffix(".falla")
    origen = documento.ruta_absoluta
    if fallida.is_file() or not origen.is_file():
        return None
    ancho = ANCHO_GRANDE if grande else settings.MINIATURA_ANCHO
    if _orden(documento, origen, destino, ancho) is None:
        return None

    if not _turno.acquire(blocking=False):
        raise Ocupado
    try:
        destino.parent.mkdir(parents=True, exist_ok=True)
        # Se hace aparte y se mueve entera: nadie llega a ver una a medias.
        with tempfile.TemporaryDirectory(dir=settings.MINIATURAS_DIR) as tmp:
            generada = Path(tmp) / "m.jpg"
            if (_correr(_orden(documento, origen, generada, ancho))
                    and generada.is_file() and generada.stat().st_size):
                generada.replace(destino)
                return destino
        fallida.touch()
        return None
    finally:
        _turno.release()


def olvidar(documento):
    for grande in (False, True):
        ruta = ruta_cache(documento, grande)
        for r in (ruta, ruta.with_suffix(".falla")):
            try:
                r.unlink(missing_ok=True)
            except OSError:
                pass
