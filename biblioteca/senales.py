from django.db.models.signals import m2m_changed, post_delete, post_save, pre_delete
from django.dispatch import receiver

from . import busqueda, miniaturas
from .models import (
    CampoPersonalizado, Corresponsal, Documento, Etiqueta, TipoDocumento, ValorCampo,
)

# Lo que entra en el índice. Cambiar cualquier otra cosa (favorito, visto por
# última vez, tamaño…) no obliga a reescribirlo.
CAMPOS_INDEXADOS = {"titulo", "ruta", "corresponsal", "corresponsal_id", "tipo", "tipo_id", "notas"}


@receiver(post_save, sender=Documento)
def reindexar_documento(sender, instance, update_fields=None, **kwargs):
    if update_fields is None or CAMPOS_INDEXADOS & set(update_fields):
        busqueda.indexar(instance)


@receiver(m2m_changed, sender=Documento.etiquetas.through)
def reindexar_etiquetas(sender, instance, action, pk_set=None, **kwargs):
    if action not in ("post_add", "post_remove", "post_clear"):
        return
    if isinstance(instance, Documento):
        busqueda.indexar(instance)
    elif pk_set:  # desde el otro lado: etiqueta.documentos.add(…)
        busqueda.indexar_ids(pk_set)


@receiver(post_save, sender=ValorCampo)
@receiver(post_delete, sender=ValorCampo)
def reindexar_valores(sender, instance, **kwargs):
    busqueda.indexar_ids([instance.documento_id])


@receiver(post_delete, sender=Documento)
def limpiar_documento(sender, instance, **kwargs):
    busqueda.borrar(instance.pk)
    miniaturas.olvidar(instance)


# --- Renombrar o borrar una etiqueta, un corresponsal o un tipo ----------------
# Su nombre está copiado en el índice de cada documento que lo usa: sin esto, al
# renombrar un corresponsal se seguía encontrando por el nombre de antes y no
# por el nuevo.
def _documentos_de(instance):
    if isinstance(instance, CampoPersonalizado):
        return instance.valores.values_list("documento_id", flat=True)
    return instance.documentos.values_list("pk", flat=True)


def _al_renombrar(sender, instance, created=False, **kwargs):
    if not created:
        busqueda.indexar_ids(list(_documentos_de(instance)))


def _antes_de_borrar(sender, instance, **kwargs):
    instance._por_reindexar = list(_documentos_de(instance))


def _tras_borrar(sender, instance, **kwargs):
    busqueda.indexar_ids(getattr(instance, "_por_reindexar", ()))


for _modelo in (Etiqueta, Corresponsal, TipoDocumento, CampoPersonalizado):
    _nombre = f"catalogo-{_modelo.__name__}"
    post_save.connect(_al_renombrar, sender=_modelo, dispatch_uid=f"{_nombre}-guardar")
    pre_delete.connect(_antes_de_borrar, sender=_modelo, dispatch_uid=f"{_nombre}-antes")
    post_delete.connect(_tras_borrar, sender=_modelo, dispatch_uid=f"{_nombre}-tras")
