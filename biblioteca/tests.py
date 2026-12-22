"""Pruebas de lo que más duele que se rompa: buscar, guardar, escanear y entregar.

Todo ocurre en carpetas temporales; la biblioteca de verdad ni se mira.
"""
import datetime as dt
import shutil
import tempfile
from pathlib import Path

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from . import escaner
from .models import Corresponsal, Documento, Etiqueta, TipoDocumento


class Base(TestCase):
    def setUp(self):
        self.raiz = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.raiz, True)
        for nombre in ("bib", "ent", "dat"):
            (self.raiz / nombre).mkdir()
        ajustes = override_settings(
            BIBLIOTECA_DIR=self.raiz / "bib", ENTRADA_DIR=self.raiz / "ent",
            ALLOWED_HOSTS=["*"], EXIGIR_LOGIN=False,
            STORAGES={
                "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
                "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
            },
        )
        ajustes.enable()
        self.addCleanup(ajustes.disable)
        escaner.olvidar_carpetas()

    def fichero(self, ruta, texto=None):
        destino = self.raiz / "bib" / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto if texto is not None else ruta)
        return destino

    def doc(self, ruta, texto=None, **campos):
        self.fichero(ruta, texto)
        d = escaner.alta(ruta)
        for k, v in campos.items():
            setattr(d, k, v)
        d.save()
        return d

    def lista(self, **consulta):
        r = self.client.get(reverse("biblioteca:biblioteca"), consulta)
        self.assertEqual(r.status_code, 200)
        return {d.pk for d in r.context["pagina"]}


class Busqueda(Base):
    def test_sin_tildes_prefijos_y_numeros(self):
        a = self.doc("2024/Banco/Nómina enero.txt")
        b = self.doc("2023/Luz/Recibo_2023-05.txt")
        self.assertEqual(self.lista(q="nomi"), {a.pk})
        self.assertEqual(self.lista(q="2023-05"), {b.pk})
        self.assertEqual(self.lista(q='"('), {a.pk, b.pk})  # basura: no rompe

    def test_renombrar_y_borrar_una_etiqueta_se_nota_al_buscar(self):
        d = self.doc("a.txt")
        e = Etiqueta.objects.create(nombre="Garaje")
        d.etiquetas.add(e)
        self.assertEqual(self.lista(q="garaje"), {d.pk})
        e.nombre = "Trastero"
        e.save()
        self.assertEqual(self.lista(q="garaje"), set())
        self.assertEqual(self.lista(q="trastero"), {d.pk})
        e.delete()
        self.assertEqual(self.lista(q="trastero"), set())

    def test_filtros_imposibles_no_dan_error(self):
        self.doc("a.txt")
        for consulta in ({"desde": "hola"}, {"anio": "²"}, {"etiqueta": "x"}, {"pagina": "9999"}, {"orden": "zzz"}):
            self.lista(**consulta)

    def test_etiquetas_cualquiera_todas_y_ramas(self):
        padre = Etiqueta.objects.create(nombre="Casa")
        hija = Etiqueta.objects.create(nombre="Luz", padre=padre)
        otra = Etiqueta.objects.create(nombre="Fiscal")
        a, b, c = (self.doc(f"{n}.txt") for n in "abc")
        a.etiquetas.add(hija, otra)
        b.etiquetas.add(hija)
        c.etiquetas.add(otra)
        self.assertEqual(self.lista(etiqueta=padre.pk), {a.pk, b.pk})
        self.assertEqual(self.lista(etiqueta=[padre.pk, otra.pk]), {a.pk, b.pk, c.pk})
        self.assertEqual(self.lista(etiqueta=[padre.pk, otra.pk], modo_etiquetas="y"), {a.pk})

    def test_un_enlace_con_vista_vale_aunque_se_navegue_por_carpetas(self):
        d = self.doc("Casa/a.txt", por_revisar=True)
        self.client.cookies["nav"] = "clasico"
        self.assertEqual(self.lista(vista="por_revisar"), {d.pk})

    def test_duplicados(self):
        a, b = self.doc("x/uno.txt", "igual"), self.doc("y/dos.txt", "igual")
        self.doc("z.txt", "distinto")
        self.assertEqual(self.lista(vista="duplicados"), {a.pk, b.pk})


