"""Momenti candidati di una giornata di gioco, contatori tra i giorni e riassunto per Claude."""
from __future__ import annotations

import copy
import json
import math
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from .testo import pulito

UNIONE_S = 300          # episodi condivisi: entro 5 minuti
DOPO_MORTE_S = 30       # nessuna morte entro 30 s dalla fine del combattimento
PESCA_S = 120           # pesca finita entro 120 s prima della fuga
DROP_BOSS_S = 120       # bottino senza fonte entro 120 s da un boss ucciso
ORO_FOLLE = 100 * 10000  # 100 oro in rame
MAX_RIASSUNTO = 40
MISSIONE_S = 3600        # uccisioni di una missione: entro un'ora prima della consegna
MISSIONE_RIPIEGO_S = 1800  # senza obiettivi: solo gli ultimi 30 minuti
MAX_MISSIONI_RICORDATE = 2000  # titoli gia' visti nei giorni passati (nello stato)
GIA_VISTA_MENO = 6      # punti in meno per una missione gia' vista in un giorno passato
LIVELLO_BASSO = 10        # sotto: i livelli diventano un solo momento
VERDE_MAX_LIVELLO = 15   # bottino verde: solo sotto questo livello
MAX_MISSIONI = 2         # missioni per giocatore nella giornata
TESTI_MISSIONE = (("trama", "Trama", 600), ("obiettivi", "Obiettivi", 300), ("consegna", "Consegna", 400))
SALTA = (TypeError, ValueError, KeyError, AttributeError, IndexError, OverflowError)

NOMI_TIPO = {
    "drop": "Bottino", "boss_ucciso": "Boss ucciso", "wipe_ripetuti": "Wipe", "fuga": "Fuga",
    "salvataggio": "Salvataggio", "morte": "Morte", "duello": "Duello", "livello": "Livello",
    "prima_visita": "Prima visita", "spesa": "Spesa", "missione_abbandonata": "Missione abbandonata",
    "missione": "Missione", "livelli": "Livelli", "cavalcatura": "Cavalcatura",
    "impresa": "IMPRESA",
}
CAVALCATURA_PUNTI = 80   # una nuova cavalcatura: sempre tra i momenti in cima
CAVALCATURA_PRIMA_S = 1800  # missioni e spese per cavalcare: fino a 30 minuti prima dell'oggetto...
CAVALCATURA_DOPO_S = 300    # ...e fino a 5 minuti dopo
# Nomi degli oggetti cavalcatura (client inglese e italiano): solo bottino blu o meglio.
MONTURA = re.compile(r"""(?ix)
    ^(reins|horn|whistle|bridle)\s+of\b
  | \b(horse|warhorse|steed|charger|stallion|mare|pinto|palomino|kodo|raptor|ram|mechanostrider
       |battlestrider|frostsaber|nightsaber|warsaber|tiger|wolf|frostwolf|turtle)$
  | ^(redini|corno|fischietto|briglie)\b
  | \b(cavallo|destriero|stallone|giumenta)\b
""")
IMPRESA_PUNTI = 100      # tutte le ali di un complesso in una giornata: il momento piu' grande
# Complessi con piu' ali: per ogni ala, il boss finale che la chiude (nomi del client inglese).
COMPLESSI = {
    "Scarlet Monastery": {"Graveyard": "Bloodmage Thalnos", "Library": "Arcanist Doan",
                          "Armory": "Herod", "Cathedral": "High Inquisitor Whitemane"},
    "Dire Maul": {"East": "Alzzin the Wildshaper", "West": "Prince Tortheldrin", "North": "King Gordok"},
}
CAVALCARE = re.compile(r"(?i)\b(ride|riding|mount|mounts|steed|cavalca\w*)\b")
SPIEGA_TIPO = {"fuga": "sopravvissuto a ≥4 nemici con poca vita",
               "impresa": "il momento piu' grande della giornata: raccontalo con entusiasmo travolgente"}
QUALITA = {2: "non comune", 3: "raro", 4: "epico", 5: "leggendario"}
INSIEME = {"gruppo": "nello stesso gruppo",
           "stessa_zona": "solo stessa zona e stessa ora (nessun dato di gruppo: forse non erano insieme)",
           "separati": "no: l'hanno completata in momenti diversi, ognuno per conto suo"}


# --- letture difensive -------------------------------------------------------

def _int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float) and math.isfinite(v) and abs(v) < 1e15:
        return int(v)
    return None


def _str(v) -> str | None:
    return v if isinstance(v, str) and v else None


def _lista(v) -> list:
    return v if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def _zona(e: dict) -> str | None:
    """Chiave di zona per le unioni: istanza o zona."""
    return _str(e.get("inst")) or _str(e.get("z"))


def _dove(e: dict) -> str:
    inst = _str(e.get("inst"))
    if inst:
        return inst
    z, s = _str(e.get("z")), _str(e.get("s"))
    if z and s and s != z:
        return f"{z}, {s}"
    return z or s or "luogo sconosciuto"


def _nome_base(v) -> str | None:
    """Nome del personaggio senza reame, minuscolo (per confronti)."""
    n = _str(v)
    return n.split("-", 1)[0].lower() if n else None


def _nomi_conta(v, limite: int = 4) -> list[str]:
    """[{name, n}] -> ["Nome x3", ...]"""
    out = []
    for x in _lista(v):
        x = _dict(x)
        nome = _str(x.get("name"))
        if not nome:
            continue
        n = _int(x.get("n"))
        out.append(f"{nome} x{n}" if n and n > 1 else nome)
    return out[:limite]


def _boss_key(e: dict) -> str | None:
    i = _int(e.get("id"))
    return str(i) if i is not None else _str(e.get("name"))


def _finestra(e: dict) -> tuple[int, int]:
    t = _int(e.get("t"))
    da, a = _int(e.get("from")), _int(e.get("to"))
    return (da if da is not None else t, a if a is not None else t)


# --- cronologia per giocatore -------------------------------------------------

def _cronologia(sessioni) -> dict[str, dict]:
    """giocatore -> {eventi, episodi [(ep, char)], char, char_l, gruppi [(t, nomi)]}."""
    out: dict[str, dict] = {}
    for s in _lista(sessioni):
        try:
            if not isinstance(s, dict):
                continue
            g = _str(s.get("giocatore"))
            se = _dict(s.get("sessione"))
            if not g:
                continue
            p = out.setdefault(g, {"eventi": [], "episodi": [], "char": set(), "char_l": set(), "gruppi": [],
                                   "livello_iniziale": None, "scontri": []})
            if p["livello_iniziale"] is None:
                liv = _int(se.get("level"))
                p["livello_iniziale"] = liv if liv is not None and liv > 0 else None
            char = _str(se.get("char"))
            if char:
                p["char"].add(char)
                p["char_l"].add(_nome_base(char))
            for e in _lista(se.get("events")):
                if isinstance(e, dict) and _int(e.get("t")) is not None and _str(e.get("k")):
                    p["eventi"].append(e)
                    m = e.get("members")
                    if m == {}:
                        m = []  # tabella Lua vuota = gruppo vuoto
                    if e.get("k") == "group" and isinstance(m, list):
                        p["gruppi"].append((_int(e["t"]), {n for n in map(_nome_base, m) if n}))
            for ep in _lista(s.get("combattimenti")):
                if isinstance(ep, dict) and _int(ep.get("to")) is not None:
                    p["episodi"].append((ep, char))
            for sc in _lista(s.get("scontri")):
                if isinstance(sc, dict) and _int(sc.get("to")) is not None and _str(sc.get("boss")):
                    p["scontri"].append(sc)
        except SALTA:
            continue
    for p in out.values():
        p["eventi"].sort(key=lambda e: _int(e["t"]))
        p["episodi"].sort(key=lambda x: _int(x[0]["to"]))
        p["gruppi"].sort(key=lambda x: x[0])
    return dict(sorted(out.items()))


