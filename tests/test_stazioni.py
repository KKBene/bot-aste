"""Stazione più vicina: filtro dei nodi OSM e calcolo della distanza."""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from stazioni import filtra_elementi_osm, stazione_vicina, carica_stazioni

STAZIONI = (
    {"nome": "Saronno", "lat": 45.6256, "lng": 9.0331},
    {"nome": "Cislago", "lat": 45.6613, "lng": 8.9748},
)


def test_filtra_solo_treni():
    nodi = [
        {"lat": 45.0, "lon": 9.0, "tags": {"railway": "station", "name": "Saronno"}},
        {"lat": 45.0, "lon": 9.0, "tags": {"railway": "halt", "name": "Cislago"}},
        {"lat": 45.0, "lon": 9.0, "tags": {"railway": "station", "station": "subway", "name": "Duomo"}},
        {"lat": 45.0, "lon": 9.0, "tags": {"railway": "station", "station": "funicular", "name": "Como Brunate"}},
        {"lat": 45.0, "lon": 9.0, "tags": {"railway": "station", "usage": "tourism", "name": "Museo"}},
        {"lat": 45.0, "lon": 9.0, "tags": {"railway": "station", "disused": "yes", "name": "Valmorea"}},
        {"lat": 45.0, "lon": 9.0, "tags": {"railway": "station"}},          # senza nome
    ]
    assert [s["nome"] for s in filtra_elementi_osm(nodi)] == ["Cislago", "Saronno"]


def test_stazione_piu_vicina_in_linea_d_aria():
    vicina = stazione_vicina(45.6597, 8.9752, STAZIONI)   # centro di Cislago
    assert vicina["nome"] == "Cislago"
    assert 0.1 < vicina["km"] < 0.3


def test_coordinate_come_stringhe_o_assenti():
    assert stazione_vicina("45.6255", "9.0335", STAZIONI)["nome"] == "Saronno"
    assert stazione_vicina(None, 9.0, STAZIONI) is None
    assert stazione_vicina(45.6, None, STAZIONI) is None
    assert stazione_vicina(45.6, 9.0, ()) is None


def test_elenco_nel_repo_copre_la_zona_del_bot():
    stazioni = carica_stazioni()
    assert len(stazioni) > 500
    nomi = {s["nome"] for s in stazioni}
    for attesa in ("Saronno", "Cislago", "Gallarate", "Busto Arsizio Nord", "Tradate"):
        assert attesa in nomi, attesa
    assert "Duomo" not in nomi      # metro esclusa
