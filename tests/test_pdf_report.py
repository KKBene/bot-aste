"""
Contenuto delle card del report (HTML), senza renderizzare il PDF.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from pdf_report import _badge_novita_html, _card_html, _ordina_per_convenienza, _quando, prepara_novita


def _asta(**campi):
    base = {"codice": "PVP-1", "comune": "Tradate", "indirizzo_immobile": "Via Roma 1",
            "prezzo_base": 100_000, "offerta_minima": 75_000, "score": 60}
    return {**base, **campi}


def test_badge_ribasso_mostra_un_calo():
    novita = prepara_novita(set(), [{"codice": "PVP-1", "_ribasso_pct": 12.0, "_ribasso_da": 120_000}])
    html = _badge_novita_html(novita["PVP-1"])
    assert "−12%" in html and "+12%" not in html
    assert "120,000" in html


def test_badge_nuovo():
    assert "Nuovo annuncio" in _badge_novita_html({"tipo": "nuovo"})


def test_sconto_vs_perito_quando_c_e_la_stima():
    html = _card_html(_asta(valore_mercato=150_000), {})
    assert "-50% vs mercato" in html        # 75k offerta minima su 150k di stima


def test_senza_stima_lo_sconto_e_sulla_base_d_asta():
    html = _card_html(_asta(), {})
    assert "sulla base d'asta" in html and "vs mercato" not in html


def test_quando():
    assert _quando(0) == "(oggi)" and _quando(1) == "(domani)" and _quando(9) == "(tra 9gg)"
    assert _quando(None) == ""


def test_ordine_fascia_di_score_poi_prezzo():
    aste = [_asta(codice="caro", score=62, offerta_minima=200_000),
            _asta(codice="economico", score=61, offerta_minima=50_000),
            _asta(codice="top", score=80, offerta_minima=300_000)]
    assert [a["codice"] for a in _ordina_per_convenienza(aste)] == ["top", "economico", "caro"]


def test_prezzo_in_evidenza_dichiarato_come_offerta_minima():
    html = _card_html(_asta(), {})
    assert "Offerta minima" in html and "100,000" in html


def test_senza_offerta_minima_nessuna_etichetta():
    html = _card_html(_asta(offerta_minima=None), {})
    assert "Offerta minima" not in html