def _membri(p: dict, t: int) -> set:
    """Membri dell'ultimo gruppo del giocatore a t (vuoto se nessun evento di gruppo prima)."""
    m: set = set()
    for tg, nomi in p["gruppi"]:
        if tg > t:
            break
        m = nomi
    return m


def _insieme(pa: dict, ta: int, pb: dict, tb: int) -> str | None:
    """"gruppo" se erano nello stesso gruppo, "nodati" se nessuno dei due ha dati di gruppo."""
    ha, hb = bool(pa["gruppi"]), bool(pb["gruppi"])
    if not ha and not hb:
        return "nodati"
    a_b = ha and bool(_membri(pa, ta) & pb["char_l"])
    b_a = hb and bool(_membri(pb, tb) & pa["char_l"])
    ok = (a_b and b_a) if (ha and hb) else (a_b or b_a)
    return "gruppo" if ok else None


def _di_tipo(p: dict, k: str) -> list[dict]:
    return [e for e in p["eventi"] if e.get("k") == k]


def _evento_a(p: dict, t: int, k: str | None = None) -> dict | None:
    """Evento del tipo `k` con t esatto, altrimenti l'ultimo evento con un luogo prima di t."""
    if k:
        for e in p["eventi"]:
            if e.get("k") == k and _int(e.get("t")) == t:
                return e
    prima = None
    for e in p["eventi"]:
        if _int(e["t"]) > t:
            break
        if _zona(e):
            prima = e
    return prima


def _livello_a(p: dict, t: int) -> int | None:
    """Livello del giocatore a t: ultimo evento level fino a t, altrimenti quello della prima sessione."""
    liv = p.get("livello_iniziale")
    for e in p["eventi"]:
        if _int(e["t"]) > t:
            break
        if e.get("k") == "level":
            v = _int(e.get("level"))
            if v is not None and v > 0:
                liv = v
    return liv


def _incontri(p: dict) -> list[dict]:
    """Incontri validi in ordine: {e, key, nome, ok}."""
    out = []
    for e in _di_tipo(p, "encounter"):
        key, ok = _boss_key(e), e.get("ok")
        if key is None or not isinstance(ok, bool):
            continue
        out.append({"e": e, "key": key, "nome": _str(e.get("name")) or key, "ok": ok})
    return out


def _boss_del_bottino(e: dict, uccisi: list[dict]) -> tuple[dict | None, bool]:
    """(uccisione da cui viene il bottino o None, presunta: solo per vicinanza nel tempo)."""
    t = _int(e.get("t"))
    src = _str(e.get("src"))
    if src:
        stessi = [u for u in uccisi if u["nome"] == src]
        prima = [u for u in stessi if _int(u["e"]["t"]) <= t]
        scelti = prima or stessi
        return (scelti[-1] if scelti else None), False
    if "src" in e:
        return None, False
    for u in reversed(uccisi):
        dt = t - _int(u["e"]["t"])
        if 0 <= dt <= DROP_BOSS_S and _zona(u["e"]) == _zona(e):
            return u, True
    return None, False


def _morto_dopo(p: dict, t: int) -> bool:
    for e in _di_tipo(p, "death"):
        if t <= _int(e["t"]) <= t + DOPO_MORTE_S:
            return True
    for ep, _ in p["episodi"]:
        if ep.get("kind") == "death" and t <= _int(ep["to"]) <= t + DOPO_MORTE_S:
            return True
    return False


def _colpo(c, chi="who") -> str | None:
    """{who, spell, target, amount, crit} -> "Sciatalgia, Ambush da 514 CRITICO su Mograine"."""
    c = _dict(c)
    who, spell, n = _str(c.get(chi)), _str(c.get("spell")), _int(c.get("amount"))
    if not who or n is None:
        return None
    s = f"{who} con {spell or 'un colpo'}: {n}" + (" CRITICO" if c.get("crit") is True else "")
    target = _str(c.get("target")) or _str(c.get("vittima"))
    return s + (f" su {target}" if target and chi == "who" and c.get("vittima") is None else "")


def _scontro_di(p: dict, e: dict) -> dict | None:
    """Lo scontro del pacchetto (tutto il gruppo) per l'incontro `e`: stesso boss e stessa fine."""
    nome, a = _str(e.get("name")), _finestra(e)[1]
    for sc in p.get("scontri", []):
        if _str(sc.get("boss")) == nome and abs((_int(sc.get("to")) or 0) - a) <= 5:
            out: dict = {}
            colpi = [x for x in (_colpo(c) for c in _lista(sc.get("colpi"))[:6]) if x]
            if colpi:
                out["colpi_piu_forti"] = colpi
            grazia = []
            for g in _lista(sc.get("colpiDiGrazia"))[:4]:
                g = _dict(g)
                x = _colpo(g)
                if x and _str(g.get("vittima")):
                    grazia.append(f"{g['vittima']} finito da {x}")
            if grazia:
                out["colpi_di_grazia"] = grazia
            crit = [f"{_str(_dict(c).get('name'))} {_int(_dict(c).get('n'))}" for c in _lista(sc.get("critici"))[:6]
                    if _str(_dict(c).get("name")) and _int(_dict(c).get("n"))]
            if crit:
                out["critici"] = crit
            nem = _colpo(sc.get("colpoNemico"))
            if nem:
                out["colpo_nemico_piu_forte"] = nem
            abil = [_str(_dict(x).get("name")) for x in _lista(sc.get("abilita"))[:12]]
            if any(abil):
                out["abilita_nemiche"] = [x for x in abil if x]
            caduti = [x for x in (_str(c) for c in _lista(sc.get("caduti"))) if x]
            if caduti:
                out["alleati_caduti"] = caduti
            da = _int(sc.get("from"))
            if da is not None and _int(sc.get("to")) is not None:
                out["durata_secondi"] = _int(sc["to"]) - da
            return out or None
    return None


def _cand(tipo, punti, t, dove, g, fatti, perche, zona=None, fin=None) -> dict:
    return {"tipo": tipo, "punti": punti, "quando": t, "dove": dove, "chi": [g],
            "fatti": fatti, "perche": perche, "_g": g, "_zona": zona, "_fin": fin or (t, t)}


