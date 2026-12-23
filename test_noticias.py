import unittest
from datetime import datetime, timezone

import noticias as N

AHORA = datetime(2026, 12, 23, 12, tzinfo=timezone.utc)


def rss(items):
    return ('<rss xmlns:News="https://www.bing.com/news/search"><channel>' + items + "</channel></rss>").encode()


GOOGLE = rss("""<item><title>Anglo American suspende Los Bronces - Diario Financiero</title>
<link>https://news.google.com/rss/articles/abc</link><pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate>
<source url="https://www.df.cl">Diario Financiero</source></item>
<item><title>Anglo American cae - Reuters</title><link>https://news.google.com/rss/articles/x</link>
<pubDate>Tue, 22 Dec 2026 10:00:00 GMT</pubDate><source url="https://www.reuters.com">Reuters</source></item>
<item><title>Nota antigua de Anglo - Emol</title><link>https://news.google.com/rss/articles/y</link>
<pubDate>Tue, 01 Dec 2026 10:00:00 GMT</pubDate><source url="https://www.emol.com">Emol</source></item>""")
BING = rss("""<item><title>Anglo American suspende Los Bronces</title>
<link>http://www.bing.com/news/apiclick.aspx?ref=x&amp;url=https%3a%2f%2fwww.df.cl%2fnota&amp;c=1</link>
<pubDate>Tue, 22 Dec 2026 10:05:00 GMT</pubDate><News:Source>DF</News:Source></item>""")
FEED = rss("""<item><title>Codelco sube</title><link>https://www.mch.cl/a</link></item>
<item><title>Fundición Chagres reabre</title><link>https://www.mch.cl/b</link></item>""")


class Pruebas(unittest.TestCase):
    def test_filtra_y_no_repite(self):
        datos = {"noticias": []}
        hall = N.leer_rss(GOOGLE, "google") + N.leer_rss(BING, "bing")
        nuevas = N.incorporar(datos, hall, 3, AHORA)
        self.assertEqual([n["titulo"] for n in nuevas], ["Anglo American suspende Los Bronces"])
        self.assertEqual(N.incorporar(datos, hall, 3, AHORA), [])

    def test_bing_url_real(self):
        n = N.leer_rss(BING, "bing")[0]
        self.assertEqual((n["url"], n["medio"]), ("https://www.df.cl/nota", "DF"))

    def test_feed_solo_menciones(self):
        self.assertEqual([n["url"] for n in N.leer_rss(FEED, "feed")], ["https://www.mch.cl/b"])

    def test_nacional(self):
        for d, esperado in {"df.cl": True, "digital.elmercurio.com": True, "reuters.com": False,
                            "falsoemol.com": False, "angloamerican.cl": False}.items():
            self.assertEqual(N.es_nacional(d), esperado, d)


if __name__ == "__main__":
    unittest.main()
