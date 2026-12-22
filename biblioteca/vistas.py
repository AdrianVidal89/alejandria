"""Vistas de Alejandria.

Todo se renderiza en el servidor con plantillas de Django. Los paneles se
refrescan pidiendo trozos de HTML (el parámetro `parcial`), así que no hay
framework de JavaScript, ni compilación, ni un solo megabyte de node_modules.
"""
import datetime as dt
import hashlib
import logging
import os
import re
import tempfile
import zipfile
import mimetypes
import threading
import time
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Sum
from django.http import (
    FileResponse, Http404, HttpResponse, HttpResponseBadRequest, JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import get_conditional_response
from django.utils.http import http_date, url_has_allowed_host_and_scheme
from django.templatetags.static import static
from django.views.decorators.http import require_POST

from . import busqueda, carpetas as arbol_carpetas, escaner, miniaturas, vista_previa
from .models import (
    BusquedaGuardada, CampoPersonalizado, Corresponsal, Documento, Etiqueta,
    Registro, TipoDocumento, ValorCampo, normaliza,
)
from .vistas_filtros import (
    FACETAS, ORDENES, _etiquetas, conjunto, cuenta_por_rama, dentro_de, en_arbol,
    enteros, es_entero, filtrar, modo_etiquetas, recuento_etiquetas, recuento_simple,
    sin_clasificar, solo_de_esta_carpeta,
)

log = logging.getLogger(__name__)


def acceso(vista):
    """Login obligatorio solo si ALEJANDRIA_LOGIN=1 (en Tailscale suele sobrar)."""
    protegida = login_required(vista)

    def envoltorio(peticion, *args, **kwargs):
        destino = protegida if settings.EXIGIR_LOGIN else vista
        return destino(peticion, *args, **kwargs)

    envoltorio.__name__ = vista.__name__
    return envoltorio


# --- Barra lateral ------------------------------------------------------------
def _arbol_etiquetas(peticion):
    """Etiquetas en árbol con el recuento de documentos que quedan bajo cada una.

    Se esconde una etiqueta si no alcanza a ningún documento del conjunto —sin
    contar el propio filtro de etiquetas— y también si no se cruza con las ya
    elegidas (`sin_cruce`). Esta segunda antes se pintaba atenuada en vez de
    desaparecer, para poder cruzarla igualmente; la lista se ensuciaba con
    etiquetas que no llevaban a ninguna parte, así que ahora se va. Con el modo
    «cualquiera» no se esconde nada por este motivo: ahí se suman, no se cruzan.

    Una etiqueta con descendencia visible se queda aunque ella misma no cruce:
    si se fuera, sus hijas colgarían de la nada.
    """
    resultado, alcance, _ = recuento_etiquetas(peticion)
    elegidas = set(enteros(peticion, "etiqueta"))
    exigir_todas = modo_etiquetas(peticion) == "y"

    salida = []
    for e in reversed(_etiquetas(peticion)):  # las hijas antes que su madre
        e.total = resultado.get(e.pk, 0)
        e.alcance = alcance.get(e.pk, 0)
        e.elegida = e.pk in elegidas
        e.sin_cruce = exigir_todas and not e.elegida and not e.total
        debajo = any(h.visible for h in e.hijas_arbol)
        e.visible = e.elegida or debajo or bool(e.alcance and not e.sin_cruce)
        if e.visible:
            salida.append(e)
    salida.reverse()
    return salida


def _arbol_completo():
    """Todas las etiquetas en árbol, también las que no usa ningún documento.

    El árbol de la barra lateral esconde las etiquetas vacías, que es lo que se
    quiere mientras filtras. En Organizar sobran justo las contrarias: se viene
    aquí a ver qué hay de más, y una etiqueta que no usa nadie es la primera
    candidata a borrar. Si no se lista, no hay forma de quitarla.

    `propios` son los documentos que llevan puesta esa etiqueta; `alcance`
    cuenta además los de sus hijas, sin repetir los que llevan las dos.
    """
    arbol = en_arbol()
    alcance, propios = cuenta_por_rama(Documento.objects.visibles(), arbol)
    for e in arbol:
        e.propios = propios.get(e.pk, 0)
        e.alcance = alcance.get(e.pk, 0)
    return arbol


def contexto_lateral(peticion):
    cuenta_corr = recuento_simple(peticion, "corresponsal", "corresponsal")
    cuenta_tipo = recuento_simple(peticion, "tipo", "tipo")
    cuenta_anio = recuento_simple(peticion, "anio", "fecha")

    elegidos_corr = set(enteros(peticion, "corresponsal"))
    elegidos_tipo = set(enteros(peticion, "tipo"))
    elegidos_anio = set(enteros(peticion, "anio"))

    corresponsales = []
    for c in Corresponsal.objects.all():
        c.total = cuenta_corr.get(c.pk, 0)
        c.elegido = c.pk in elegidos_corr
        if c.total or c.elegido:
            corresponsales.append(c)

    tipos = []
    for t in TipoDocumento.objects.all():
        t.total = cuenta_tipo.get(t.pk, 0)
        t.elegido = t.pk in elegidos_tipo
        if t.total or t.elegido:
            tipos.append(t)

    anios = [
        {"anio": a, "n": cuenta_anio.get(a, 0), "elegido": a in elegidos_anio}
        for a in sorted(set(cuenta_anio) | elegidos_anio, reverse=True)
    ]

    # Las colecciones se cuentan con todos los filtros puestos menos el ámbito,
    # para que digan cuántos de los documentos que estás viendo son favoritos.
    ambito = conjunto(peticion, excepto={"vista"})

    # Los filtros puestos, agrupados por clase: la barra de filtros los usa
    # para decir en cada desplegable qué hay elegido sin abrirlo.
    activos = _filtros_activos(peticion)
    resumen = {}
    for f in activos:
        resumen.setdefault(f["clase"], []).append(f["texto"])

    return {
        "arbol": _arbol_etiquetas(peticion),
        "corresponsales": corresponsales,
        "tipos": tipos,
        "anios": anios,
        "guardadas": BusquedaGuardada.objects.all(),
        "totales": {
            "todos": ambito.count(),
            # Este se cuenta sobre toda la biblioteca, no sobre lo filtrado: es
            # un aviso de trabajo pendiente y tiene que decir la verdad aunque
            # estés mirando otra cosa.
            "por_revisar": Documento.objects.filter(papelera=False, por_revisar=True).count(),
            "favoritos": ambito.filter(favorito=True).count(),
            "sin_clasificar": sin_clasificar(ambito).count(),
            "duplicados": ambito.duplicados().count(),
            "problemas": ambito.exclude(estado=Documento.OK).count(),
            "papelera": Documento.objects.filter(papelera=True).count(),
            # Lo que sigue físicamente en la carpeta del buzón. No es lo mismo
            # que «Recién llegados»: eso se apaga en cuanto catalogas, pero el
            # fichero se queda ahí hasta que lo mueves a su carpeta.
            "en_buzon": (
                dentro_de(Documento.objects.visibles(), settings.CARPETA_BUZON).count()
                if settings.CARPETA_BUZON else 0
            ),
        },
        "carpeta_buzon": settings.CARPETA_BUZON,
        "activos": activos,
        "resumen": resumen,
    }


def _filtros_activos(peticion):
    """Lista de los filtros puestos, para pintarlos como pastillas quitables."""
    activos = []
    get = peticion.GET
    if get.get("q"):
        activos.append({"clase": "busqueda", "clave": "q", "valor": None,
                        "texto": f"«{get['q']}»"})
    elegidas = set(enteros(peticion, "etiqueta"))
    for e in (x for x in _etiquetas(peticion) if x.pk in elegidas):
        activos.append({"clase": "etiqueta", "clave": "etiqueta", "valor": e.pk,
                        "texto": e.ruta_nombre, "color": e.color})
    for c in Corresponsal.objects.filter(pk__in=enteros(peticion, "corresponsal")):
        activos.append({"clase": "corresponsal", "clave": "corresponsal", "valor": c.pk,
                        "texto": c.nombre})
    for t in TipoDocumento.objects.filter(pk__in=enteros(peticion, "tipo")):
        activos.append({"clase": "tipo", "clave": "tipo", "valor": t.pk, "texto": t.nombre})
    for a in enteros(peticion, "anio"):
        activos.append({"clase": "anio", "clave": "anio", "valor": a, "texto": str(a)})
    if get.get("carpeta"):
        activos.append({"clase": "carpeta", "clave": "carpeta", "valor": None,
                        "texto": get["carpeta"]})
    if get.get("ext"):
        activos.append({"clase": "ext", "clave": "ext", "valor": None,
                        "texto": get["ext"].upper()})
    return activos


# --- Navegación por carpetas (modo clásico) -----------------------------------
NAVEGACIONES = ("alejandria", "clasico")


def _navegacion(peticion):
    """Cuál de los dos modos de navegar manda: el de siempre o el de carpetas.

    Se elige con `?nav=` y se recuerda en una cookie, igual que la presentación
    en lista o en rejilla: quien trabaja a carpetas no quiere volver a pulsarlo
    en cada visita.
    """
    pedido = peticion.GET.get("nav")
    if not pedido and any(peticion.GET.get(c) for c in ("vista", *FACETAS)):
        # Un enlace con filtros («Recién llegados», una etiqueta desde Organizar)
        # se enseña con filtros aunque se trabaje a carpetas: recortado a la raíz
        # saldría vacío. La costumbre guardada no se toca.
        return "alejandria"
    pedido = pedido or peticion.COOKIES.get("nav")
    return pedido if pedido in NAVEGACIONES else "alejandria"


def contexto_carpetas(carpeta, carpetas_disco):
    """El árbol, las subcarpetas y las migas de pan del modo clásico.

    `carpetas_disco` viene ya calculado del contexto lateral: recorrer la
    biblioteca entera dos veces en la misma petición es justo lo que no hay que
    hacerle a un NAS.
    """
    rutas = Documento.objects.visibles().values_list("ruta", flat=True)
    mapa = arbol_carpetas.armar(rutas, carpetas_disco)
    return {
        "arbol_carpetas": arbol_carpetas.ramas(mapa, carpeta),
        "subcarpetas": arbol_carpetas.subcarpetas(mapa, carpeta),
        "migas_carpeta": arbol_carpetas.migas(carpeta),
        "carpeta_actual": carpeta,
        "carpeta_nombre": carpeta.rsplit("/", 1)[-1],
        "carpeta_total": mapa["total"].get(carpeta, 0),
        "biblioteca_total": mapa["total"].get("", 0),
    }


# --- Listado ------------------------------------------------------------------
PRESENTACIONES = ("lista", "rejilla")


def _presentacion(peticion):
    pedida = peticion.GET.get("modo") or peticion.COOKIES.get("modo")
    return pedida if pedida in PRESENTACIONES else "lista"


@acceso
def biblioteca(peticion):
    """La página entera o, con `parcial=filtrado`, solo la barra y la lista.

    Lo segundo es lo que pide el navegador al tocar un filtro, buscar o pasar de
    página: la ficha de la derecha no cambia, así que ni se calcula ni se manda.
    """
    inicio = time.perf_counter()
    qs, filtros = filtrar(peticion)
    navegacion = _navegacion(peticion)
    # Al buscar no se recorta a la carpeta: se busca en toda su rama, como en el
    # Finder. Recortar dejaría búsquedas vacías sin que se entienda por qué.
    if navegacion == "clasico" and not filtros["q"]:
        qs = solo_de_esta_carpeta(qs, filtros["carpeta"])
    pagina = Paginator(qs, settings.PAGINADO).get_page(peticion.GET.get("pagina"))
    pagina.object_list = list(pagina.object_list)  # que la consulta cuente en el tiempo
    duracion_ms = round((time.perf_counter() - inicio) * 1000)

    parcial = peticion.GET.get("parcial") == "filtrado"
    seleccion = peticion.GET.get("doc", "")
    actual = None
    if es_entero(seleccion):
        actual = next((d for d in pagina.object_list if d.pk == int(seleccion)), None)
        if actual is None:
            actual = Documento.objects.con_relaciones().filter(pk=int(seleccion)).first()
    if actual is None and pagina.object_list and not parcial:
        actual = pagina.object_list[0]

    contexto = {
        "pagina": pagina,
        "filtros": filtros,
        "ordenes": ORDENES,
        "actual": actual,
        "elegido": es_entero(seleccion) and actual is not None,
        "presentacion": _presentacion(peticion),
        "navegacion": navegacion,
        "duracion_ms": duracion_ms,
    }
    # Cada modo calcula solo lo que enseña: en el clásico no hay facetas.
    if navegacion == "clasico":
        contexto.update(contexto_carpetas(filtros["carpeta"], escaner.carpetas()))
    else:
        contexto.update(contexto_lateral(peticion))

    if parcial:
        respuesta = render(peticion, "biblioteca/partes/filtrado.html", contexto)
    else:
        contexto.update(_contexto_catalogo())
        if actual is not None:
            contexto.update(_contexto_documento(actual, contexto))
        respuesta = render(peticion, "biblioteca/biblioteca.html", contexto)
    respuesta["Cache-Control"] = "private, no-store"
    if peticion.GET.get("modo") in PRESENTACIONES:
        respuesta.set_cookie("modo", contexto["presentacion"], max_age=60 * 60 * 24 * 365, samesite="Lax")
    if peticion.GET.get("nav") in NAVEGACIONES:
        respuesta.set_cookie("nav", navegacion, max_age=60 * 60 * 24 * 365, samesite="Lax")
    return respuesta


def _contexto_catalogo():
    """Todo lo que se puede elegir: lo comparten la ficha y la barra de selección."""
    return {
        "carpetas": escaner.carpetas(),
        "etiquetas_todas": en_arbol(),
        "corresponsales_todos": list(Corresponsal.objects.all()),
        "tipos_todos": list(TipoDocumento.objects.all()),
    }


def _contexto_documento(doc, catalogo=None):
    """Solo se muestran los campos que este documento usa.

    Enseñar los quince campos de la biblioteca en cada ficha es ruido: la mayoría
    están vacíos. Los que no usa quedan detrás del botón de añadir.
    """
    usados = list(doc.valores.select_related("campo").order_by("campo__nombre"))
    ids_usados = {v.campo_id for v in usados}
    copias = []
    if doc.hash:
        copias = list(Documento.objects.visibles().filter(hash=doc.hash).exclude(pk=doc.pk)[:5])
    return {
        **(catalogo if catalogo and "tipos_todos" in catalogo else _contexto_catalogo()),
        "doc": doc,
        "existe": doc.existe,
        "copias": copias,
        # Un conjunto de claves: preguntar «e in doc.etiquetas.all» en la
        # plantilla lanzaba una consulta por cada etiqueta de la biblioteca.
        "etiquetas_doc": set(doc.etiquetas.values_list("pk", flat=True)),
        "campos_usados": usados,
        "campos_disponibles": [
            c for c in CampoPersonalizado.objects.all() if c.pk not in ids_usados
        ],
        "tipos_campo": CampoPersonalizado.TIPOS,
    }


@acceso
def panel(peticion, pk):
    doc = get_object_or_404(Documento.objects.con_relaciones(), pk=pk)
    Documento.objects.filter(pk=pk).update(abierto=timezone.now())
    return render(peticion, "biblioteca/partes/panel.html", _contexto_documento(doc))


@acceso
def afines(peticion, pk):
    """«Véase también» y las sugerencias para catalogar. Se pide aparte, cuando
    la ficha ya está pintada, para no hacerla esperar."""
    doc = get_object_or_404(Documento.objects.con_relaciones(), pk=pk)
    vecinos = busqueda.parecidos(doc)
    return render(peticion, "biblioteca/partes/afines.html", {
        "doc": doc, "parecidos": vecinos[:5], "sugerencias": busqueda.sugerencias(doc, vecinos),
    })


@acceso
def rapido(peticion):
    """Lo que alimenta la paleta (Ctrl+K): un poco de todo lo que casa."""
    texto = peticion.GET.get("q", "").strip()
    clave = normaliza(texto)
    base = reverse("biblioteca:biblioteca")
    grupos = []

    qs, consulta = busqueda.filtrar(Documento.objects.visibles(), texto)
    if consulta:
        docs = busqueda.por_relevancia(qs, consulta).select_related("corresponsal")[:7]
    else:
        docs = qs.filter(abierto__isnull=False).select_related("corresponsal").order_by("-abierto")[:7]
    grupos.append(("Documentos" if consulta else "Vistos hace poco", [
        {"id": d.pk, "texto": d.titulo, "familia": d.familia, "formato": d.formato_corto,
         "detalle": " · ".join(filter(None, [
             str(d.corresponsal or ""), d.fecha.strftime("%d/%m/%Y") if d.fecha else ""]))}
        for d in docs]))
    if clave:
        def casan(objetos, nombre, icono, enlace):
            return [
                {"texto": nombre(o), "icono": icono, "url": f"{base}?{enlace(o)}"}
                for o in objetos if clave in normaliza(nombre(o))
            ][:5]

        grupos += [
            ("Etiquetas", casan(en_arbol(), lambda e: e.ruta_nombre, "etiqueta",
                                lambda e: f"etiqueta={e.pk}")),
            ("Corresponsales", casan(Corresponsal.objects.all(), str, "corresponsal",
                                     lambda c: f"corresponsal={c.pk}")),
            ("Tipos", casan(TipoDocumento.objects.all(), str, "tipo",
                            lambda t: f"tipo={t.pk}")),
            ("Carpetas", casan(escaner.carpetas(), str, "carpeta",
                               lambda c: f"nav=clasico&carpeta={quote(c)}")),
            ("Búsquedas guardadas", casan(BusquedaGuardada.objects.all(), str, "guardada",
                                          lambda g: g.consulta)),
        ]
    return JsonResponse({"grupos": [
        {"nombre": nombre, "filas": filas} for nombre, filas in grupos if filas]})


@acceso
def documento(peticion, pk):
    doc = get_object_or_404(Documento, pk=pk)
    return redirect(f"{reverse('biblioteca:biblioteca')}?doc={doc.pk}")


def _volver(peticion, por_defecto, clave="volver"):
    """Redirige a donde diga el formulario, solo si es de esta misma web."""
    destino = peticion.POST.get(clave) or peticion.GET.get(clave) or ""
    if url_has_allowed_host_and_scheme(destino, {peticion.get_host()}, peticion.is_secure()):
        return redirect(destino)
    return redirect(por_defecto)


# --- Edición ------------------------------------------------------------------
@acceso
@require_POST
def guardar(peticion, pk):
    doc = get_object_or_404(Documento.objects.con_relaciones(), pk=pk)
    fecha = peticion.POST.get("fecha", "").strip()
    try:
        fecha = dt.date.fromisoformat(fecha) if fecha else None
    except ValueError:
        return HttpResponseBadRequest("La fecha no es válida")
    # Todo o nada, y el índice de búsqueda se reescribe una vez al final.
    with busqueda.aplazar(), transaction.atomic():
        _guardar(doc, fecha, peticion.POST)
    if not peticion.headers.get("X-Parcial"):
        return redirect(f"{reverse('biblioteca:biblioteca')}?doc={doc.pk}")
    doc = Documento.objects.con_relaciones().get(pk=pk)
    return render(peticion, "biblioteca/partes/panel.html", {
        **_contexto_documento(doc),
        # Su fila de la lista, ya puesta al día, para cambiarla en el sitio.
        "con_fila": True, "presentacion": _presentacion(peticion), "actual": doc,
    })


def _existente(Modelo, valor):
    """El identificador si es de verdad de alguien; si no, ninguno."""
    if es_entero(valor) and Modelo.objects.filter(pk=int(valor)).exists():
        return int(valor)
    return None


def _guardar(doc, fecha, datos):
    doc.titulo = datos.get("titulo", doc.titulo).strip()[:300] or doc.titulo
    doc.notas = datos.get("notas", doc.notas)
    doc.favorito = datos.get("favorito") in ("1", "on", "true")
    doc.fecha = fecha

    nombre_corresponsal = datos.get("corresponsal_nuevo", "").strip()
    if nombre_corresponsal:
        doc.corresponsal, _ = Corresponsal.objects.get_or_create(nombre=nombre_corresponsal[:190])
    else:
        doc.corresponsal_id = _existente(Corresponsal, datos.get("corresponsal", ""))

    nombre_tipo = datos.get("tipo_nuevo", "").strip()
    if nombre_tipo:
        doc.tipo, _ = TipoDocumento.objects.get_or_create(nombre=nombre_tipo[:190])
    else:
        doc.tipo_id = _existente(TipoDocumento, datos.get("tipo", ""))

    etiquetas = set(Etiqueta.objects.filter(
        pk__in=[int(v) for v in datos.getlist("etiquetas") if es_entero(v)]
    ).values_list("pk", flat=True))
    for nombre in datos.get("etiquetas_nuevas", "").split(","):
        nombre = nombre.strip()[:128]
        if nombre:
            etiquetas.add(_etiqueta_por_nombre(nombre).pk)
    doc.etiquetas.set(etiquetas)

    # Catalogar es lo que saca un documento de «Recién llegados»: en cuanto
    # tiene etiqueta, corresponsal o tipo deja de estar pendiente. El botón de
    # la ficha manda por encima de eso, en los dos sentidos.
    marca = datos.get("revisado", "")
    if marca == "0":
        doc.por_revisar = True
    elif marca in ("1", "on", "true"):
        doc.por_revisar = False
    elif doc.corresponsal_id or doc.tipo_id or etiquetas:
        doc.por_revisar = False
    doc.save()

    # Crear un campo que no existía en toda la biblioteca, desde la propia ficha.
    nombre_campo = datos.get("campo_nuevo_nombre", "").strip()
    if nombre_campo:
        tipo = datos.get("campo_nuevo_tipo", "")
        campo, _ = CampoPersonalizado.objects.get_or_create(
            nombre=nombre_campo[:190],
            defaults={"tipo": tipo if tipo in dict(CampoPersonalizado.TIPOS)
                      else CampoPersonalizado.TEXTO},
        )
        ValorCampo.objects.update_or_create(
            documento=doc, campo=campo,
            defaults={"valor": datos.get("campo_nuevo_valor", "").strip()},
        )

    # Los campos que no venían en el formulario (los que no usa) no se tocan.
    # `campo_mantener` lo mandan las filas que están puestas en la ficha: esas
    # se conservan aunque queden vacías, o añadir un campo hoy y rellenarlo
    # mañana sería imposible. La × de la fila quita esa marca, y eso es lo que
    # borra el campo de este documento.
    mantener = {int(v) for v in datos.getlist("campo_mantener") if es_entero(v)}
    puestos = {v.campo_id: v for v in doc.valores.all()}
    for campo in CampoPersonalizado.objects.all():
        clave = f"campo_{campo.pk}"
        if clave not in datos:
            continue
        valor, puesto = datos.get(clave, "").strip(), puestos.get(campo.pk)
        if not valor and campo.pk not in mantener:
            if puesto:
                puesto.delete()
        elif puesto is None:
            ValorCampo.objects.create(documento=doc, campo=campo, valor=valor)
        elif puesto.valor != valor:
            puesto.valor = valor
            puesto.save(update_fields=["valor"])


def _etiqueta_por_nombre(nombre):
    """La que ya se llame así (dé igual dónde cuelgue y con qué mayúsculas) o
    una nueva en la raíz. Escribir «iberdrola» no debe crear una segunda."""
    clave = normaliza(nombre)
    iguales = [e for e in Etiqueta.objects.all() if normaliza(e.nombre) == clave]
    return min(iguales, key=lambda e: e.padre_id or 0) if iguales else Etiqueta.objects.create(
        nombre=nombre)


@acceso
@require_POST
def mover(peticion, pk):
    """Cambia un documento de carpeta: la «carpeta contenedora» de paperless.

    Mueve el fichero de verdad dentro de la biblioteca. El hash no cambia, así
    que la ficha se conserva entera: etiquetas, campos, notas y fecha.
    """
    doc = get_object_or_404(Documento, pk=pk)
    destino = peticion.POST.get("carpeta", "")
    try:
        escaner.mover(doc, destino)
    except FileNotFoundError:
        return HttpResponseBadRequest("El fichero no está en la carpeta")
    except (ValueError, OSError) as e:
        return HttpResponseBadRequest(f"No se ha podido mover: {e}")
    if peticion.headers.get("X-Parcial"):
        return JsonResponse({"ok": True, "ruta": doc.ruta})
    return _volver(peticion, doc.get_absolute_url())


@acceso
@require_POST
def descargar_varios(peticion):
    """Un zip con los documentos seleccionados, nombrados por su título.

    Se arma en un fichero temporal, no en memoria: el NAS tiene 3,7 GB y aquí
    puede caer una selección de cientos de PDF. Compresión al mínimo, porque un
    PDF ya viene comprimido y lo único que se ganaría es calentar la CPU.
    """
    ids = [int(v) for v in peticion.POST.getlist("ids") if es_entero(v)]
    docs = [d for d in Documento.objects.filter(pk__in=ids) if d.existe]
    if not docs:
        return HttpResponseBadRequest("No hay documentos que descargar")

    temporal = tempfile.NamedTemporaryFile(suffix=".zip", delete=False)
    usados = set()
    try:
        with zipfile.ZipFile(temporal, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
            for doc in docs:
                ruta = doc.ruta_absoluta
                nombre = f"{escaner._limpio(doc.titulo)}{ruta.suffix}"
                raiz, extension = os.path.splitext(nombre)
                contador = 1
                while nombre.lower() in usados:
                    contador += 1
                    nombre = f"{raiz} ({contador}){extension}"
                usados.add(nombre.lower())
                z.write(ruta, arcname=nombre)
        temporal.close()
    except Exception:
        temporal.close()
        os.unlink(temporal.name)
        raise

    marca = timezone.localdate().isoformat()
    respuesta = FileResponse(
        _TemporalQueSeBorra(temporal.name),
        as_attachment=True,
        filename=f"alejandria-{marca}.zip",
        content_type="application/zip",
    )
    respuesta["Content-Length"] = os.path.getsize(temporal.name)
    return respuesta


class _TemporalQueSeBorra:
    """Fichero que se borra solo cuando la respuesta termina de enviarse."""

    def __init__(self, ruta):
        self.ruta = ruta
        self._f = open(ruta, "rb")

    def read(self, *a):
        return self._f.read(*a)

    def __iter__(self):
        return iter(lambda: self._f.read(65536), b"")

    def close(self):
        self._f.close()
        try:
            os.unlink(self.ruta)
        except OSError:
            pass


@acceso
@require_POST
def acciones(peticion):
    """Acciones sobre varios documentos a la vez (la selección de la lista)."""
    ids = [int(v) for v in peticion.POST.getlist("ids") if es_entero(v)]
    accion = peticion.POST.get("accion", "")
    qs = Documento.objects.filter(pk__in=ids)
    afectados = qs.count()

    def elegido(clave, Modelo):
        """(vale, objeto). «0» es quitarlo a propósito; vacío, no haber elegido:
        antes pulsar Asignar sin elegir nada borraba el corresponsal de todos."""
        valor = peticion.POST.get(clave, "")
        if valor == "0":
            return True, None
        objeto = Modelo.objects.filter(pk=int(valor)).first() if es_entero(valor) else None
        return objeto is not None, objeto

    if accion in ("etiquetar", "desetiquetar"):
        _, etiqueta = elegido("etiqueta", Etiqueta)
        if etiqueta is None:
            return HttpResponseBadRequest("Elige primero una etiqueta")
        if accion == "etiquetar":
            etiqueta.documentos.add(*qs)
        else:
            etiqueta.documentos.remove(*qs)
    elif accion in ("corresponsal", "tipo"):
        vale, objeto = elegido(accion, Corresponsal if accion == "corresponsal" else TipoDocumento)
        if not vale:
            return HttpResponseBadRequest(f"Elige primero un {accion}")
        qs.update(**{accion: objeto})
        busqueda.indexar_ids(ids)
    elif accion == "mover":
        destino = peticion.POST.get("carpeta", "")
        afectados = 0
        for doc in qs:
            try:
                escaner.mover(doc, destino)
                afectados += 1
            except (ValueError, OSError) as e:
                log.warning("No se pudo mover %s: %s", doc.pk, e)
    elif accion == "papelera":
        qs.update(papelera=True)
    elif accion == "restaurar":
        qs.update(papelera=False)
    elif accion in ("favorito", "no_favorito"):
        qs.update(favorito=accion == "favorito")
    elif accion == "revisado":
        qs.update(por_revisar=False)
    elif accion == "borrar_definitivo":
        # Borra la ficha, NUNCA el fichero del disco. Y solo si ya estaba en la
        # papelera. Las señales limpian el índice y la miniatura.
        qs = qs.filter(papelera=True)
        afectados = qs.count()
        qs.delete()
    else:
        return HttpResponseBadRequest("Acción desconocida")

    # Catalogar en bloque también cuenta como catalogar.
    if accion in ("etiquetar", "corresponsal", "tipo") and peticion.POST.get(
            "etiqueta" if accion == "etiquetar" else accion) != "0":
        qs.filter(por_revisar=True).update(por_revisar=False)

    if peticion.headers.get("X-Parcial"):
        return JsonResponse({"ok": True, "afectados": afectados, "pedidos": len(ids)})
    return _volver(peticion, reverse("biblioteca:biblioteca"))


# --- Ficheros -----------------------------------------------------------------
@acceso
def fichero(peticion, pk, adjunto=False):
    doc = get_object_or_404(Documento, pk=pk)
    ruta = doc.ruta_absoluta
    if not ruta.is_file():
        Documento.objects.filter(pk=pk).update(estado=Documento.AUSENTE)
        raise Http404("El fichero ya no está en la carpeta.")
    tipo = doc.mime or mimetypes.guess_type(ruta.name)[0] or "application/octet-stream"
    disposicion = "attachment" if adjunto else "inline"
    cabecera = f"{disposicion}; filename*=UTF-8''{quote(doc.nombre_fichero)}"

    if settings.ACCEL_PREFIJO:
        # nginx sirve el fichero; Django ni lo abre. Memoria constante aunque
        # el PDF pese 300 MB.
        respuesta = HttpResponse(content_type=tipo)
        respuesta["X-Accel-Redirect"] = settings.ACCEL_PREFIJO + quote(doc.ruta)
    else:
        respuesta = _entregar(peticion, ruta, tipo)
    respuesta["Content-Disposition"] = cabecera
    if tipo in TIPOS_CON_SCRIPTS:
        # Un HTML o un SVG abiertos tal cual correrían como parte de la aplicación.
        respuesta["Content-Security-Policy"] = "sandbox"
    return respuesta


TIPOS_CON_SCRIPTS = {
    "text/html", "application/xhtml+xml", "image/svg+xml", "text/xml", "application/xml",
}
_RANGO = re.compile(r"^bytes=(\d*)-(\d*)$")


class _Tramo:
    """Un trozo de un fichero, con cara de fichero."""

    def __init__(self, fichero, desde, cuantos):
        self._f, self._quedan = fichero, cuantos
        fichero.seek(desde)

    def read(self, n=-1):
        n = self._quedan if n < 0 else min(n, self._quedan)
        datos = self._f.read(n) if n else b""
        self._quedan -= len(datos)
        return datos

    def close(self):
        self._f.close()


def _entregar(peticion, ruta, tipo):
    """El fichero, entero o a tramos, y un 304 si el navegador ya lo tiene.

    Los tramos (`Range`) son lo que deja a PDF.js enseñar la primera página de
    un escaneo de 200 MB sin bajárselo entero, y a Safari reproducir y saltar.
    """
    st = ruta.stat()
    etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
    respuesta = get_conditional_response(peticion, etag=etag, last_modified=int(st.st_mtime))
    if respuesta is None:
        desde, hasta, estado = 0, st.st_size - 1, 200
        rango = _RANGO.match(peticion.headers.get("Range", ""))
        # If-Range: «dame el tramo solo si sigue siendo el mismo fichero».
        if rango and any(rango.groups()) and peticion.headers.get("If-Range", etag) == etag:
            a, b = rango.groups()
            if a:
                desde, hasta = int(a), min(int(b), hasta) if b else hasta
            else:  # bytes=-500: los últimos 500
                desde = max(0, st.st_size - int(b))
            if desde > hasta or desde >= st.st_size:
                respuesta = HttpResponse(status=416)
                respuesta["Content-Range"] = f"bytes */{st.st_size}"
                return respuesta
            estado = 206
        fichero = open(ruta, "rb")
        respuesta = FileResponse(
            fichero if estado == 200 else _Tramo(fichero, desde, hasta - desde + 1),
            content_type=tipo, status=estado,
        )
        respuesta.block_size = 64 * 1024
        respuesta["Content-Length"] = hasta - desde + 1
        if estado == 206:
            respuesta["Content-Range"] = f"bytes {desde}-{hasta}/{st.st_size}"
    respuesta["Accept-Ranges"] = "bytes"
    respuesta["ETag"] = etag
    respuesta["Last-Modified"] = http_date(st.st_mtime)
    respuesta["Cache-Control"] = "private, no-cache"  # guárdalo, pero pregunta
    return respuesta


@acceso
def ver(peticion, pk):
    """El documento a pantalla completa, con un botón para volver.

    «Abrir» antes llevaba al fichero tal cual, y en la aplicación instalada
    (Chrome, la pantalla de inicio del iPhone) no hay botón de atrás: había que
    cerrarla entera. Esta página sí lo tiene.
    """
    doc = get_object_or_404(Documento, pk=pk)
    Documento.objects.filter(pk=pk).update(abierto=timezone.now())
    return render(peticion, "biblioteca/ver.html", {
        "doc": doc, "existe": doc.existe, "grande": True})


VERSION_VISTA = 3  # subirlo al cambiar vista_previa.py o vista_documento.html


@acceso
def vista(peticion, pk):
    """Word, Markdown y texto traducidos a HTML para la vista previa.

    Se sirve como página aparte, dentro de un iframe con sandbox y una CSP que
    no deja ejecutar nada: el contenido ya va escapado, pero así un documento
    raro tampoco puede tocar la aplicación.
    """
    doc = get_object_or_404(Documento, pk=pk)
    ruta = doc.ruta_absoluta
    if not ruta.is_file():
        raise Http404("El fichero ya no está en la carpeta.")
    if not vista_previa.soportado(doc.extension):
        raise Http404("Sin vista previa para este formato.")
    # Traducir un Word largo cuesta; si no ha cambiado (ni él ni el tema), 304.
    st = ruta.stat()
    tema = peticion.COOKIES.get("tema", "auto")
    marca = f"{VERSION_VISTA}-{st.st_mtime_ns}-{st.st_size}-{tema}-{doc.fecha}-{doc.titulo}"
    etag = f'"{hashlib.md5(marca.encode()).hexdigest()}"'
    sin_cambios = get_conditional_response(peticion, etag=etag)
    if sin_cambios is not None:
        return sin_cambios
    try:
        contenido, error = vista_previa.generar(ruta, doc.extension), ""
    except vista_previa.SinVista as e:
        contenido, error = "", str(e)
    except Exception:  # un fichero corrupto no debe dar un 500 en el panel
        log.exception("Vista previa fallida: %s", doc.ruta)
        contenido, error = "", "No se pudo preparar la vista previa de este fichero."
    respuesta = render(peticion, "biblioteca/vista_documento.html", {
        "doc": doc, "contenido": contenido, "error": error,
        "tema": tema,
    })
    respuesta["Content-Security-Policy"] = (
        "default-src 'none'; img-src data: https: http:; style-src 'unsafe-inline'; "
        "base-uri 'none'; form-action 'none'"
    )
    respuesta["ETag"] = etag
    respuesta["Cache-Control"] = "private, no-cache"  # el tema puede cambiar
    return respuesta


@acceso
def miniatura(peticion, pk):
    doc = get_object_or_404(Documento, pk=pk)
    try:
        ruta = miniaturas.obtener(doc, grande=peticion.GET.get("grande") == "1")
    except miniaturas.Ocupado:
        # Hay cola: se contesta ya, sin retener el hilo, y app.js la vuelve a pedir.
        respuesta = HttpResponse(status=503)
        respuesta["Retry-After"] = "1"
        respuesta["Cache-Control"] = "no-store"
        return respuesta
    if ruta is None:
        return redirect(static("biblioteca/sin-miniatura.svg"))
    respuesta = FileResponse(open(ruta, "rb"), content_type="image/jpeg")
    # La dirección lleva la huella del fichero (?v=…): si cambia, cambia ella.
    respuesta["Cache-Control"] = "private, max-age=31536000, immutable"
    return respuesta


@acceso
@require_POST
def subir(peticion):
    """Sube ficheros al buzón y los archiva en el momento."""
    creados, fallidos, repetidos = [], [], []
    entrada = Path(settings.ENTRADA_DIR)
    for subido in peticion.FILES.getlist("ficheros"):
        if not subido.name.lower().endswith(settings.EXTENSIONES):
            fallidos.append(f"{subido.name}: ese formato no se indexa")
            continue
        try:
            destino = escaner.sin_pisar(entrada / escaner.nombre_limpio(subido.name))
            with open(destino, "wb") as salida:
                for trozo in subido.chunks():  # a disco a trozos, sin cargarlo entero
                    salida.write(trozo)
            doc = escaner.archivar(destino)
            creados.append(doc.pk)
            if Documento.objects.visibles().filter(hash=doc.hash).exclude(pk=doc.pk).exists():
                repetidos.append(doc.titulo)
        except Exception as e:
            fallidos.append(f"{subido.name}: no se pudo archivar")
            log.exception("No se pudo archivar %s", subido.name)
            Registro.anota(f"Error al subir {subido.name}: {e}", nivel="error")
    if peticion.headers.get("X-Parcial"):
        return JsonResponse({
            "ok": True, "creados": creados, "fallidos": fallidos, "repetidos": repetidos,
        })
    return redirect(reverse("biblioteca:biblioteca"))


# --- Organizar ----------------------------------------------------------------
@acceso
def organizar(peticion):
    arbol = _arbol_completo()
    return render(
        peticion,
        "biblioteca/organizar.html",
        {
            "arbol": arbol,
            # Sin usar de verdad: ni en documentos propios ni en los de sus hijas.
            # Una que solo agrupa no cuenta aquí; borrarla dejaría sueltas a las hijas.
            "etiquetas_sin_usar": sum(1 for e in arbol if not e.alcance),
            "catalogos": [
                ("corresponsal", "Corresponsales",
                 Corresponsal.objects.annotate(n=Count("documentos")), "Corresponsal nuevo"),
                ("tipo", "Tipos de documento",
                 TipoDocumento.objects.annotate(n=Count("documentos")), "Tipo nuevo"),
            ],
            "campos": CampoPersonalizado.objects.all(),
            "guardadas": BusquedaGuardada.objects.all(),
            "tipos_campo": CampoPersonalizado.TIPOS,
        },
    )


@acceso
@require_POST
def organizar_guardar(peticion):
    datos = peticion.POST
    que, accion = datos.get("que"), datos.get("accion", "crear")
    pk = datos.get("id", "")

    modelos = {
        "etiqueta": Etiqueta,
        "corresponsal": Corresponsal,
        "tipo": TipoDocumento,
        "campo": CampoPersonalizado,
        "guardada": BusquedaGuardada,
    }
    Modelo = modelos.get(que)
    if Modelo is None:
        return HttpResponseBadRequest("Elemento desconocido")

    vuelta = f"{reverse('biblioteca:organizar')}#{que}"
    if pk and not es_entero(pk):
        return HttpResponseBadRequest("Identificador no válido")
    objeto = get_object_or_404(Modelo, pk=int(pk)) if pk else Modelo()
    if accion == "borrar":
        if objeto.pk:
            with busqueda.aplazar(), transaction.atomic():
                objeto.delete()
        return redirect(vuelta)

    nombre = datos.get("nombre", "").strip()[:120]
    if not nombre:
        return HttpResponseBadRequest("Hace falta un nombre")
    objeto.nombre = nombre
    iguales = Modelo.objects.filter(nombre=nombre)
    if que == "etiqueta":
        objeto.padre_id = _existente(Etiqueta, datos.get("padre", ""))
        # Colgar una etiqueta de sí misma o de una hija suya cerraría un círculo
        # y las dos desaparecerían del árbol.
        nodo = Etiqueta.objects.filter(pk=objeto.padre_id).first()
        while nodo is not None:
            if nodo.pk == objeto.pk:
                return HttpResponseBadRequest("Una etiqueta no puede colgar de sí misma")
            nodo = nodo.padre
        color = datos.get("color", "")
        objeto.color = color if re.match(r"^#[0-9a-fA-F]{6}$", color) else "#8a8f98"
        objeto.inbox = datos.get("inbox") in ("1", "on")
        iguales = iguales.filter(padre_id=objeto.padre_id)
    elif que == "campo":
        tipo = datos.get("tipo", "")
        objeto.tipo = tipo if tipo in dict(CampoPersonalizado.TIPOS) else CampoPersonalizado.TEXTO
        objeto.opciones = [o.strip() for o in datos.get("opciones", "").split(",") if o.strip()]
    elif que == "guardada":
        objeto.consulta = datos.get("consulta", "").strip().lstrip("?")[:500]
        objeto.icono = datos.get("icono", "").strip()[:8] or "🔎"

    if iguales.exclude(pk=objeto.pk).exists():
        return HttpResponseBadRequest(f"Ya hay otro elemento llamado «{nombre}»")
    with busqueda.aplazar(), transaction.atomic():
        objeto.save()
    if peticion.headers.get("X-Parcial"):
        return JsonResponse({"ok": True, "id": objeto.pk})
    return redirect(vuelta)


# --- Estado -------------------------------------------------------------------
_escaneo = {"corriendo": False, "resumen": None}
_cerrojo_escaneo = threading.Lock()


def salud(peticion):
    """Para la comprobación de salud de Docker, que llama cada minuto: solo
    mira que la base conteste. La página de estado entera sobra para eso."""
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SELECT 1")
    return HttpResponse("ok", content_type="text/plain")


@acceso
def estado(peticion):
    import shutil

    suma = Documento.objects.visibles().aggregate(n=Count("id"), b=Sum("bytes"))
    total, bytes_totales = suma["n"], suma["b"] or 0
    uso = shutil.disk_usage(settings.BIBLIOTECA_DIR)
    return render(
        peticion,
        "biblioteca/estado.html",
        {
            "total": total,
            "bytes_totales": bytes_totales,
            "por_extension": _por_extension(),
            "registro": Registro.objects.all()[:40],
            "escaneo": _escaneo,
            "rutas": {
                "biblioteca": settings.BIBLIOTECA_DIR,
                "entrada": settings.ENTRADA_DIR,
                "datos": settings.DATOS_DIR,
            },
            "disco": {
                "total": uso.total,
                "libre": uso.free,
                "usado_pct": round((uso.total - uso.free) / uso.total * 100),
            },
            "problemas": Documento.objects.visibles().exclude(estado=Documento.OK).count(),
            "memoria": _memoria(),
        },
    )


def _por_extension():
    cuenta = {}
    for ruta in Documento.objects.filter(papelera=False).values_list("ruta", flat=True):
        ext = Path(ruta).suffix.lower().lstrip(".") or "sin extensión"
        cuenta[ext] = cuenta.get(ext, 0) + 1
    return sorted(cuenta.items(), key=lambda x: -x[1])[:12]


def _memoria():
    """Memoria del propio proceso, para vigilar el presupuesto del NAS."""
    try:
        with open("/proc/self/status") as f:
            for linea in f:
                if linea.startswith("VmRSS:"):
                    return f"{int(linea.split()[1]) / 1024:.0f} MB"
    except OSError:
        pass
    return "n/d"


@acceso
@require_POST
def escanear_ahora(peticion):
    # Se marca aquí y no dentro del hilo: la página de vuelta tiene que decir ya
    # «Escaneando…», y dos pulsaciones seguidas no pueden lanzar dos escaneos.
    with _cerrojo_escaneo:
        if _escaneo["corriendo"]:
            return redirect(reverse("biblioteca:estado"))
        _escaneo["corriendo"] = True

    rehashear = peticion.POST.get("rehashear") == "1"

    def tarea():
        from django.db import close_old_connections, connection

        try:
            close_old_connections()
            resumen = escaner.escanear(rehashear=rehashear)
            _escaneo["resumen"] = resumen
            Registro.anota(
                "Escaneo: {nuevos} nuevos, {movidos} movidos, {actualizados} actualizados, "
                "{ausentes} ausentes, {vistos} ficheros".format(**resumen)
            )
        except Exception as e:
            log.exception("Escaneo fallido")
            Registro.anota(f"Escaneo fallido: {e}", nivel="error")
        finally:
            _escaneo["corriendo"] = False
            connection.close()

    threading.Thread(target=tarea, name="alejandria-escaneo", daemon=True).start()
    return redirect(reverse("biblioteca:estado"))


# --- Acceso -------------------------------------------------------------------
def acceder(peticion):
    error = ""
    if peticion.method == "POST":
        usuario = authenticate(
            peticion,
            username=peticion.POST.get("usuario"),
            password=peticion.POST.get("clave"),
        )
        if usuario is not None:
            login(peticion, usuario)
            return _volver(peticion, reverse("biblioteca:biblioteca"), "next")
        error = "Usuario o contraseña incorrectos."
    return render(peticion, "biblioteca/acceder.html", {"error": error})


@require_POST
def salir(peticion):
    logout(peticion)
    return redirect(reverse("biblioteca:acceder"))