# --- generatori di candidati --------------------------------------------------

def _da_boss(g: str, p: dict, cont: dict) -> list[dict]:
    out = []
    prec = _dict(cont.get("boss"))
    insegui = _dict(cont.get("inseguiti"))
    wipe: dict[str, list[dict]] = {}
    wipe_oggi: dict[str, int] = {}
    oggi: dict[str, int] = {}
    uccisi_oggi: dict[str, int] = {}
    uccisi: list[dict] = []
    for inc in _incontri(p):
        e, key = inc["e"], inc["key"]
        oggi[key] = oggi.get(key, 0) + 1
        if not inc["ok"]:
            wipe.setdefault(key, []).append(e)
            wipe_oggi[key] = wipe_oggi.get(key, 0) + 1
            continue
        n_wipe = len(wipe.pop(key, []))
        uccisi_oggi[key] = uccisi_oggi.get(key, 0) + 1
        inc = dict(inc, n_uccisione=uccisi_oggi[key])
        uccisi.append(inc)
        fatti = {"boss": inc["nome"], "boss_id": key, "tentativi": n_wipe + 1}
        prima = _int(_dict(prec.get(f"{g}|{key}")).get("tentativi")) or 0
        totale = prima + oggi[key]
        if n_wipe:
            perche = f"{inc['nome']} abbattuto dopo {n_wipe} wipe ({n_wipe + 1} tentativi)"
            if prima > 0:
                perche += f", {totale}° tentativo in tutto"
        elif totale == 1:
            perche = f"{inc['nome']} abbattuto al primo tentativo registrato"
        elif not wipe_oggi.get(key):
            perche = f"{inc['nome']} abbattuto senza wipe oggi, al {totale}° tentativo in tutto"
        else:
            perche = f"{inc['nome']} abbattuto di nuovo senza altri wipe, al {totale}° tentativo in tutto"
        if prima > 0:
            fatti["tentativi_totali"] = totale
        size = _int(e.get("size"))
        if size:
            fatti["gruppo"] = size
        sc = _scontro_di(p, e)
        if sc:
            fatti["scontro"] = sc
        out.append(_cand("boss_ucciso", 50 + 10 * n_wipe, _int(e["t"]), _dove(e), g, fatti, perche,
                         _zona(e), _finestra(e)))
    for key, ws in wipe.items():  # boss mai abbattuti oggi: anche un solo wipe e' un momento
        if ws:
            e = ws[-1]
            nome = _str(e.get("name")) or key
            fatti = {"boss": nome, "boss_id": key, "wipe": len(ws)}
            size = _int(e.get("size"))
            if size:
                fatti["gruppo"] = size
            sc = _scontro_di(p, e)
            if sc:
                fatti["scontro"] = sc
            prima = _int(_dict(prec.get(f"{g}|{key}")).get("tentativi")) or 0
            perche = (f"{len(ws)} wipe su {nome} senza riuscire ad abbatterlo" if len(ws) > 1
                      else f"Un wipe su {nome}, che resta in piedi")
            if prima > 0:
                fatti["tentativi_totali"] = prima + oggi[key]
                perche += f" ({prima + oggi[key]} tentativi in tutto)"
            fin = (_finestra(ws[0])[0], _finestra(ws[-1])[1])
            punti = 40 if len(ws) >= 3 else 30 if len(ws) == 2 else 20
            out.append(_cand("wipe_ripetuti", punti, _int(e["t"]), _dove(e), g, fatti, perche, _zona(e), fin))
    # bottino
    verde_dato = False
    for e in _di_tipo(p, "loot"):
        q = _int(e.get("q"))
        if q == 2:  # verde: piccolo momento a parte, solo ai livelli bassi e uno al giorno
            if not verde_dato:  # consumato anche se questo verde viene scartato (livello alto o ignoto)
                verde_dato = True
                liv = _livello_a(p, _int(e["t"]))
                if liv is not None and liv < VERDE_MAX_LIVELLO:
                    item = _str(e.get("item")) or "oggetto senza nome"
                    out.append(_cand("drop", 8, _int(e["t"]), _dove(e), g,
                                     {"oggetto": item, "qualita": QUALITA[2]},
                                     f"{item} ({QUALITA[2]}) a livello {liv}", _zona(e)))
            continue
        if q is None or q < 3:
            continue
        boss, presunta = _boss_del_bottino(e, uccisi)
        punti = 90 if q >= 5 else 60 if q == 4 else 30 if boss else 0
        if not punti:
            continue
        item = _str(e.get("item")) or "oggetto senza nome"
        fatti = {"oggetto": item, "qualita": QUALITA.get(q, str(q))}
        src = _str(e.get("src"))
        fin = None
        if boss:
            fatti["boss"] = boss["nome"]
            fatti["boss_id"] = boss["key"]
            if presunta:
                fatti["fonte_presunta"] = True
            fin = _finestra(boss["e"])
            if q >= 4:
                prima = _int(_dict(insegui.get(f"{g}|{boss['key']}")).get("uccisioni")) or 0
                n = prima + boss["n_uccisione"]
                if n > 1:
                    fatti["uccisione_n"] = n
        elif src == "fishing":
            fatti["fonte"] = "pesca"
        elif src:
            fatti["fonte"] = src
        perche = f"{item} ({fatti['qualita']})"
        if boss:
            perche += f", probabilmente da {boss['nome']}" if presunta else f" da {boss['nome']}"
            if fatti.get("uccisione_n"):
                perche += f", arrivato alla {fatti['uccisione_n']}ª uccisione"
        elif src == "fishing":
            perche += " pescato dall'acqua"
        elif src:
            perche += f" da {src}"
        out.append(_cand("drop", punti, _int(e["t"]), _dove(e), g, fatti, perche, _zona(e), fin))
    return out


def _guaritori(ep: dict, char: str | None) -> list[str]:
    out = []
    for h in _lista(ep.get("healers")):
        h = _dict(h)
        nome, amount = _str(h.get("name")), _int(h.get("amount"))
        if nome and nome != char and (amount is None or amount > 0) and nome not in out:
            out.append(nome)
    return out


