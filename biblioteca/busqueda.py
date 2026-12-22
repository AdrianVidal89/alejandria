"""Búsqueda por texto con FTS5 de SQLite.

Se indexan METADATOS (título, ruta, corresponsal, tipo, etiquetas, notas y
campos personalizados), no el contenido de los ficheros: sin OCR y sin extraer
texto no hay picos de memoria ni procesos de fondo comiendo CPU.

La tabla virtual `documento_fts` usa el rowid = id del documento, así que no
duplica nada: ocupa unos pocos KB por cada mil documentos.
"""
import re
import threading
from collections import Counter
from contextlib import contextmanager

from django.db import connection
from django.db.models.expressions import RawSQL

CREAR_TABLA = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS documento_fts "
    "USING fts5(texto, tokenize=\"unicode61 remove_diacritics 2\")"
)
BORRAR_TABLA = "DROP TABLE IF EXISTS documento_fts"

# Letras y números, nada más: es lo mismo que considera palabra el índice, así
# que «2024-01» o «luz_casa» se buscan igual que se guardaron.
_PALABRA = re.compile(r"[^\W_]+", re.UNICODE)


# --- Escribir en el índice ----------------------------------------------------
_local = threading.local()


@contextmanager
def aplazar():
    """Junta las reindexaciones de un bloque y hace una sola por documento.

    Guardar una ficha toca el documento, sus etiquetas y sus campos, y cada cosa
    dispara su señal: sin esto se reescribía el índice cinco o seis veces por
    cada Guardar. Se pueden anidar; manda el de fuera.
    """
    if getattr(_local, "pendientes", None) is not None:
        yield
        return
    _local.pendientes = set()
    try:
        yield
    finally:
        pendientes, _local.pendientes = _local.pendientes, None
        indexar_ids(pendientes)


def indexar(documento):
    if getattr(_local, "pendientes", None) is not None:
        _local.pendientes.add(documento.pk)
        return
    _escribir([(documento.pk, documento.texto_indexable())])


def indexar_ids(ids):
    """Reindexa muchos documentos de una vez, a tandas."""
    if getattr(_local, "pendientes", None) is not None:
        _local.pendientes.update(ids)
        return
    from .models import Documento

    ids = list(ids)
    for i in range(0, len(ids), 200):
        docs = Documento.objects.filter(pk__in=ids[i:i + 200]).para_indexar()
        _escribir([(d.pk, d.texto_indexable()) for d in docs])


def _escribir(filas):
    if not filas:
        return
    with connection.cursor() as c:
        c.executemany("DELETE FROM documento_fts WHERE rowid = %s", [(pk,) for pk, _ in filas])
        c.executemany("INSERT INTO documento_fts(rowid, texto) VALUES (%s, %s)", filas)


def borrar(documento_id):
    if getattr(_local, "pendientes", None) is not None:
        _local.pendientes.discard(documento_id)
    with connection.cursor() as c:
        c.execute("DELETE FROM documento_fts WHERE rowid = %s", [documento_id])


def reconstruir(documentos):
    with connection.cursor() as c:
        c.execute("DELETE FROM documento_fts")
        c.executemany(
            "INSERT INTO documento_fts(rowid, texto) VALUES (%s, %s)",
            ((d.pk, d.texto_indexable()) for d in documentos),
        )


# --- Buscar -------------------------------------------------------------------
def _consulta_fts(texto):
    """Pasa lo que escribe el usuario a sintaxis FTS5 segura, con prefijos."""
    from .models import normaliza

    palabras = _PALABRA.findall(normaliza(texto))[:12]
    if not palabras:
        return None
    return " AND ".join(f'"{p}"*' for p in palabras)


def filtrar(qs, texto):
    """Deja en `qs` los documentos que casan. Devuelve (qs, consulta o None).

    Va como subconsulta, no como lista de identificadores: SQLite lo resuelve
    dentro, sin traerse miles de números a Python para devolvérselos, y sin tope
    de resultados (antes se cortaba en 2.000 sin decir nada).
    """
    consulta = _consulta_fts(texto)
    if consulta is None:
        return qs, None
    return qs.filter(pk__in=RawSQL(
        "SELECT rowid FROM documento_fts WHERE documento_fts MATCH %s", [consulta]
    )), consulta


def por_relevancia(qs, consulta):
    """Ordena por lo bien que casa cada documento (bm25, lo hace FTS5)."""
    return qs.extra(
        tables=["documento_fts"],
        where=["documento_fts.rowid = biblioteca_documento.id", "documento_fts MATCH %s"],
        params=[consulta],
        order_by=["documento_fts.rank", "-id"],
    )


# --- Documentos parecidos -----------------------------------------------------
_VACIAS = {
    "para", "como", "sobre", "desde", "hasta", "entre", "este", "esta", "documento",
    "copia", "scan", "escaneo", "imagen", "archivo", "sociedad", "limitada", "anonima",
}


def parecidos(documento, limite=16):
    """Los documentos que más se parecen a este, sin IA: comparten palabras raras.

    Es el «See Also» de DevonThink en versión de andar por casa. Se buscan las
    palabras del título (y el corresponsal) con O en vez de con Y, y bm25 pone
    delante los que comparten las menos corrientes. Los números sueltos no
    cuentan: coincidir en un «2024» no hace parecidos a dos papeles.
    """
    from .models import Documento, normaliza

    texto = documento.titulo
    if documento.corresponsal_id:
        texto += " " + documento.corresponsal.nombre
    palabras = [
        p for p in dict.fromkeys(_PALABRA.findall(normaliza(texto)))
        if len(p) > 2 and not any(c.isdigit() for c in p) and p not in _VACIAS
    ][:10]
    if not palabras:
        return []
    with connection.cursor() as c:
        c.execute(
            "SELECT rowid FROM documento_fts WHERE documento_fts MATCH %s ORDER BY rank LIMIT %s",
            [" OR ".join(f'"{p}"' for p in palabras), limite * 2],
        )
        ids = [fila[0] for fila in c.fetchall() if fila[0] != documento.pk]
    docs = Documento.objects.visibles().con_relaciones().in_bulk(ids)
    return [docs[i] for i in ids if i in docs][:limite]


def sugerencias(documento, vecinos):
    """Qué ponerle a un documento, por votación de los que se le parecen.

    Solo se propone lo que le falta y solo si lo comparte al menos la mitad de
    los parecidos (y dos de ellos como mínimo): mejor callarse que despistar.
    """
    # Lo que está sin catalogar no opina.
    vecinos = [v for v in vecinos if v.corresponsal_id or v.tipo_id or v.etiquetas.all()][:9]
    if len(vecinos) < 2:
        return {}
    minimo = max(2, (len(vecinos) + 1) // 2)

    def ganador(valores):
        cuenta = Counter(v for v in valores if v is not None).most_common(1)
        return cuenta[0][0] if cuenta and cuenta[0][1] >= minimo else None

    salida = {}
    if not documento.corresponsal_id:
        salida["corresponsal"] = ganador(v.corresponsal for v in vecinos)
    if not documento.tipo_id:
        salida["tipo"] = ganador(v.tipo for v in vecinos)
    puestas = {e.pk for e in documento.etiquetas.all()}
    votos = Counter(e for v in vecinos for e in v.etiquetas.all() if e.pk not in puestas)
    salida["etiquetas"] = [e for e, n in votos.most_common(4) if n >= minimo]
    return {k: v for k, v in salida.items() if v}
