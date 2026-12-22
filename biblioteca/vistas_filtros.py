"""Filtrado por facetas.

La idea, que es la de cualquier buscador con filtros que funcione bien: los
filtros se combinan entre sí (Y), pero varios valores del MISMO filtro suman (O).
Y lo importante — los recuentos de la barra lateral se calculan sobre el conjunto
ya filtrado por todo lo demás, no sobre la biblioteca entera. Por eso existe el
parámetro `excepto`: para contar cuántos documentos tendría cada corresponsal hay
que aplicar todos los filtros menos el de corresponsales, o el propio filtro
escondería las demás opciones.
"""
import datetime as dt

from django.db.models import Count, Exists, F, OuterRef, Q, Value
from django.db.models.functions import Collate, StrIndex, Substr

from . import busqueda
from .models import Documento, Etiqueta

ORDENES = {
    "recientes": ("-anadido", "Añadidos primero"),
    "antiguos": ("anadido", "Más antiguos primero"),
    "fecha": ("-fecha", "Fecha del documento ↓"),
    "fecha_asc": (F("fecha").asc(nulls_last=True), "Fecha del documento ↑"),
    "titulo": (Collate("titulo", "NOCASE"), "Título A→Z"),
    "tamano": ("-bytes", "Más pesados"),
    "abierto": ("-abierto", "Vistos hace poco"),
}

FACETAS = ("etiqueta", "corresponsal", "tipo", "anio")


def modo_etiquetas(peticion):
    """Cómo se combinan varias etiquetas elegidas.

    «o» (por defecto) = suman: valen los documentos que tengan cualquiera de
    ellas. Es lo único que funciona con etiquetas que salen de carpetas, que se
    excluyen entre sí: exigirlas todas daría siempre cero y elegir la segunda no
    serviría para nada.
    «y» = filtro doble: se exigen todas. Tiene sentido con etiquetas
    transversales (Urgente + Fiscal), donde cada clic estrecha de verdad.
    """
    return "y" if peticion.GET.get("modo_etiquetas") == "y" else "o"


def enteros(peticion, clave):
    valores = []
    for bruto in peticion.GET.getlist(clave):
        for trozo in str(bruto).split(","):
            if es_entero(trozo.strip()):
                valores.append(int(trozo))
    return valores


def es_entero(texto):
    """isdigit() da por buenos «²» o «①», y luego int() revienta."""
    return texto.isascii() and texto.isdigit() and len(texto) < 16


def _fecha(texto):
    try:
        return dt.date.fromisoformat(texto)
    except ValueError:
        return None


def seleccion(peticion):
    return {clave: enteros(peticion, clave) for clave in FACETAS}


def en_arbol():
    """Todas las etiquetas en orden de árbol, con una sola consulta.

    Cada una sale con `nivel`, `hijas` y el padre ya puesto, de modo que
    `ruta_nombre` no vuelve a la base (antes, una consulta por etiqueta y nivel
    en cada desplegable).
    """
    todas = list(Etiqueta.objects.all())
    por_id = {e.pk: e for e in todas}
    hijas = {}
    for e in todas:
        e.padre = por_id.get(e.padre_id)
        hijas.setdefault(e.padre_id, []).append(e)
    salida = []

    def rama(padre_id, nivel):
        for e in sorted(hijas.get(padre_id, ()), key=lambda x: x.nombre.lower()):
            e.nivel, e.hijas_arbol = nivel, hijas.get(e.pk, [])
            salida.append(e)
            rama(e.pk, nivel + 1)

    rama(None, 0)
    return salida


def _etiquetas(peticion):
    """El árbol, una vez por petición."""
    if not hasattr(peticion, "_arbol_etiquetas"):
        peticion._arbol_etiquetas = en_arbol()
    return peticion._arbol_etiquetas


def rama_de(ids_etiquetas, arbol):
    """Amplía una lista de etiquetas con todas sus hijas."""
    ampliadas, elegidas = set(), set(ids_etiquetas)
    for e in arbol:  # viene en orden: los padres siempre antes que sus hijas
        if e.pk in elegidas or e.padre_id in ampliadas:
            ampliadas.add(e.pk)
    return ampliadas


# --- Construcción del conjunto ------------------------------------------------
def sin_clasificar(qs):
    puestas = Documento.etiquetas.through.objects.filter(documento_id=OuterRef("pk"))
    return qs.filter(~Exists(puestas), corresponsal__isnull=True, tipo__isnull=True)


def _ambito(qs, peticion):
    """Colección elegida: todos, recién llegados, favoritos, sin clasificar, papelera…"""
    vista = peticion.GET.get("vista", "")
    qs = qs.filter(papelera=(vista == "papelera"))
    if vista == "favoritos":
        qs = qs.filter(favorito=True)
    elif vista == "por_revisar":
        # Lo que acaba de entrar y todavía no ha pasado por la ficha.
        qs = qs.filter(por_revisar=True)
    elif vista == "sin_clasificar":
        qs = sin_clasificar(qs)
    elif vista == "duplicados":
        qs = qs.duplicados()
    elif vista == "problemas":
        qs = qs.exclude(estado=Documento.OK)
    return qs