def _da_combattimenti(g: str, p: dict) -> list[dict]:
    out = []
    pesche = _di_tipo(p, "fishing")
    for ep, char in p["episodi"]:
        if ep.get("kind") != "combat":
            continue
        da, a = _int(ep.get("from")), _int(ep["to"])
        ev = _evento_a(p, a, "combat")
        minhp = _int(ep.get("minHp"))
        if minhp is None and ev is not None and ev.get("k") == "combat":
            minhp = _int(ev.get("minHp"))
        if minhp is None or _morto_dopo(p, a):
            continue
        luogo = ev or {}
        nemici = _int(ep.get("enemyCount")) or 0
        nomi = _nomi_conta(ep.get("enemies"))
        cure = _guaritori(ep, char)
        fin = (da if da is not None else a, a)
        if nemici >= 4 and minhp <= 20:
            fatti = {"nemici": nemici, "vita_minima": minhp, "pesca": False}
            if nomi:
                fatti["nemici_nomi"] = nomi
            inizio = fin[0]
            for f in pesche:
                fine = _int(f.get("to"))
                fine = fine if fine is not None else _int(f["t"])
                if inizio - PESCA_S <= fine <= inizio:
                    fatti["pesca"] = True
                    catture = [c for c in _lista(f.get("catches")) if _str(c)]
                    if catture:
                        fatti["catture"] = catture[:5]
            if cure:
                fatti["guaritori"] = cure
            perche = f"Fuga da {nemici} nemici"
            if nomi:
                perche += f" ({', '.join(nomi[:2])})"
            perche += f" con la vita al {minhp}%"
            if fatti["pesca"]:
                perche += ", subito dopo aver pescato"
            out.append(_cand("fuga", 55 + (15 if fatti["pesca"] else 0), a, _dove(luogo), g, fatti,
                             perche, _zona(luogo), fin))
        elif minhp <= 10 and cure:  # una fuga tiene gia' i guaritori
            fatti = {"vita_minima": minhp, "guaritori": cure}
            if nemici:
                fatti["nemici"] = nemici
            if nomi:
                fatti["nemici_nomi"] = nomi
            perche = f"Salvato con la vita al {minhp}% dalle cure di {', '.join(cure[:3])}"
            out.append(_cand("salvataggio", 45, a, _dove(luogo), g, fatti, perche, _zona(luogo), fin))
    return out


def _episodio_morte(p: dict, t: int, usati: set) -> dict | None:
    for i, (ep, _) in enumerate(p["episodi"]):
        if i not in usati and ep.get("kind") == "death" and abs(_int(ep["to"]) - t) <= 1:
            usati.add(i)
            return ep
    return None


def _da_morti(g: str, p: dict) -> list[dict]:
    out = []
    usati: set = set()
    per_zona: dict[str, list[tuple[dict, dict]]] = {}
    for e in _di_tipo(p, "death"):
        t = _int(e["t"])
        ep = _episodio_morte(p, t, usati) or {}
        amb = {_str(_dict(x).get("name")) for x in _lista(ep.get("environmental"))}
        causa = ("annegamento" if e.get("breath") is True or "Drowning" in amb
                 else "caduta" if "Falling" in amb else None)
        killer = _dict(ep.get("killedBy"))
        chi_uccide = _str(killer.get("who"))
        if causa:
            fatti = {"causa": causa}
            perche = "Morto annegato" if causa == "annegamento" else "Morto per una caduta"
            out.append(_cand("morte", 40, t, _dove(e), g, fatti, perche, _zona(e)))
            continue
        per_zona.setdefault(_zona(e) or "", []).append((e, {"uccisore": chi_uccide} if chi_uccide else {}))
    for zona, morti in per_zona.items():
        if len(morti) >= 3:
            e = morti[0][0]
            uccisori = []
            for _, f in morti:
                if f.get("uccisore") and f["uccisore"] not in uccisori:
                    uccisori.append(f["uccisore"])
            fatti = {"morti": len(morti)}
            if uccisori:
                fatti["uccisori"] = uccisori[:4]
            perche = f"{len(morti)} morti a {_dove(e)} nella stessa giornata"
            if uccisori:
                perche += f" (per mano di {', '.join(uccisori[:2])})"
            fin = (_int(e["t"]), _int(morti[-1][0]["t"]))
            out.append(_cand("morte", 35, _int(e["t"]), _dove(e), g, fatti, perche, zona or None, fin))
        else:
            for e, f in morti:
                perche = f"Caduto per mano di {f['uccisore']}" if f.get("uccisore") else "Una morte in battaglia"
                out.append(_cand("morte", 10, _int(e["t"]), _dove(e), g, dict(f), perche, zona or None))
    return out


def _da_eventi_semplici(g: str, p: dict) -> list[dict]:
    out = []
    bassi = []
    for e in p["eventi"]:
        k, t = e.get("k"), _int(e["t"])
        if k == "level":
            lv = _int(e.get("level"))
            if lv is not None and 0 < lv < LIVELLO_BASSO:
                bassi.append((e, lv))
            if lv is not None and lv > 0 and (lv == 60 or lv % 10 == 0):
                perche = "Raggiunto il livello 60, il massimo!" if lv == 60 else f"Raggiunto il livello {lv}"
                out.append(_cand("livello", 70 if lv == 60 else 20, t, _dove(e), g, {"livello": lv},
                                 perche, _zona(e)))
        elif k == "zone" and e.get("first") is True:
            out.append(_cand("prima_visita", 5, t, _dove(e), g, {}, f"Prima volta a {_dove(e)}", _zona(e)))
        elif k == "spend":
            amount = _int(e.get("amount"))
            if amount is not None and amount >= ORO_FOLLE:
                oro = amount // 10000
                fatti = {"oro": oro}
                dove_spesa = {"merchant": "dal mercante", "auction": "all'asta", "trainer": "dall'addestratore"}
                w = _str(e.get("where"))
                if w:
                    fatti["dove_spesa"] = w
                perche = f"Spesi {oro} oro in un colpo solo" + (f" {dove_spesa[w]}" if w in dove_spesa else "")
                out.append(_cand("spesa", 25, t, _dove(e), g, fatti, perche, _zona(e)))
        elif k == "quest" and e.get("action") == "abandon":
            titolo = _str(e.get("title"))
            fatti = {"missione": titolo} if titolo else {}
            perche = f"Missione «{titolo}» abbandonata" if titolo else "Una missione abbandonata"
            out.append(_cand("missione_abbandonata", 10, t, _dove(e), g, fatti, perche, _zona(e)))
    if bassi:
        ultimo, a = bassi[-1]
        da = bassi[0][1] - 1
        out.append(_cand("livelli", 15, _int(ultimo["t"]), _dove(ultimo), g, {"da": da, "a": a},
                         f"Saliti dal livello {da} al {a}", _zona(ultimo)))
    return out


