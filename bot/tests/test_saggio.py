import unittest
from datetime import datetime, timedelta, timezone

from bot.saggio import testo as T

IO = "999"
ORA = datetime(2026, 11, 6, 7, 40, tzinfo=timezone.utc)


def msg(i, ore_fa=1.0, autore=IO, embeds=None, file=None):
    m = {"id": str(i), "author": {"id": autore},
         "timestamp": (ORA - timedelta(hours=ore_fa)).isoformat().replace("+00:00", "Z"),
         "embeds": embeds or [], "attachments": []}
    if file:
        m["attachments"] = [{"filename": file}]
    return m


def emb(desc, titolo=None):
    e = {"description": desc}
    if titolo:
        e["title"] = titolo
        e["footer"] = {"text": T.PIEDE}
    return e


class TestPagine(unittest.TestCase):
    def test_pagina_su_piu_messaggi(self):
        ms = [msg(1, embeds=[emb("Primo.", "Cronache della Gilda — Giorno 2, Era della Rinascita")]),
              msg(2, embeds=[emb("Secondo."), emb("**Bilancio della giornata**\nnumeri")])]
        (p,) = T.pagine(ms, IO)
        self.assertEqual(p["id"], "1")
        self.assertIn("Secondo.", p["testo"])

    def test_altri_messaggi_non_sono_pagine(self):
        ms = [msg(1, embeds=[emb("Guida", "Come funziona il diario")]),       # niente «Cronache» né piede
              msg(2, autore="123", embeds=[emb("x", "Cronache finte")]),     # non del bot
              msg(3, embeds=[emb("Avviso senza titolo")])]                   # seguito senza pagina
        self.assertEqual(T.pagine(ms, IO), [])

    def test_messaggio_di_altri_chiude_la_pagina(self):
        ms = [msg(1, embeds=[emb("A.", "Cronache della Gilda — Giorno 2")]),
              msg(2, autore="123", embeds=[emb("intruso")]),
              msg(3, embeds=[emb("non è seguito")])]
        (p,) = T.pagine(ms, IO)
        self.assertNotIn("non è seguito", p["testo"])

    def test_da_narrare_salta_fatte_e_vecchie(self):
        ms = [msg(1, ore_fa=30, embeds=[emb("vecchia", "Cronache della Gilda — Giorno 1")]),
              msg(2, ore_fa=2, embeds=[emb("nuova", "Cronache della Gilda — Giorno 2")]),
              msg(3, ore_fa=1, embeds=[emb("altra", "Le Cronache dei primi giorni")]),
              msg(4, ore_fa=0.5, file="cronaca-3.mp4")]
        self.assertEqual([p["id"] for p in T.da_narrare(ms, IO, ORA)], ["2"])

    def test_video_di_altri_non_conta(self):
        ms = [msg(2, ore_fa=2, embeds=[emb("nuova", "Cronache della Gilda — Giorno 2")]),
              msg(4, ore_fa=1, autore="123", file="cronaca-2.mp4")]
        self.assertEqual([p["id"] for p in T.da_narrare(ms, IO, ORA)], ["2"])


class TestTesto(unittest.TestCase):
    def test_pulisci_toglie_bilancio_e_markdown(self):
        t = "Fu **grande** e *strano*.\n\n> citazione\n\n**Bilancio della giornata**\n**Sciatalgia** — livello 1 → 6"
        p = T.pulisci(t)
        self.assertEqual(p, "Fu grande e strano.\n\ncitazione")

    def test_frasi_con_virgolette(self):
        self.assertEqual(T.frasi("Fu là che portò a compimento «Marla's Last Wish». Cadde. Tornò!"),
                         ["Fu là che portò a compimento «Marla's Last Wish».", "Cadde.", "Tornò!"])

    def test_blocchi_uniscono_frasi_corte(self):
        bl = T.blocchi("Cronache della Gilda — Giorno 2, Era della Rinascita",
                       "Nessun corno, nessuno stendardo. Soltanto la nebbia della tomba e una lama.\n\nCadde.")
        self.assertEqual(bl[0], ["Cronache della Gilda. Giorno 2, Era della Rinascita."])
        self.assertEqual(bl[1], ["Nessun corno, nessuno stendardo. Soltanto la nebbia della tomba e una lama."])
        self.assertEqual(bl[2], ["Cadde."])  # da sola nel paragrafo: resta da sola

    def test_frase_corta_finale_va_con_la_precedente(self):
        bl = T.blocchi("Cronache", "Una frase abbastanza lunga da stare da sola, davvero. Cadde.")
        self.assertEqual(bl[1], ["Una frase abbastanza lunga da stare da sola, davvero. Cadde."])

    def test_per_la_voce(self):
        d = {"_nota": "x", "Nyarlathotep": "Niarlatòtep", "GattaMorta": "Gatta Morta", "Elu": "Èlu"}
        self.assertEqual(T.per_la_voce("Nyarlathotep e GattaMorta, poi Elu. Nyarlathotep!", d),
                         "Niarlatòtep e Gatta Morta, poi Èlu. Niarlatòtep!")
        # solo parole intere: Elune e Nyarlathotepx restano come sono; anche dopo l'apostrofo nessun cambio
        self.assertEqual(T.per_la_voce("Elune, Nyarlathotepx, dell'Elu", d), "Elune, Nyarlathotepx, dell'Elu")
        self.assertEqual(T.per_la_voce("testo", {}), "testo")

    def test_dizionario_di_pronuncia_valido(self):
        from bot.saggio import voce
        d = voce.pronuncia()
        self.assertIn("Nyarlathotep", d)
        self.assertTrue(all(isinstance(v, str) and v for v in d.values()))

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "serve ffmpeg (non c'è sul runner della CI)")
    def test_la_voce_legge_la_pronuncia_i_sottotitoli_no(self):
        import tempfile, wave, io
        from pathlib import Path
        from bot.saggio import voce
        letti = []

        def parla(testo, chiave):
            letti.append(testo)
            b = io.BytesIO()
            with wave.open(b, "wb") as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(bytes(4800))
            return b.getvalue()

        with tempfile.TemporaryDirectory() as tmp:
            _, tempi, _ = voce.leggi([["Nyarlathotep scaglia uno Shadow Bolt da 536 sul nemico."]], Path(tmp), "k", parla)
        self.assertIn("Niarlatòtep", letti[0])
        self.assertIn("Nyarlathotep", tempi[0]["testo"])

    def test_pezzi_sottotitoli(self):
        t = "parola " * 40
        for p in T.pezzi(t):
            self.assertLessEqual(len(p), T.MAX_SOTTOTITOLO)
        self.assertEqual(" ".join(T.pezzi(t)), t.strip())

    def test_srt(self):
        tempi = [{"testo": "Prima frase.", "da": 0.0, "a": 2.0}, {"testo": "Seconda.", "da": 2.5, "a": 4.0}]
        s = T.srt(tempi, 3.5)
        self.assertIn("00:00:03,500 -->", s)
        self.assertIn("Seconda.", s)


