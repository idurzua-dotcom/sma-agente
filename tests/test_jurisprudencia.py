import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import jurisprudencia as j


class Motor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.con = j.abrir(str(Path(self.tmp.name) / "t.db"))
        j.guardar(self.con, "a", "Página uno.\fLos humedales y la elusión al SEIA.", tribunal="1TA",
                  rol="r-010-2020", fecha="2020-05-01", caratula="Junta de Vecinos con SMA")
        j.guardar(self.con, "b", "Daño ambiental al acuífero. Prescripción de la acción.", tribunal="3TA",
                  rol="D-3-2019", fecha="2021-12-31", caratula="Estado de Chile con Áridos Ltda.")

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def roles(self, q="", **k):
        return {r["rol"] for r in j.buscar(self.con, q, **k)[1]}

    def test_sintaxis(self):
        for q, esperado in {
            "humedal ELUSION": {"R-10-2020"}, "humedal acuifero": set(),
            "humedal|acuifero": {"R-10-2020", "D-3-2019"}, '"dano ambiental"': {"D-3-2019"},
            '"ambiental dano"': set(), '"ambiental dano"~3': {"D-3-2019"},
            "ambiental -prescripcion": set(), "aridos": {"D-3-2019"}, '"humedal"': set(),
            'acuífero (AND) "': set(), "": {"R-10-2020", "D-3-2019"},
        }.items():
            with self.subTest(q):
                self.assertEqual(self.roles(q), esperado)
        with self.assertRaises(j.ErrorConsulta):
            self.roles("-humedal")

    def test_filtros(self):
        self.assertEqual(self.roles(hasta="2021"), {"R-10-2020", "D-3-2019"})
        self.assertEqual(self.roles(hasta="2020"), {"R-10-2020"})
        self.assertEqual(self.roles(tipo="D"), {"D-3-2019"})
        self.assertEqual(self.roles(tribunal="1ta", rol="R 10-2020"), {"R-10-2020"})
        self.assertEqual(self.roles(caratula="aridos"), {"D-3-2019"})

    def test_extracto_pagina_y_marca(self):
        e = j.buscar(self.con, "elusion")[1][0]["extractos"][0]
        a, b = e["marcas"][0]
        self.assertEqual((e["pagina"], e["texto"][a:b]), (2, "elusión"))

    def test_caso_y_reemplazo(self):
        self.assertEqual(j.buscar(self.con, caso="un acuífero contaminado")[1][0]["rol"], "D-3-2019")
        j.guardar(self.con, "a", "otro texto", tribunal="1TA", rol="R-10-2020")
        self.assertEqual(self.roles("humedal"), set())

    def test_fojas(self):
        t, f = j.separar_fojas("Fojas 1.358\nmil trescientos cincuenta y ocho\n\nVISTOS: a fojas 3\fsin timbre")
        self.assertEqual((t, f), ("VISTOS: a fojas 3\fsin timbre", ["1358", ""]))
        t, f = j.separar_fojas("Fojas 300\ntrescientos\n\nUno de los reclamantes")
        self.assertEqual((t, f), ("Uno de los reclamantes", ["300"]))

    def test_foja_al_pie_y_timbres(self):
        t, f = j.separar_fojas("REPÚBLICA DE CHILE\nSEGUNDO TRIBUNAL AMBIENTAL\nel límite\ndoscientos cincuenta y uno 251\n"
                               "2408C055-4F48-4E8D-BCC8-FD2B0F177D73\nSu validez puede ser consultada en www.x.cl\f"
                               "SEGUNDO TRIBUNAL AMBIENTAL\nurbano, artículo 10")
        self.assertEqual((t, f), ("el límite\furbano, artículo 10", ["251", ""]))

    def test_roles(self):
        for a, b in {"Sentencia_3TA_R_40_2023_firmado": "R-40-2023", "DE-1-2025": "DE-1-2025", "R N° 5-2019": "R-5-2019",
                     "D 05-2015": "D-5-2015"}.items():
            self.assertEqual(j.norm_rol(a), b)

    def test_fecha(self):
        self.assertEqual(j.fecha_sentencia("Santiago, treinta y uno de marzo de dos mil veintidós."), "2022-03-31")
        self.assertEqual(j.fecha_sentencia("Valdivia, 5 de enero de 2019"), "2019-01-05")
        self.assertEqual(j.fecha_sentencia("sin fecha"), "")


if __name__ == "__main__":
    unittest.main()