def _da_cavalcature(g: str, p: dict) -> list[dict]:
    """Una nuova cavalcatura: l'oggetto (blu o meglio, dal nome), con le missioni e le spese per cavalcare
    vicine. Quelle missioni, la spesa e il bottino non diventano altri momenti: `_assorbe` li elenca."""
    out = []
    usati: set = set()
    for e in _di_tipo(p, "loot"):
        q, t, item = _int(e.get("q")), _int(e["t"]), _str(e.get("item"))
        if q is None or q < 3 or not item or MONTURA.search(item.strip()) is None:
            continue
        fatti: dict = {"cavalcatura": item, "qualita": QUALITA.get(q, str(q))}
        assorbe = {("drop", t)}
        missioni = []
        oro = 0
        da_spesa = None
        for x in p["eventi"]:
            tx = _int(x.get("t"))
            if tx is None or not (t - CAVALCATURA_PRIMA_S <= tx <= t + CAVALCATURA_DOPO_S) or id(x) in usati:
                continue
            if x.get("k") == "quest" and x.get("action") == "done":
                testo = " ".join(s for s in (_str(x.get("title")), _str(x.get("obj"))) if s)
                if CAVALCARE.search(testo):
                    usati.add(id(x))
                    assorbe.add(("missione", tx))
                    if _str(x.get("title")):
                        missioni.append(x["title"])
                    for chiave, campo in (("trama", "desc"), ("consegna", "fine")):
                        if _str(x.get(campo)):  # l'ultima missione con un testo: quella della scelta
                            fatti[chiave] = x[campo]
            elif x.get("k") == "spend" and tx <= t and _str(x.get("where")) in ("trainer", "merchant"):
                amount = _int(x.get("amount"))
                if amount and amount > 0:
                    usati.add(id(x))
                    assorbe.add(("spesa", tx))
                    oro += amount
                    da_spesa = da_spesa or _str(x.get("where"))
        if missioni:
            fatti["missioni"] = missioni
        if oro >= 10000:
            fatti["oro"] = oro // 10000
        liv = _livello_a(p, t)
        if liv is not None:
            fatti["livello"] = liv
        perche = f"Nuova cavalcatura: {item} ({fatti['qualita']})"
        if "oro" in fatti:
            perche += (f", dopo {fatti['oro']} oro spesi per imparare a cavalcare" if da_spesa == "trainer"
                       else f", pagata {fatti['oro']} oro")
        c = _cand("cavalcatura", CAVALCATURA_PUNTI, t, _dove(e), g, fatti, perche, _zona(e))
        c["_assorbe"] = assorbe
        out.append(c)
    return out