def dentro_de(qs, carpeta):
    """Lo que cuelga de una carpeta, a cualquier profundidad.

    Como rango y no como LIKE: «/» va justo antes de «0», así que todo lo que
    empieza por «Casa/» cae entre «Casa/» y «Casa0». Va por el índice de `ruta`
    y distingue «Casa» de «casa», que en el disco son dos carpetas.
    """
    return qs.filter(ruta__gt=f"{carpeta}/", ruta__lt=f"{carpeta}0")


def solo_de_esta_carpeta(qs, carpeta):
    """Deja fuera lo que está en las subcarpetas: un navegador de archivos.

    El filtro normal de carpeta incluye toda la rama (que es lo que se quiere al
    filtrar), pero al navegar por carpetas se espera lo contrario: al entrar en
    `Finanzas` salen sus papeles, no los de `Finanzas/Nominas`. Esos están un
    clic más adentro.
    """
    resto = Substr("ruta", len(carpeta) + 2) if carpeta else F("ruta")
    return qs.alias(_barra=StrIndex(resto, Value("/"))).filter(_barra=0)


def _otros(qs, peticion):
    """Filtros que no son facetas de la barra lateral."""
    get = peticion.GET

    extension = get.get("ext", "").strip().lower().lstrip(".")
    if extension:
        qs = qs.filter(ruta__iendswith=f".{extension}")

    carpeta = get.get("carpeta", "").strip("/")
    if carpeta:
        qs = dentro_de(qs, carpeta)

    # Una fecha mal escrita en la dirección no filtra; antes daba un error 500.
    desde, hasta = _fecha(get.get("desde", "")), _fecha(get.get("hasta", ""))
    if desde:
        qs = qs.filter(fecha__gte=desde)
    if hasta:
        qs = qs.filter(fecha__lte=hasta)

    campo, valor = get.get("campo", ""), get.get("valor", "").strip()
    if es_entero(campo) and valor:
        qs = qs.filter(valores__campo_id=int(campo), valores__valor__icontains=valor)
    return qs


def _faceta(qs, clave, valores, peticion):
    if not valores:
        return qs
    if clave == "etiqueta":
        # Con «todas» se exige cada una (con su rama); si no, suman, que es lo
        # que hace falta cuando las etiquetas vienen de carpetas y se excluyen
        # entre sí. Va por subconsulta: así no salen repetidos y sobra el
        # DISTINCT, que obligaba a comparar hasta las notas de cada ficha.
        arbol = _etiquetas(peticion)
        grupos = [[v] for v in valores] if modo_etiquetas(peticion) == "y" else [valores]
        for grupo in grupos:
            qs = qs.filter(pk__in=Documento.etiquetas.through.objects.filter(
                etiqueta_id__in=rama_de(grupo, arbol)).values("documento_id"))
        return qs
    if clave == "corresponsal":
        return qs.filter(corresponsal_id__in=valores)
    if clave == "tipo":
        return qs.filter(tipo_id__in=valores)
    if clave == "anio":
        # Un rango por año, que tira del índice: `fecha__year` llama a una
        # función de Python por cada fila de la tabla.
        rangos = Q(pk__in=[])
        for anio in valores:
            if 1 <= anio <= 9999:
                rangos |= Q(fecha__range=(dt.date(anio, 1, 1), dt.date(anio, 12, 31)))
        return qs.filter(rangos)
    return qs


def conjunto(peticion, excepto=()):
    """Documentos que cumplen los filtros, saltándose las facetas de `excepto`."""
    qs = Documento.objects.all()
    if "vista" in excepto:
        qs = qs.filter(papelera=False)
    else:
        qs = _ambito(qs, peticion)
    qs, _ = busqueda.filtrar(qs, peticion.GET.get("q", ""))
    qs = _otros(qs, peticion)
    elegido = seleccion(peticion)
    for clave in FACETAS:
        if clave in excepto:
            continue
        qs = _faceta(qs, clave, elegido[clave], peticion)
    return qs


def filtrar(peticion):
    """Conjunto final ya ordenado, más el resumen de filtros aplicados."""
    get = peticion.GET
    qs = conjunto(peticion).con_relaciones()

    texto = get.get("q", "").strip()
    consulta = busqueda._consulta_fts(texto)

    # Con una búsqueda escrita manda el parecido, salvo que se pida otro orden.
    orden = get.get("orden", "")
    if consulta and orden not in ORDENES:
        orden = "relevancia"
        qs = busqueda.por_relevancia(qs, consulta)
    else:
        orden = orden if orden in ORDENES else "recientes"
        qs = qs.order_by(ORDENES[orden][0], "-id")

    elegido = seleccion(peticion)
    return qs, {
        "q": texto,
        "vista": get.get("vista", ""),
        "orden": orden,
        "etiquetas_sel": elegido["etiqueta"],
        "corresponsales_sel": elegido["corresponsal"],
        "tipos_sel": elegido["tipo"],
        "anios_sel": elegido["anio"],
        "ext": get.get("ext", ""),
        "carpeta": get.get("carpeta", "").strip("/"),
        "desde": get.get("desde", ""),
        "hasta": get.get("hasta", ""),
        "campo": get.get("campo", ""),
        "valor": get.get("valor", ""),
        "modo_etiquetas": modo_etiquetas(peticion),
        "hay_filtros": bool(
            texto or get.get("vista") or get.get("ext") or get.get("carpeta")
            or get.get("desde") or get.get("hasta") or any(elegido.values())
        ),
    }