class Ficha(Base):
    def guardar(self, d, **datos):
        datos = {"titulo": d.titulo, "fecha": d.fecha or "", "notas": d.notas, **datos}
        return self.client.post(reverse("biblioteca:guardar", args=[d.pk]), datos, headers={"X-Parcial": "1"})

    def test_guardar_y_buscar_lo_guardado(self):
        d = self.doc("a.txt")
        r = self.guardar(d, titulo="Contrato del gas", corresponsal_nuevo="Naturgy", etiquetas_nuevas="Hogar,Gas")
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="fila-nueva"')
        d.refresh_from_db()
        self.assertEqual(d.corresponsal.nombre, "Naturgy")
        self.assertEqual({e.nombre for e in d.etiquetas.all()}, {"Hogar", "Gas"})
        self.assertEqual(self.lista(q="naturgy hogar"), {d.pk})

    def test_una_fecha_mala_no_guarda_nada(self):
        d = self.doc("a.txt")
        r = self.guardar(d, titulo="Otro", fecha="ayer", corresponsal_nuevo="Nadie")
        self.assertEqual(r.status_code, 400)
        d.refresh_from_db()
        self.assertEqual(d.titulo, "a")
        self.assertFalse(Corresponsal.objects.exists())

    def test_volver_no_saca_de_la_aplicacion(self):
        d = self.doc("a.txt")
        r = self.client.post(reverse("biblioteca:guardar", args=[d.pk]),
                             {"titulo": "b", "volver": "https://malo.example/"})
        self.assertEqual(r.status_code, 302)
        self.assertNotIn("malo.example", r["Location"])

    def test_sugiere_lo_que_tienen_los_parecidos(self):
        luz, factura = Corresponsal.objects.create(nombre="Iberdrola"), TipoDocumento.objects.create(nombre="Factura")
        for i in range(4):
            self.doc(f"x/recibo electricidad {i}.txt", corresponsal=luz, tipo=factura)
        d = self.doc("recibo electricidad marzo.txt")
        d.corresponsal = None
        d.save()
        r = self.client.get(reverse("biblioteca:afines", args=[d.pk]))
        self.assertContains(r, "Véase también")
        self.assertContains(r, f'data-pon="corresponsal" value="{luz.pk}"')


class Acciones(Base):
    def accion(self, accion, *docs, **extra):
        r = self.client.post(reverse("biblioteca:acciones"),
                             {"accion": accion, "ids": [d.pk for d in docs], **extra}, headers={"X-Parcial": "1"})
        self.assertEqual(r.status_code, 200)
        return r.json()

    def test_papelera_ida_y_vuelta_sin_tocar_el_fichero(self):
        a, b = self.doc("a.txt"), self.doc("b.txt")
        self.assertEqual(self.accion("papelera", a, b)["afectados"], 2)
        self.assertEqual(self.lista(), set())
        self.accion("restaurar", a)
        self.assertEqual(self.lista(), {a.pk})
        self.accion("borrar_definitivo", a, b)  # solo quita lo que está en la papelera
        self.assertEqual(set(Documento.objects.values_list("pk", flat=True)), {a.pk})
        self.assertTrue((self.raiz / "bib/b.txt").exists())

    def test_mover_no_se_sale_de_la_biblioteca(self):
        a = self.doc("a.txt")
        self.accion("mover", a, carpeta="Casa/Luz")
        a.refresh_from_db()
        self.assertEqual(a.ruta, "Casa/Luz/a.txt")
        self.client.post(reverse("biblioteca:mover", args=[a.pk]), {"carpeta": "../../fuera"})
        a.refresh_from_db()
        self.assertTrue(a.ruta_absoluta.is_file())
        self.assertTrue(a.ruta_absoluta.resolve().is_relative_to((self.raiz / "bib").resolve()))