def _da_imprese(g: str, p: dict) -> list[dict]:
    """Tutte le ali di un complesso (Scarlet Monastery, Dire Maul) chiuse nella stessa giornata. I boss di
    quel complesso abbattuti oggi finiscono dentro l'impresa e non tornano come momenti a parte."""
    out = []
    uccisi = [inc for inc in _incontri(p) if inc["ok"]]
    for inst, ali in COMPLESSI.items():
        qui = [inc for inc in uccisi if _str(inc["e"].get("inst")) == inst]
        finali = {nome.lower(): ala for ala, nome in ali.items()}
        chiuse: dict[str, int] = {}
        for inc in qui:
            ala = finali.get(inc["nome"].lower())
            if ala and ala not in chiuse:
                chiuse[ala] = _int(inc["e"]["t"])
        if len(chiuse) < len(ali):
            continue
        boss = []
        for inc in qui:
            if inc["nome"] not in boss:
                boss.append(inc["nome"])
        da = min(_finestra(inc["e"])[0] for inc in qui)
        a = max(_int(inc["e"]["t"]) for inc in qui)
        ultimo = max(qui, key=lambda inc: _int(inc["e"]["t"]))["e"]
        minuti = max(1, (a - da) // 60)
        ore = minuti // 60
        durata = f"{minuti} minuti" if not ore else (f"{ore} ora" if ore == 1 else f"{ore} ore") + (
            f" e {minuti % 60} minuti" if minuti % 60 else "")
        # compagni e gruppo prima dei boss: la riga dei Fatti si taglia a 300 caratteri
        fatti: dict = {"complesso": inst, "ali": [k for k, _ in sorted(chiuse.items(), key=lambda x: x[1])],
                       "durata": durata}
        size = _int(ultimo.get("size"))
        if size:
            fatti["gruppo"] = size
        compagni = []
        for e in _di_tipo(p, "group"):
            if _int(e.get("t")) <= a:
                compagni = [n.split("-", 1)[0] for n in (_str(x) for x in _lista(e.get("members"))) if n]
        if compagni:
            fatti["compagni"] = compagni
        fatti["boss"] = boss
        sc = _scontro_di(p, ultimo)
        if sc:
            fatti["scontro_finale"] = dict(sc, boss=_str(ultimo.get("name")))
        perche = (f"TUTTE e {len(ali)} le ali di {inst} ({', '.join(fatti['ali'])}) completate in una sola "
                  f"giornata, {len(boss)} boss abbattuti in {fatti['durata']}")
        c = _cand("impresa", IMPRESA_PUNTI, a, inst, g, fatti, perche, inst, (da, a))
        c["_assorbe"] = {("boss_ucciso", _int(inc["e"]["t"])) for inc in qui}
        out.append(c)
    return out


def _conta_uccisioni(episodi: list[dict], tieni) -> list[dict]:
    """Uccisioni sommate per nome (solo i nomi per cui `tieni(nome)`), le 3 piu' numerose."""
    conta: dict[str, int] = {}
    for ep in episodi:
        for k in _lista(ep.get("kills")):
            k = _dict(k)
            nome, n = _str(k.get("name")), _int(k.get("n"))
            if nome and n and n > 0 and tieni(nome):
                conta[nome] = conta.get(nome, 0) + n
    return [{"nome": nome, "n": n} for nome, n in sorted(conta.items(), key=lambda x: (-x[1], x[0]))][:3]


def _uccisioni_obiettivi(episodi: list[dict], testo: str, usate: dict) -> list[dict]:
    """Uccisioni citate negli obiettivi, senza quelle gia' date a una missione precedente.

    `usate` conta per (episodio, nome) le uccisioni gia' assegnate e viene aggiornato."""
    conta: dict[str, int] = {}
    for ep in episodi:
        for k in _lista(ep.get("kills")):
            k = _dict(k)
            nome, n = _str(k.get("name")), _int(k.get("n"))
            if not nome or not n or n <= 0:
                continue
            if re.search(rf"\b{re.escape(nome.lower())}s?\b", testo) is None:
                continue
            chiave = (id(ep), nome)
            libere = n - usate.get(chiave, 0)
            if libere > 0:
                usate[chiave] = n
                conta[nome] = conta.get(nome, 0) + libere
    return [{"nome": nome, "n": n} for nome, n in sorted(conta.items(), key=lambda x: (-x[1], x[0]))][:3]


def _da_missioni(g: str, p: dict) -> list[dict]:
    out = []
    prec = None  # consegna precedente: limita solo i nemici presunti
    usate: dict = {}  # uccisioni gia' date a una missione con obiettivi: contano per una sola
    combattimenti = [ep for ep, _ in p["episodi"] if ep.get("kind") == "combat"]
    for e in _di_tipo(p, "quest"):
        if e.get("action") != "done":
            continue
        t = _int(e["t"])
        finestra = [ep for ep in combattimenti if t - MISSIONE_S < _int(ep["to"]) <= t]
        da_ripiego = t - MISSIONE_S if prec is None else max(t - MISSIONE_S, prec)
        prec = t
        titolo = _str(e.get("title"))
        dove = _dove(e)
        noto = dove != "luogo sconosciuto"
        fatti: dict = {"missione": titolo} if titolo else {}
        xp = _int(e.get("xp"))
        if xp is not None:
            fatti["xp"] = xp
        obj = _str(e.get("obj"))
        nemici = []
        if obj:
            nemici = _uccisioni_obiettivi(finestra, obj.lower(), usate)
        if nemici:
            fatti["nemici"] = nemici
        elif noto:  # senza luogo non si indovinano i nemici
            vicini = [ep for ep in finestra if _int(ep["to"]) > max(t - MISSIONE_RIPIEGO_S, da_ripiego)
                      and _dove(_evento_a(p, _int(ep["to"]), "combat") or {}) == dove]
            nemici = _conta_uccisioni(vicini, lambda n: True)
            if nemici:
                fatti["nemici"] = nemici
                fatti["nemici_presunti"] = True
        for chiave, campo in (("trama", "desc"), ("obiettivi", "obj"), ("consegna", "fine")):
            v = _str(e.get(campo))
            if v:
                fatti[chiave] = v
        perche = f"Missione «{titolo}» completata" if titolo else "Una missione completata"
        if noto:
            perche += f" a {dove}"
        out.append(_cand("missione", 20 if _str(e.get("desc")) else 12, t, dove, g, fatti, perche, _zona(e)))
    return out


def _chiave_missione(titolo) -> str | None:
    t = _str(titolo)
    return t.strip().lower() if t and t.strip() else None


def _segna_gia_viste(cand: list[dict], viste: dict) -> None:
    """Missioni gia' completate in un giorno passato: `gia_vista` (chi l'aveva fatta) e meno punti."""
    for c in cand:
        if c["tipo"] != "missione":
            continue
        v = _dict(viste.get(_chiave_missione(c["fatti"].get("missione")) or ""))
        chi = [n for n in (_str(x) for x in _lista(v.get("chi"))) if n]
        if chi:
            c["fatti"]["gia_vista"] = ", ".join(chi[:3])
            c["punti"] = max(1, c["punti"] - GIA_VISTA_MENO)


def _limita_missioni(cand: list[dict]) -> list[dict]:
    """Al massimo MAX_MISSIONI missioni per giocatore, dopo l'unione: una di gruppo conta per ognuno.

    In ordine (punti, xp, quando) una missione resta solo se nessuno dei suoi giocatori e' gia' al limite."""
    mis = [c for c in cand if c["tipo"] == "missione"]
    ordine = lambda c: (-c["punti"], -(_int(c["fatti"].get("xp")) or 0), c["quando"])
    tenute: set[int] = set()
    per_g: dict[str, int] = {}
    for c in sorted(mis, key=ordine):
        if all(per_g.get(n, 0) < MAX_MISSIONI for n in c["chi"]):
            tenute.add(id(c))
            for n in c["chi"]:
                per_g[n] = per_g.get(n, 0) + 1
    return [c for c in cand if c["tipo"] != "missione" or id(c) in tenute]


def _duelli(cron: dict[str, dict]) -> list[dict]:
    per_char = {}
    for g, p in cron.items():
        for c in sorted(p["char"]):
            per_char.setdefault(_nome_base(c), g)
    out = []
    for g, p in cron.items():
        for e in _di_tipo(p, "duel"):
            try:
                v, s = per_char.get(_nome_base(e.get("winner"))), per_char.get(_nome_base(e.get("loser")))
                if not v or not s or v == s:
                    continue
                t = _int(e["t"])
                if any(set(d["chi"]) == {v, s} and abs(d["quando"] - t) <= 60 for d in out):
                    continue
                fatti = {"vincitore": v, "sconfitto": s}
                how = _str(e.get("how"))
                if how:
                    fatti["come"] = how
                perche = f"Duello tra membri: {v} batte {s}" + (" (l'avversario si ritira)" if how == "retreat" else "")
                c = _cand("duello", 30, t, _dove(e), v, fatti, perche, _zona(e))
                c["chi"] = sorted({v, s})
                out.append(c)
            except SALTA:
                continue
    return out


# --- unione degli episodi condivisi -----------------------------------------

def _legame(gruppo: list[dict], c: dict, cron: dict) -> str | None:
    """Come `c` si unisce al gruppo: "gruppo", "stessa_zona" o None (non si unisce)."""
    if gruppo[0]["tipo"] != c["tipo"] or c["tipo"] == "duello":
        return None
    if set(c["chi"]) & {n for x in gruppo for n in x["chi"]}:
        return None
    if c["tipo"] == "missione":
        return _legame_missione(gruppo, c, cron)
    for x in gruppo:
        rel = _insieme(cron[x["_g"]], x["quando"], cron[c["_g"]], c["quando"])
        vicini = abs(x["quando"] - c["quando"]) <= UNIONE_S
        bx, bc = x["fatti"].get("boss_id"), c["fatti"].get("boss_id")
        if bx is not None or bc is not None:
            if bx != bc:
                continue  # boss diversi (o boss e non boss): mai uniti
            sovrapposti = x["_fin"][0] <= c["_fin"][1] and c["_fin"][0] <= x["_fin"][1]
            if not (sovrapposti or vicini):
                continue
            if rel == "gruppo":
                return "gruppo"
            if rel == "nodati" and x["_zona"] and x["_zona"] == c["_zona"]:
                return "stessa_zona"
            continue
        if not vicini:
            continue
        if rel == "gruppo":
            return "gruppo"
        if rel == "nodati" and x["_zona"] and x["_zona"] == c["_zona"]:
            return "stessa_zona"
    return None


def _rel_missione(x: dict, c: dict, cron: dict) -> str:
    rel = _insieme(cron[x["_g"]], x["quando"], cron[c["_g"]], c["quando"])
    if abs(x["quando"] - c["quando"]) <= UNIONE_S:
        if rel == "gruppo":
            return "gruppo"
        if rel == "nodati" and x["_zona"] and x["_zona"] == c["_zona"]:
            return "stessa_zona"
    return "separati"


def _legame_missione(gruppo: list[dict], c: dict, cron: dict) -> str | None:
    """Stessa missione (titolo senza maiuscole) nella stessa giornata: un solo momento anche a ore diverse.

    Relazione migliore con uno qualsiasi dei membri: gruppo, poi stessa_zona, poi separati."""
    k = _chiave_missione(c["fatti"].get("missione"))
    simili = [x for x in gruppo if k and _chiave_missione(x["fatti"].get("missione")) == k]
    if not simili:
        return None  # missioni diverse (o senza titolo): mai unite
    rel = {_rel_missione(x, c, cron) for x in simili}
    return next(r for r in ("gruppo", "stessa_zona", "separati") if r in rel)


def _gruppi_veri(gr: list[dict], cron: dict) -> list[list[str]]:
    """Chi ha completato la missione davvero insieme (stesso gruppo, entro UNIONE_S): insiemi di 2+ nomi."""
    radice = list(range(len(gr)))

    def trova(i):
        while radice[i] != i:
            i = radice[i]
        return i
    for i in range(len(gr)):
        for j in range(i + 1, len(gr)):
            if _rel_missione(gr[i], gr[j], cron) == "gruppo":
                radice[trova(i)] = trova(j)
    comp: dict[int, set] = {}
    for i, x in enumerate(gr):
        comp.setdefault(trova(i), set()).update(x["chi"])
    return sorted(sorted(v) for v in comp.values() if len(v) > 1)


def _per_giocatore(gr: list[dict]) -> dict:
    """Fatti per giocatore: i numeri e cio' che cambia tra uno e l'altro."""
    chiavi = sorted({k for x in gr for k in x["fatti"] if k != "boss_id"})
    diverse = {k for k in chiavi
               if len({json.dumps(x["fatti"].get(k), sort_keys=True, default=str) for x in gr}) > 1}
    out = {}
    for x in gr:
        f = {k: v for k, v in x["fatti"].items() if k in chiavi
             and (k in diverse or (isinstance(v, int) and not isinstance(v, bool)))}
        if f:
            out[", ".join(x["chi"])] = f
    return dict(sorted(out.items()))


def _unisci(cand: list[dict], cron: dict) -> list[dict]:
    gruppi: list[tuple[list[dict], list[str]]] = []
    ordine = lambda c: (c["quando"], c["tipo"], c["chi"], -c["punti"], c["perche"],
                        json.dumps(c["fatti"], sort_keys=True, default=str))
    for c in sorted(cand, key=ordine):
        for gr, legami in gruppi:
            rel = _legame(gr, c, cron)
            if rel:
                gr.append(c)
                legami.append(rel)
                break
        else:
            gruppi.append(([c], []))
    out = []
    for gr, legami in gruppi:
        base = min(gr, key=lambda x: (-x["punti"],) + ordine(x))
        chi = sorted({n for x in gr for n in x["chi"]})
        fatti = dict(base["fatti"])
        perche = base["perche"]
        if len(gr) > 1:
            if all(r == "gruppo" for r in legami):
                fatti["insieme"] = "gruppo"
            elif "separati" in legami:
                fatti["insieme"] = "separati"
                veri = _gruppi_veri(gr, cron) if base["tipo"] == "missione" else []
                if veri:
                    fatti["insieme_gruppi"] = veri
            else:
                fatti["insieme"] = "stessa_zona"
            pg = _per_giocatore(gr)
            if pg:
                fatti["per_giocatore"] = pg
            if base["tipo"] == "morte" and all(_int(x["fatti"].get("morti")) for x in gr):
                fatti["morti"] = sum(x["fatti"]["morti"] for x in gr)
                conti = ", ".join(str(x["chi"][0]) + " " + str(x["fatti"]["morti"])
                                  for x in sorted(gr, key=lambda y: y["chi"]))
                perche = f"{fatti['morti']} morti a {base['dove']} tra {', '.join(chi)} ({conti})"
        out.append({"tipo": base["tipo"], "punti": max(x["punti"] for x in gr) + 10 * (len(chi) - len(base["chi"])),
                    "quando": min(x["quando"] for x in gr), "dove": base["dove"], "chi": chi,
                    "fatti": fatti, "perche": perche})
    return out


# --- interfaccia ---------------------------------------------------------------

def candidati(sessioni: list[dict], contatori: dict) -> list[dict]:
    """Momenti candidati della giornata, ordinati per punti (poi quando, tipo, ...)."""
    cont = _dict(contatori)
    cron = _cronologia(sessioni)
    grezzi: list[dict] = []
    for g, p in cron.items():
        for fonte in (lambda: _da_boss(g, p, cont), lambda: _da_combattimenti(g, p),
                      lambda: _da_morti(g, p), lambda: _da_eventi_semplici(g, p),
                      lambda: _da_missioni(g, p), lambda: _da_cavalcature(g, p),
                      lambda: _da_imprese(g, p)):
            try:
                grezzi.extend(fonte())
            except SALTA:
                continue  # fonte malformata: si salta
    # missioni, spese e bottino gia' raccontati dentro una cavalcatura non tornano come momenti a parte
    assorbiti = {(c["_g"], tipo, t) for c in grezzi for tipo, t in c.pop("_assorbe", ())}
    grezzi = [c for c in grezzi if (c["_g"], c["tipo"], c["quando"]) not in assorbiti]
    try:
        grezzi.extend(_duelli(cron))
    except SALTA:
        pass
    _segna_gia_viste(grezzi, _dict(cont.get("missioni")))
    out = _limita_missioni(_unisci(grezzi, cron))
    out.sort(key=lambda c: (-c["punti"], c["quando"], c["tipo"], c["chi"], c["dove"], c["perche"],
                            json.dumps(c["fatti"], sort_keys=True, default=str)))
    return out


def _ricorda_missioni(out: dict, sessioni) -> None:
    """missioni["titolo minuscolo"] = {titolo, chi}: chi l'ha completata per primo (al massimo 3 nomi).

    Si tengono le MAX_MISSIONI_RICORDATE piu' recenti: le piu' vecchie si dimenticano."""
    viste = {k: v for k, v in _dict(out.get("missioni")).items() if isinstance(k, str) and isinstance(v, dict)}
    for g, p in _cronologia(sessioni).items():
        try:
            for e in _di_tipo(p, "quest"):
                k = _chiave_missione(e.get("title")) if e.get("action") == "done" else None
                if not k:
                    continue
                v = viste.get(k)
                if v is None:
                    viste[k] = {"titolo": _str(e.get("title")).strip(), "chi": [g]}
                elif g not in _lista(v.get("chi")) and len(_lista(v.get("chi"))) < 3:
                    v["chi"] = _lista(v.get("chi")) + [g]
        except SALTA:
            continue
    out["missioni"] = dict(list(viste.items())[-MAX_MISSIONI_RICORDATE:])


def aggiorna_contatori(contatori: dict, sessioni) -> dict:
    """Nuovi contatori (puri, serializzabili in JSON) con i tentativi della giornata.

    boss["giocatore|boss"] = {nome, tentativi, uccisioni, epico?};
    inseguiti["giocatore|boss"] = {nome, uccisioni}: boss uccisi senza che il drop epico sia arrivato.
    """
    out = copy.deepcopy(_dict(contatori))
    _ricorda_missioni(out, sessioni)
    boss = out["boss"] = _dict(out.get("boss"))
    insegui = out["inseguiti"] = _dict(out.get("inseguiti"))
    for g, p in _cronologia(sessioni).items():
        try:
            uccisi = []
            for inc in _incontri(p):
                k = f"{g}|{inc['key']}"
                b = boss[k] = _dict(boss.get(k))
                b["nome"] = inc["nome"]
                b["tentativi"] = (_int(b.get("tentativi")) or 0) + 1
                if inc["ok"]:
                    b["uccisioni"] = (_int(b.get("uccisioni")) or 0) + 1
                    uccisi.append(inc)
                else:
                    b.setdefault("uccisioni", 0)
            epici = {}
            for e in _di_tipo(p, "loot"):
                q = _int(e.get("q"))
                if q is not None and q >= 4:
                    u, _ = _boss_del_bottino(e, uccisi)
                    if u is not None:
                        epici.setdefault(id(u), _str(e.get("item")) or "oggetto senza nome")
            for u in uccisi:
                k = f"{g}|{u['key']}"
                if id(u) in epici:
                    boss[k]["epico"] = epici[id(u)]
                    insegui.pop(k, None)
                elif "epico" not in boss[k]:
                    i = insegui[k] = _dict(insegui.get(k))
                    i["nome"] = u["nome"]
                    i["uccisioni"] = (_int(i.get("uccisioni")) or 0) + 1
        except SALTA:
            continue
    return out


def _ora(t: int, fuso: str) -> str:
    try:
        return datetime.fromtimestamp(t, ZoneInfo(fuso)).strftime("%H:%M")
    except (OverflowError, OSError, ValueError):
        return "?"


def _valore(v) -> str:
    if isinstance(v, bool):
        return "sì" if v else "no"
    if isinstance(v, list):
        return ", ".join(_valore(x) for x in v)
    if isinstance(v, dict):
        return "; ".join(f"{pulito(k, 40)} {_valore(x)}" for k, x in v.items())
    return pulito(v)


def _nemici_testo(nemici: list) -> str:
    """[{nome, n}] -> "Nome x3, Altro x1"."""
    out = []
    for x in nemici:
        x = _dict(x)
        nome, n = _str(x.get("nome")), _int(x.get("n"))
        if nome:
            out.append(f"{pulito(nome)} x{n}" if n is not None else pulito(nome))
    return ", ".join(out)


def _riga_fatti(fatti: dict) -> str:
    parti = []
    if "in_ritardo" in fatti:  # sempre per primo: il taglio a 300 caratteri non lo perde
        parti.append(f"in ritardo: {_valore(fatti['in_ritardo'])}")
    for k, v in fatti.items():
        if k in ("boss_id", "altri", "insieme", "insieme_gruppi", "per_giocatore", "in_ritardo", "trama", "obiettivi", "consegna",
                 "nemici_presunti", "scontro", "scontro_finale"):
            continue
        if k == "nemici" and isinstance(v, list):
            presunti = fatti.get("nemici_presunti") is True
            parti.append(f"{'nemici (presunti, dai combattimenti vicini)' if presunti else 'nemici'}: "
                         f"{_nemici_testo(v)}")
            continue
        parti.append(f"{pulito(str(k).replace('_', ' '), 40)}: {_valore(v)}")
    s = "; ".join(parti)
    return s if len(s) <= 300 else s[:297] + "..."


ETICHETTE_SCONTRO = (("boss", "contro"), ("durata_secondi", "durata in secondi"),
                     ("colpi_di_grazia", "colpi di grazia"), ("colpi_piu_forti", "colpi piu' forti"),
                     ("critici", "critici messi a segno"), ("colpo_nemico_piu_forte", "colpo nemico piu' forte"),
                     ("abilita_nemiche", "abilita' dei nemici (volte)"), ("alleati_caduti", "alleati caduti"))


def _riga_scontro(sc: dict) -> str:
    parti = []
    for k, etichetta in ETICHETTE_SCONTRO:
        if k in sc:
            v = sc[k]
            parti.append(f"{etichetta}: {' / '.join(_valore(x) for x in v) if isinstance(v, list) else _valore(v)}")
    s = " | ".join(parti)
    return s if len(s) <= 1500 else s[:1497] + "..."


def _come_lista(v) -> list:
    if v is None:
        return []
    if isinstance(v, str):
        return [v]
    return list(v)


def _nomi(giocatori) -> str:
    if isinstance(giocatori, dict):
        nomi = [f"{pulito(k)} ({pulito(v, 200)})" if v else pulito(k) for k, v in giocatori.items()]
    else:
        nomi = [pulito(x) for x in _come_lista(giocatori)]
    return ", ".join(nomi)


def riassunto_md(giorno: str, candidati, avvisi, giocatori, fuso: str = "Europe/Rome",
                 in_ritardo=None) -> str:
    """Riassunto compatto della giornata per Claude: giocatori, candidati numerati, avvisi.

    `in_ritardo`: giocatori delle sessioni arrivate tardi (di giornate passate), elencati a parte.
    """
    # ogni testo dai pacchetti passa da `pulito`: una riga, corto, mai un'intestazione
    righe = [f"# Giornata di gioco {giorno}", "",
             f"Giocatori: {_nomi(giocatori) or 'nessuno'}"]
    if in_ritardo:
        righe.append(f"Giocatori in ritardo (notizie di giornate passate, non di oggi): {_nomi(in_ritardo)}")
    righe.append("")
    cand = [c for c in _come_lista(candidati) if isinstance(c, dict)]
    righe.append(f"## Momenti candidati ({len(cand)})")
    righe.append("")
    if not cand:
        righe.append("Nessun momento notevole.")
    for i, c in enumerate(cand[:MAX_RIASSUNTO], 1):
        tipo = f"**{NOMI_TIPO.get(c.get('tipo')) or pulito(c.get('tipo'), 40)}**"
        if c.get("tipo") in SPIEGA_TIPO:
            tipo += f" ({SPIEGA_TIPO[c['tipo']]})"
        chi = ", ".join(pulito(x) for x in _lista(c.get("chi")))
        quando = _int(c.get("quando"))
        ora = _ora(quando, fuso) if quando is not None else "?"
        righe.append(f"{i}. {tipo} ({_int(c.get('punti'))} punti) — {ora}, {pulito(c.get('dove'))} — {chi}")
        righe.append(f"   {pulito(c.get('perche'), 300)}")
        fatti = _dict(c.get("fatti"))
        rf = _riga_fatti(fatti)
        if rf:
            righe.append(f"   Fatti: {rf}")
        for chiave, etichetta, limite in TESTI_MISSIONE:
            if fatti.get(chiave):
                righe.append(f"   {etichetta}: {pulito(fatti[chiave], limite)}")
        for chiave, etichetta in (("scontro_finale", "Scontro finale"), ("scontro", "Scontro")):
            sc = _dict(fatti.get(chiave))
            if sc:
                righe.append(f"   {etichetta}: {_riga_scontro(sc)}")
        ins = fatti.get("insieme")
        if ins in INSIEME:
            riga = f"   Insieme: {INSIEME[ins]}"
            veri = [" e ".join(pulito(n) for n in _lista(v)) for v in _lista(fatti.get("insieme_gruppi"))]
            if ins == "separati" and veri:
                riga += f"; erano davvero insieme, nello stesso gruppo, solo: {'; '.join(veri)}"
            righe.append(riga[:400])
        pg = _dict(fatti.get("per_giocatore"))
        if pg:
            parti = [f"{pulito(n)} ({_riga_fatti(_dict(f))})" for n, f in list(pg.items())[:5]]
            righe.append(f"   Per giocatore: {'; '.join(parti)}"[:400])
    if len(cand) > MAX_RIASSUNTO:
        righe.append(f"… e altri {len(cand) - MAX_RIASSUNTO} candidati minori omessi.")
    righe += ["", "## Avvisi", ""]
    avv = [pulito(a, 200) for a in _come_lista(avvisi)]
    righe += [f"- {a}" for a in avv] if avv else ["Nessun avviso."]
    return "\n".join(righe) + "\n"
