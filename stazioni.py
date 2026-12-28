"""
Stazione ferroviaria più vicina a un lotto, da un elenco OpenStreetMap salvato
nel repo (data/stazioni_ferroviarie.json).

Perché: la posizione vale 20 punti di score, ma la distanza dalla stazione la
dava solo l'LLM leggendo la perizia, e la perizia quasi mai la riporta (13
lotti su 149 a dicembre 2026): per tutti gli altri valeva il punteggio neutro.
Per le case in Lombardia (pendolarismo su Trenord/Ferrovie Nord) è
un'informazione che pesa davvero, e le coordinate dei lotti le abbiamo già.

L'elenco è statico (le stazioni non cambiano da una settimana all'altra), quindi
nel run non c'è nessuna chiamata esterna. Per rigenerarlo:

    python stazioni.py --aggiorna

La distanza è in linea d'aria: a piedi è un po' di più. Se il geocoding è
ripiegato sul centro del comune l'errore è di qualche centinaio di metri, che
sulle fasce dello scorer (0,5 / 1 / 2 / 5 km) sposta al più una fascia.
"""
from __future__ import annotations

import json
import math
import sys
from functools import lru_cache
from pathlib import Path
from typing import Optional

FILE_STAZIONI = Path(__file__).parent / "data" / "stazioni_ferroviarie.json"

# Regioni scaricate: ISO 3166-2 (25 = Lombardia, 21 = Piemonte, per i comuni
# vicini al Ticino). Serve solo dove la stazione entra nello score (città).
REGIONI_ISO = ("25", "21")

# Su OSM sono railway=station anche metro, tram e funicolari: non sono treni.
_NON_TRENO = {"subway", "light_rail", "funicular", "monorail", "miniature", "tram"}

OVERPASS = "https://overpass-api.de/api/interpreter"


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def filtra_elementi_osm(elementi: list) -> list:
    """Nodi Overpass → [{nome, lat, lng}] solo per stazioni e fermate di treni."""
    stazioni = []
    for e in elementi:
        tag = e.get("tags") or {}
        if tag.get("railway") not in ("station", "halt"):
            continue
        if tag.get("station") in _NON_TRENO or tag.get("usage") == "tourism":
            continue
        if tag.get("disused") == "yes" or tag.get("abandoned") == "yes":
            continue
        nome = tag.get("name")
        if not nome or "lat" not in e or "lon" not in e:
            continue
        stazioni.append({"nome": nome, "lat": round(e["lat"], 6), "lng": round(e["lon"], 6)})
    stazioni.sort(key=lambda s: s["nome"])
    return stazioni


@lru_cache(maxsize=1)
def carica_stazioni() -> tuple:
    if not FILE_STAZIONI.exists():
        return ()
    with open(FILE_STAZIONI, encoding="utf-8") as f:
        return tuple(json.load(f)["stazioni"])


def stazione_vicina(lat: Optional[float], lng: Optional[float],
                    stazioni: Optional[tuple] = None) -> Optional[dict]:
    """{nome, km} della stazione più vicina, o None senza coordinate/elenco."""
    try:
        lat, lng = float(lat), float(lng)
    except (TypeError, ValueError):
        return None
    stazioni = carica_stazioni() if stazioni is None else stazioni
    migliore = None
    for s in stazioni:
        km = _haversine_km(lat, lng, s["lat"], s["lng"])
        if migliore is None or km < migliore["km"]:
            migliore = {"nome": s["nome"], "km": km}
    if migliore:
        migliore["km"] = round(migliore["km"], 2)
    return migliore


def aggiorna_file_stazioni() -> int:
    """Riscarica l'elenco da Overpass (OpenStreetMap). Uso manuale, non nel run."""
    import requests
    from datetime import date

    regioni = "|".join(REGIONI_ISO)
    query = (f'[out:json][timeout:150];area["ISO3166-2"~"^IT-({regioni})$"]->.a;'
             f'(node["railway"~"^(station|halt)$"](area.a););out body;')
    r = requests.post(OVERPASS, data={"data": query}, timeout=200,
                      headers={"User-Agent": "BotAste/1.0"})
    r.raise_for_status()
    stazioni = filtra_elementi_osm(r.json().get("elements") or [])
    FILE_STAZIONI.parent.mkdir(exist_ok=True)
    with open(FILE_STAZIONI, "w", encoding="utf-8") as f:
        json.dump({"fonte": "OpenStreetMap (ODbL) via Overpass",
                   "regioni_iso": [f"IT-{c}" for c in REGIONI_ISO],
                   "aggiornato": date.today().isoformat(),
                   "stazioni": stazioni}, f, ensure_ascii=False, indent=0)
    return len(stazioni)


if __name__ == "__main__":
    if "--aggiorna" in sys.argv:
        print(f"Stazioni salvate: {aggiorna_file_stazioni()} → {FILE_STAZIONI}")
    else:
        print(__doc__)
