import json

from django import template
from django.utils.html import format_html, format_html_join
from django.utils.safestring import mark_safe

from ..vistas_filtros import alternar, consulta_actual, enteros

registrar = template.Library()
register = registrar  # Django busca este nombre


@registrar.simple_tag(takes_context=True)
def consulta(context, **cambios):
    """Query string actual con los cambios indicados (None borra el parámetro)."""
    return mark_safe(consulta_actual(context["request"], **cambios))


@registrar.simple_tag(takes_context=True)
def alterna_consulta(context, clave, valor):
    """Añade o quita un valor de un filtro múltiple (etiquetas, años…)."""
    peticion = context["request"]
    actuales = enteros(peticion, clave)
    valor = int(valor)
    return mark_safe(consulta_actual(peticion, **{clave: alternar(actuales, valor) or None}))


@registrar.simple_tag(takes_context=True)
def quitar_filtro(context, clave, valor=None):
    """Enlace que quita un filtro concreto (o todos los de esa clave)."""
    peticion = context["request"]
    if valor in (None, ""):
        return mark_safe(consulta_actual(peticion, **{clave: None}))
    restantes = [v for v in enteros(peticion, clave) if v != int(valor)]
    return mark_safe(consulta_actual(peticion, **{clave: restantes or None}))


@registrar.filter
def como_json(valor):
    """JSON para meterlo en un atributo data-. Sin mark_safe: lo escapa Django."""
    return json.dumps(valor, ensure_ascii=False)


@registrar.filter
def resumen_nombres(nombres, vacio=""):
    """«Olivia», «Olivia +2» o el texto por defecto si no hay ninguno."""
    if not nombres:
        return vacio
    return nombres[0] if len(nombres) == 1 else f"{nombres[0]} +{len(nombres) - 1}"


@registrar.filter
def sangria(nivel):
    return 10 + int(nivel) * 15


@registrar.filter
def megas(valor):
    try:
        n = float(valor)
    except (TypeError, ValueError):
        return "0"
    for unidad in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unidad == "TB":
            return f"{n:.0f} {unidad}" if unidad == "B" else f"{n:.1f} {unidad}"
        n /= 1024


@registrar.filter
def porcentaje(parte, total):
    try:
        return round(float(parte) / float(total) * 100)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0


@registrar.simple_tag
def icono(nombre, tamano=16):
    """Un icono del juego propio (partes/iconos.html). Toma el color del texto."""
    return format_html(
        '<svg class="ico" width="{0}" height="{0}" aria-hidden="true"><use href="#i-{1}"/></svg>',
        tamano, nombre)


@registrar.simple_tag(takes_context=True)
def campos_ocultos(context, *quitar):
    """Los filtros de ahora, como campos ocultos: buscar no los suelta."""
    fuera = {"doc", "pagina", "parcial", *quitar}
    pares = [(k, v) for k, valores in context["request"].GET.lists() if k not in fuera for v in valores]
    return format_html_join("", '<input type="hidden" name="{}" value="{}">', pares)


@registrar.filter
def miles(n):
    """12000 → 12.000"""
    try:
        return f"{int(n):,}".replace(",", ".")
    except (TypeError, ValueError):
        return n