# --- Recuentos de la barra lateral --------------------------------------------
def cuenta_por_rama(base, arbol):
    """Documentos de `base` bajo cada etiqueta, contando toda su rama.

    De las que no tienen hijas cuenta la base de datos. Solo para las que sí se
    traen los pares (documento, etiqueta): un documento etiquetado a la vez con
    «Vehiculos» y «Vehiculos/Volvo» tiene que contar una sola vez en la rama.
    """
    pares = Documento.etiquetas.through.objects.filter(documento_id__in=base.order_by().values("pk"))
    propios = dict(pares.values_list("etiqueta_id").annotate(n=Count("documento_id")))

    en_ramas = set()
    for e in arbol:
        if e.hijas_arbol:
            en_ramas.add(e.pk)
            en_ramas.update(h.pk for h in e.hijas_arbol)
    documentos = {}
    if en_ramas:
        for etiqueta_id, documento_id in pares.filter(
                etiqueta_id__in=en_ramas).values_list("etiqueta_id", "documento_id"):
            documentos.setdefault(etiqueta_id, set()).add(documento_id)

    totales = {}
    for e in reversed(arbol):  # de las hojas hacia arriba
        if e.hijas_arbol:
            acumulado = documentos.setdefault(e.pk, set())
            for h in e.hijas_arbol:
                acumulado |= documentos.get(h.pk, set())
            totales[e.pk] = len(acumulado)
        else:
            totales[e.pk] = propios.get(e.pk, 0)
    return totales, propios


def recuento_etiquetas(peticion):
    """Dos recuentos por etiqueta: el que se enseña y el que decide si se enseña.

    `resultado` = documentos que quedarían al pulsar esa etiqueta, con el modo
    actual. Es el número que se pinta.

    `alcance` = documentos que tienen esa etiqueta aplicando todos los demás
    filtros pero NO el de etiquetas. Es lo que decide la visibilidad, y es la
    razón de que existan los dos: contando solo el resultado, al elegir una
    etiqueta todas las que no conviven con ella caían a cero, desaparecían de la
    barra lateral y ya no se podía añadir una segunda. Con el alcance aparte, la
    lista de etiquetas se mantiene estable y siempre se pueden cruzar varias.
    """
    alcance, propios = cuenta_por_rama(
        conjunto(peticion, excepto={"etiqueta"}), _etiquetas(peticion))
    if modo_etiquetas(peticion) == "o" or not enteros(peticion, "etiqueta"):
        # Sumando, o sin ninguna elegida todavía, ambos números coinciden.
        return alcance, alcance, propios
    resultado, _ = cuenta_por_rama(conjunto(peticion), _etiquetas(peticion))
    return resultado, alcance, propios


def recuento_simple(peticion, faceta, campo):
    # .order_by() sin argumentos es imprescindible: el orden por defecto del
    # modelo se colaría en el GROUP BY y partiría cada recuento en varias filas.
    base = conjunto(peticion, excepto={faceta}).order_by()
    if faceta == "anio":  # «2024-03-01» → «2024», sin pasar por Python
        base, campo = base.annotate(_anio=Substr("fecha", 1, 4)), "_anio"
    filas = base.values(campo).annotate(n=Count("id"))
    if faceta == "anio":
        return {int(f[campo]): f["n"] for f in filas if f[campo]}
    return {fila[campo]: fila["n"] for fila in filas if fila[campo] is not None}


# --- Enlaces ------------------------------------------------------------------
def consulta_actual(peticion, **cambios):
    datos = peticion.GET.copy()
    datos.pop("doc", None)
    datos.pop("pagina", None)
    datos.pop("parcial", None)
    for clave, valor in cambios.items():
        datos.pop(clave, None)
        if valor is None:
            continue
        if isinstance(valor, (list, tuple, set)):
            for v in valor:
                datos.appendlist(clave, str(v))
        else:
            datos[clave] = str(valor)
    # El urlencode() del QueryDict y no el de urllib: el de urllib recorre
    # .items(), que de un diccionario de varios valores solo devuelve el último.
    # Por eso los enlaces de la barra lateral sustituían la etiqueta anterior en
    # vez de añadirla, y nunca se podía filtrar por dos a la vez.
    return datos.urlencode()


def alternar(lista, valor):
    lista = list(lista)
    if valor in lista:
        lista.remove(valor)
    else:
        lista.append(valor)
    return lista