class TestBocca(unittest.TestCase):
    RATE = 1000

    def suono(self, *pezzi):
        """pezzi: (secondi, forte?) -> campioni (onda quadra o silenzio)."""
        out = []
        for sec, forte in pezzi:
            out += [(3000 if i % 2 else -3000) if forte else 0 for i in range(int(sec * self.RATE))]
        return out

    def test_virgola_chiude_la_bocca_respiro_corto_no(self):
        c = self.suono((0.2, False), (0.5, True), (0.5, False), (0.4, True), (0.25, False), (0.4, True), (0.2, False))
        iv = T.parlato(c, self.RATE)
        self.assertEqual(len(iv), 2)                       # la pausa di 0,5 s separa, il respiro di 0,25 no
        self.assertAlmostEqual(iv[0][0], 0.2, delta=0.03)
        self.assertAlmostEqual(iv[0][1], 0.7, delta=0.03)
        self.assertAlmostEqual(iv[1][0], 1.2, delta=0.03)
        self.assertAlmostEqual(iv[1][1], 2.25, delta=0.03)

    def test_silenzio_e_schiocchi(self):
        self.assertEqual(T.parlato([0] * 500, self.RATE), [])
        c = self.suono((0.5, True), (0.5, False), (0.03, True), (0.5, False))
        self.assertEqual(len(T.parlato(c, self.RATE)), 1)  # lo schiocco di 30 ms non apre la bocca

    def test_maschera_segue_la_voce(self):
        tempi = [{"testo": "x", "da": 0.0, "a": 2.0, "voce": [(0.0, 0.8), (1.2, 2.0)]}]
        m = T.maschera(tempi, 1.0, 4.0, fps=10, rampa=2)
        self.assertEqual(len(m), 40)
        self.assertEqual(m[0], 0)                  # sigla: bocca chiusa
        self.assertEqual(m[14], 255)               # 1,45 s: parla
        self.assertEqual(m[20], 0)                 # 2,05 s: la virgola, bocca chiusa
        self.assertEqual(m[27], 255)               # 2,75 s: parla di nuovo
        self.assertEqual(m[-1], 0)                 # coda
        self.assertTrue(all(abs(a - b) <= 128 for a, b in zip(m, m[1:])))  # niente scatti

    def test_maschera_senza_intervalli_usa_il_blocco(self):
        m = T.maschera([{"testo": "x", "da": 0.0, "a": 1.0}], 0.0, 2.0, fps=10, rampa=1)
        self.assertEqual(m[5], 255)
        self.assertEqual(m[15], 0)


if __name__ == "__main__":
    unittest.main()


class TestVideoPesante(unittest.TestCase):
    """Pagine lunghe (Drowned City, 3/12: 416 s, 10,7 MB al ripiego vecchio): servono altri ripieghi."""

    def test_pagina_lunga_scende_ad_audio_leggero(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from bot.saggio import video as V
        prove = []

        def finto_ffmpeg(args, cwd, check):
            # stima del peso: (video + audio) * durata, come i run veri (120k+80k a 540p = 10,7 MB)
            b = int(args[args.index("-b:v") + 1]) if "-b:v" in args else 600_000
            a = int(args[args.index("-b:a") + 1].rstrip("k")) * 1000
            prove.append((b, a))
            Path(cwd, "cronaca.mp4").write_bytes(b"x" * int((b + a) * 1.03 * 416 / 8))

        with tempfile.TemporaryDirectory() as d, mock.patch.object(V.subprocess, "run", finto_ffmpeg):
            Path(d, "voce.wav").write_bytes(b"")
            out = V.monta(Path(d), Path(d, "voce.wav"), [{"testo": "Prova.", "da": 0.0, "a": 1.0}],
                          416 - V.INTRO - V.CODA)
            self.assertLessEqual(out.stat().st_size, V.LIMITE)
        self.assertEqual(prove[-1][1], 48_000)