class Escaner(Base):
    def test_movido_ausente_y_de_vuelta(self):
        f = self.fichero("a/uno.txt")
        escaner.escanear()
        d = Documento.objects.get()
        d.notas = "importante"
        d.save()
        (self.raiz / "bib/b").mkdir()
        f.rename(self.raiz / "bib/b/dos.txt")
        escaner.escanear()
        d = Documento.objects.get()
        self.assertEqual((d.ruta, d.notas, d.estado), ("b/dos.txt", "importante", Documento.OK))
        (self.raiz / "bib/b/dos.txt").rename(self.raiz / "aparte")
        escaner.escanear()
        self.assertEqual(Documento.objects.get().estado, Documento.AUSENTE)
        (self.raiz / "aparte").rename(self.raiz / "bib/b/dos.txt")
        escaner.escanear()
        self.assertEqual(Documento.objects.get().estado, Documento.OK)

    def test_el_buzon_archiva_y_salta_la_basura_del_nas(self):
        (self.raiz / "ent/2024-03-02 Recibo.txt").write_text("hola")
        (self.raiz / "ent/.@__thumb").mkdir()
        (self.raiz / "ent/.@__thumb/x.jpg").write_text("no")
        memoria = {}
        escaner.procesar_entrada(memoria)  # la primera pasada solo mira el tamaño
        docs = escaner.procesar_entrada(memoria)
        self.assertEqual([(d.titulo, d.fecha, d.por_revisar) for d in docs], [("Recibo", dt.date(2024, 3, 2), True)])
        self.assertTrue((self.raiz / "ent/.@__thumb/x.jpg").exists())

    def test_subir(self):
        r = self.client.post(reverse("biblioteca:subir"), {"ficheros": [
            SimpleUploadedFile("nota.txt", b"hola"), SimpleUploadedFile("virus.exe", b"x")]}, headers={"X-Parcial": "1"}).json()
        self.assertEqual((len(r["creados"]), len(r["fallidos"])), (1, 1))


class Entrega(Base):
    def pedir(self, d, **cabeceras):
        r = self.client.get(reverse("biblioteca:fichero", args=[d.pk]), headers=cabeceras)
        cuerpo = b"".join(r.streaming_content) if r.streaming else r.content
        return r, cuerpo

    def test_tramos_y_304(self):
        d = self.doc("a.txt", "0123456789")
        r, cuerpo = self.pedir(d)
        self.assertEqual((r.status_code, cuerpo, r["Accept-Ranges"]), (200, b"0123456789", "bytes"))
        etag = r["ETag"]
        for rango, esperado in (("bytes=2-4", b"234"), ("bytes=7-", b"789"), ("bytes=-3", b"789"), ("bytes=8-99", b"89")):
            r, cuerpo = self.pedir(d, Range=rango)
            self.assertEqual((r.status_code, cuerpo), (206, esperado))
        self.assertEqual(self.pedir(d, Range="bytes=50-60")[0].status_code, 416)
        self.assertEqual(self.pedir(d, **{"If-None-Match": etag})[0].status_code, 304)

    def test_un_html_no_corre_como_parte_de_la_aplicacion(self):
        d = self.doc("a.txt", mime="text/html")
        self.assertEqual(self.pedir(d)[0]["Content-Security-Policy"], "sandbox")


class Paginas(Base):
    def test_todas_abren(self):
        d = self.doc("Casa/a.txt")
        d.etiquetas.add(Etiqueta.objects.create(nombre="E"))
        for nombre, args in (("organizar", []), ("estado", []), ("panel", [d.pk]),
                             ("ver", [d.pk]), ("vista", [d.pk]), ("rapido", [])):
            self.assertEqual(self.client.get(reverse(f"biblioteca:{nombre}", args=args)).status_code, 200, nombre)
        for consulta in ("nav=clasico&carpeta=Casa", "modo=rejilla", "vista=papelera", "q=a&parcial=filtrado"):
            self.assertEqual(self.client.get(f"/?{consulta}").status_code, 200, consulta)

    def test_una_etiqueta_no_puede_colgar_de_si_misma(self):
        a = Etiqueta.objects.create(nombre="A")
        b = Etiqueta.objects.create(nombre="B", padre=a)
        r = self.client.post(reverse("biblioteca:organizar_guardar"),
                             {"que": "etiqueta", "id": a.pk, "nombre": "A", "padre": b.pk, "color": "#112233"},
                             headers={"X-Parcial": "1"})
        self.assertEqual(r.status_code, 400)

    def test_salir_no_es_un_enlace(self):
        self.assertEqual(self.client.get(reverse("biblioteca:salir")).status_code, 405)
