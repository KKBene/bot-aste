"""
Test per il PDF Analyzer.

Testa:
- Download PDF da URL reali
- Estrazione testo con PyMuPDF
- Parsing e normalizzazione output Gemini
- Gestione errori (PDF corrotti, URL non validi, testo vuoto)
- Qualità dell'analisi su testo sintetico
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import json
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock

from pdf_analyzer import PDFAnalyzer, _hints_deterministici, _parse_euro, fitz
from config import GEMINI_API_KEY, GEMINI_MODEL

# PDF pubblici per test (piccole perizie campione)
PDF_TEST_PUBLIC = "https://www.orimi.com/pdf-test.pdf"

# Testo perizia sintetico per test Gemini
TESTO_PERIZIA_SINTETICO = """
=== PAGINA 1 ===
TRIBUNALE DI VARESE
PERIZIA DI STIMA
Procedura Esecutiva Immobiliare n. 123/2024

DESCRIZIONE IMMOBILE
Appartamento sito in Saronno (VA), Via Roma 15, piano terzo.
Superficie commerciale: 85 mq
Piano: terzo piano di edificio condominiale con ascensore.

STATO OCCUPAZIONE
L'immobile risulta LIBERO da persone e cose. Non sono presenti occupanti.
Le chiavi sono detenute dal custode giudiziario.

=== PAGINA 2 ===
STATO CONSERVATIVO
L'appartamento si presenta in buone condizioni generali.
I pavimenti sono in ceramica in buono stato.
Gli impianti elettrico e idraulico sono recenti.
Le condizioni si possono definire BUONE.

CONFORMITÀ URBANISTICA
L'immobile risulta regolarmente accatastato.
Non sono state rilevate difformità urbanistiche significative.
La perizia attesta la piena conformità catastale.
Costi di sanatoria stimati: ZERO - nessuna difformità.

=== PAGINA 3 ===
CONCLUSIONI
La valutazione finale dell'immobile è di € 120.000,00.
Si tratta di un appartamento in ottimo stato di conservazione, libero e conforme.
"""

TESTO_PERIZIA_PROBLEMI = """
=== PAGINA 1 ===
TRIBUNALE DI MILANO
PERIZIA CTU n. 456/2024

IMMOBILE: appartamento in Tradate (VA), Via Manzoni 8

STATO POSSESSO
L'immobile è OCCUPATO dal debitore esecutato e dal nucleo familiare.
L'occupazione cesserà alla pronuncia del decreto di trasferimento.

=== PAGINA 2 ===
CONDIZIONI
L'appartamento versa in PESSIME condizioni manutentive.
Presenti infiltrazioni dal tetto, impianti da rifare completamente.
Lo stato si definisce pessimo: necessita ristrutturazione totale.

CONFORMITÀ
Rilevata difformità nel locale bagno (ampliamento abusivo).
Costi stimati per sanatoria: 8.500 euro.

SUPERFICIE
Superficie commerciale calcolata: 62 mq (compreso loggia ponderata)
Piano: secondo piano, NO ascensore.
"""


# ─────────────────────────────────────────────────────────────
# FIXTURE
# ─────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def analyzer():
    return PDFAnalyzer(GEMINI_API_KEY, GEMINI_MODEL)


# ─────────────────────────────────────────────────────────────
# TEST: download PDF
# ─────────────────────────────────────────────────────────────

@pytest.mark.network
class TestDownloadPDF:
    def test_download_pdf_pubblico(self, analyzer):
        path = analyzer.scarica_pdf(PDF_TEST_PUBLIC)
        assert path is not None, "Download fallito per PDF pubblico"
        assert path.exists(), "File non trovato dopo download"
        assert path.stat().st_size > 0, "File vuoto"
        path.unlink(missing_ok=True)  # cleanup

    def test_url_invalido_ritorna_none(self, analyzer):
        path = analyzer.scarica_pdf("https://url-che-non-esiste-mai.xyz/fake.pdf")
        assert path is None, "URL invalido deve ritornare None"

    def test_url_vuoto_ritorna_none(self, analyzer):
        path = analyzer.scarica_pdf("")
        assert path is None

    def test_url_none_ritorna_none(self, analyzer):
        result = analyzer.analizza_pdf_da_url(None)
        assert result is None

    def test_url_stringa_vuota_ritorna_none(self, analyzer):
        result = analyzer.analizza_pdf_da_url("   ")
        assert result is None

    def test_file_pdf_valido_dopo_download(self, analyzer):
        path = analyzer.scarica_pdf(PDF_TEST_PUBLIC)
        if path is None:
            pytest.skip("Download non disponibile")
        try:
            from pdf_analyzer import fitz
            doc = fitz.open(str(path))
            assert len(doc) > 0, "PDF senza pagine"
            doc.close()
        finally:
            path.unlink(missing_ok=True)


# ─────────────────────────────────────────────────────────────
# TEST: estrazione testo
# ─────────────────────────────────────────────────────────────

@pytest.mark.network
class TestEstrazioneTesto:
    def test_estrae_testo_da_pdf_pubblico(self, analyzer):
        path = analyzer.scarica_pdf(PDF_TEST_PUBLIC)
        if path is None:
            pytest.skip("Download non disponibile")
        try:
            testo = analyzer.estrai_testo(path)
            assert testo is not None
            assert len(testo) > 10, "Testo troppo corto"
            print(f"\n  Testo estratto: {len(testo)} caratteri")
        finally:
            path.unlink(missing_ok=True)

    def test_testo_troncato_al_limite(self, analyzer):
        """Il testo non deve superare MAX_PDF_CHARS."""
        from config import MAX_PDF_CHARS
        path = analyzer.scarica_pdf(PDF_TEST_PUBLIC)
        if path is None:
            pytest.skip("Download non disponibile")
        try:
            testo = analyzer.estrai_testo(path)
            if testo:
                assert len(testo) <= MAX_PDF_CHARS + 100  # margine per il marker [troncato]
        finally:
            path.unlink(missing_ok=True)

    def test_pdf_inesistente_ritorna_none(self, analyzer):
        from pathlib import Path
        fake_path = Path("/tmp/non_esiste_questo_file.pdf")
        result = analyzer.estrai_testo(fake_path)
        assert result is None


# ─────────────────────────────────────────────────────────────
# TEST: analisi Gemini (con testo sintetico)
# ─────────────────────────────────────────────────────────────

@pytest.mark.network
class TestAnalisiGemini:
    def test_analisi_perizia_libera(self, analyzer):
        """Testo con immobile LIBERO deve dare stato_occupazione=LIBERO."""
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert dati is not None, "Analisi fallita"
        assert dati.get("stato_occupazione") == "LIBERO", (
            f"Atteso LIBERO, got: {dati.get('stato_occupazione')}"
        )

    def test_analisi_superficie(self, analyzer):
        """Deve estrarre i 85 mq corretti."""
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert dati is not None
        sup = dati.get("superficie_mq")
        assert sup is not None, "Superficie non estratta"
        assert isinstance(sup, (int, float))
        assert 80 <= sup <= 90, f"Superficie attesa ~85, got {sup}"

    def test_analisi_manutenzione_buono(self, analyzer):
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert dati is not None
        assert dati.get("stato_manutentivo") in ("BUONO", "OTTIMO"), (
            f"Atteso BUONO o OTTIMO, got {dati.get('stato_manutentivo')}"
        )

    def test_analisi_sanatoria_zero(self, analyzer):
        """Nessuna difformità → costi_sanatoria = 0."""
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert dati is not None
        assert dati.get("costi_sanatoria") == 0 or dati.get("costi_sanatoria") is None

    def test_analisi_note_critiche_vuote(self, analyzer):
        """Perizia senza problemi gravi → note_critiche vuote."""
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert dati is not None
        note = dati.get("note_critiche", "")
        critical = ["inagibile", "amianto", "crollo"]
        for kw in critical:
            assert kw.lower() not in (note or "").lower()

    def test_analisi_perizia_con_problemi(self, analyzer):
        """Testo con occupazione debitore e pessimo stato."""
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_PROBLEMI)
        assert dati is not None
        assert dati.get("stato_occupazione") == "OCCUPATO_DEBITORE", (
            f"Atteso OCCUPATO_DEBITORE, got {dati.get('stato_occupazione')}"
        )

    def test_analisi_manutenzione_pessimo(self, analyzer):
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_PROBLEMI)
        assert dati is not None
        assert dati.get("stato_manutentivo") == "PESSIMO", (
            f"Atteso PESSIMO, got {dati.get('stato_manutentivo')}"
        )

    def test_analisi_sanatoria_8500(self, analyzer):
        """Deve estrarre i 8500 euro di sanatoria."""
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_PROBLEMI)
        assert dati is not None
        costi = dati.get("costi_sanatoria")
        assert costi is not None, "Costi sanatoria non estratti"
        assert 7000 <= float(costi) <= 10000, f"Costi attesi ~8500, got {costi}"

    def test_analisi_superficie_62_mq(self, analyzer):
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_PROBLEMI)
        assert dati is not None
        sup = dati.get("superficie_mq")
        assert sup is not None
        assert 55 <= float(sup) <= 70, f"Superficie attesa ~62, got {sup}"

    def test_analisi_ritorna_dict(self, analyzer):
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert isinstance(dati, dict)

    def test_analisi_ha_tutti_i_campi(self, analyzer):
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert dati is not None
        required = ["stato_occupazione", "occupazione_opponibile", "costi_sanatoria",
                    "superficie_mq", "stato_manutentivo", "piano_ascensore",
                    "valore_mercato", "spese_condominiali_arretrate", "quota_proprieta",
                    "categoria_catastale", "anno_costruzione", "classe_energetica",
                    "tipologia_immobile", "note_critiche"]
        for campo in required:
            assert campo in dati, f"Campo mancante: {campo}"

    def test_analisi_valore_mercato_estratto(self, analyzer):
        """La perizia sintetica indica valore € 120.000 → deve estrarlo."""
        dati = analyzer.analizza_con_gemini(TESTO_PERIZIA_SINTETICO)
        assert dati is not None
        vm = dati.get("valore_mercato")
        assert vm is not None and 110_000 <= vm <= 130_000, f"Valore mercato: {vm}"


# ─────────────────────────────────────────────────────────────
# TEST: normalizzazione
# ─────────────────────────────────────────────────────────────

class TestNormalizzazione:
    @pytest.fixture
    def a(self):
        return PDFAnalyzer(GEMINI_API_KEY, GEMINI_MODEL)

    @pytest.mark.parametrize("stato_occ", [
        "LIBERO", "OCCUPATO_DEBITORE", "OCCUPATO_CON_TITOLO", "OCCUPATO_SENZA_TITOLO"
    ])
    def test_stato_occupazione_valido_mantenuto(self, a, stato_occ):
        dati = a._normalizza({"stato_occupazione": stato_occ, "stato_manutentivo": "BUONO"})
        assert dati["stato_occupazione"] == stato_occ

    def test_stato_occupazione_invalido_diventa_none(self, a):
        dati = a._normalizza({"stato_occupazione": "STATO_INVALIDO"})
        assert dati["stato_occupazione"] is None

    @pytest.mark.parametrize("stato_mnut", ["OTTIMO", "BUONO", "MEDIOCRE", "PESSIMO", "RUDERE"])
    def test_stato_manutentivo_valido(self, a, stato_mnut):
        dati = a._normalizza({"stato_manutentivo": stato_mnut})
        assert dati["stato_manutentivo"] == stato_mnut

    def test_superfice_stringa_a_float(self, a):
        dati = a._normalizza({"superficie_mq": "85.5"})
        assert dati["superficie_mq"] == 85.5

    def test_costi_stringa_a_float(self, a):
        dati = a._normalizza({"costi_sanatoria": "8500"})
        assert dati["costi_sanatoria"] == 8500.0

    def test_costi_none_rimane_none(self, a):
        dati = a._normalizza({"costi_sanatoria": None})
        assert dati["costi_sanatoria"] is None

    def test_stato_lowercase_normalizzato(self, a):
        dati = a._normalizza({"stato_occupazione": "libero"})
        assert dati["stato_occupazione"] == "LIBERO"

    def test_note_critiche_strip(self, a):
        dati = a._normalizza({"note_critiche": "  Problema grave  "})
        assert dati["note_critiche"] == "Problema grave"

    # ── Nuovi campi ──────────────────────────────────────────
    def test_valore_mercato_normalizzato(self, a):
        dati = a._normalizza({"valore_mercato": "120000"})
        assert dati["valore_mercato"] == 120_000.0

    def test_debiti_condominiali_normalizzati(self, a):
        dati = a._normalizza({"spese_condominiali_arretrate": "2246.74"})
        assert dati["spese_condominiali_arretrate"] == 2246.74

    def test_anno_costruzione_intero(self, a):
        dati = a._normalizza({"anno_costruzione": "1950"})
        assert dati["anno_costruzione"] == 1950
        assert isinstance(dati["anno_costruzione"], int)

    def test_anno_costruzione_implausibile_none(self, a):
        dati = a._normalizza({"anno_costruzione": "12"})
        assert dati["anno_costruzione"] is None

    @pytest.mark.parametrize("val,expected", [
        (True, True), (False, False), ("true", True), ("false", False),
        ("si", True), ("no", False), (None, None), ("forse", None),
    ])
    def test_opponibile_normalizzato(self, a, val, expected):
        dati = a._normalizza({"occupazione_opponibile": val})
        assert dati["occupazione_opponibile"] is expected

    def test_categoria_catastale_mantenuta(self, a):
        dati = a._normalizza({"categoria_catastale": "A/3"})
        assert dati["categoria_catastale"] == "A/3"

    def test_quota_proprieta_mantenuta(self, a):
        dati = a._normalizza({"quota_proprieta": "1/1 piena proprietà"})
        assert dati["quota_proprieta"] == "1/1 piena proprietà"

    def test_tipologia_immobile_mantenuta(self, a):
        dati = a._normalizza({"tipologia_immobile": "villa singola"})
        assert dati["tipologia_immobile"] == "villa singola"

    # ── Variabili economiche/possesso aggiuntive ─────────────
    def test_spese_annue_normalizzate(self, a):
        dati = a._normalizza({"spese_condominiali_annue": "353,51"})
        assert dati["spese_condominiali_annue"] == 353.51

    def test_spese_straordinarie_normalizzate(self, a):
        dati = a._normalizza({"spese_straordinarie_deliberate": "1.200,00"})
        assert dati["spese_straordinarie_deliberate"] == 1200.0

    def test_rendita_catastale_normalizzata(self, a):
        dati = a._normalizza({"rendita_catastale": "383,47"})
        assert dati["rendita_catastale"] == 383.47

    def test_canone_locazione_normalizzato(self, a):
        dati = a._normalizza({"canone_locazione_annuo": "5.400,00"})
        assert dati["canone_locazione_annuo"] == 5400.0

    def test_pertinenze_mantenute(self, a):
        dati = a._normalizza({"pertinenze": " cantina, box "})
        assert dati["pertinenze"] == "cantina, box"

    def test_pertinenze_vuote_none(self, a):
        dati = a._normalizza({"pertinenze": ""})
        assert dati["pertinenze"] is None


class TestRouterQualita:
    def test_hint_valore_mercato_preferisce_omv_finale(self):
        testo = """
        Valore superficie principale: 61,77 x 750,00 = 46.327,50
        Valore di mercato (calcolato in quota e diritto al netto degli aggiustamenti): €. 46.327,50
        Spese di regolarizzazione delle difformità (vedi cap.8): € 3.000,00
        Valore di Mercato dell'immobile nello stato di fatto e di diritto in cui si trova: € 43.327,50
        Spese condominiali scadute ed insolute alla data della perizia: € 14.855,84
        """
        hints = _hints_deterministici(testo)
        assert hints["valore_mercato"] == 43327.5
        assert hints["costi_sanatoria"] == 3000.0
        assert hints["spese_condominiali_arretrate"] == 14855.84

    def test_hint_sanatoria_migliaia_senza_virgola(self):
        """'8.500 euro' (stile IT, nessuna virgola decimale) deve fare 8500, non 8.5."""
        testo = "Costi stimati per sanatoria: 8.500 euro."
        hints = _hints_deterministici(testo)
        assert hints["costi_sanatoria"] == 8500.0

    @pytest.mark.parametrize("val,atteso", [
        ("8.500", 8500.0),
        ("1.500.000", 1500000.0),
        ("500.000", 500000.0),
        ("8.5", 8.5),
        ("100.50", 100.5),
        ("46.327,50", 46327.5),
    ])
    def test_parse_euro_migliaia_vs_decimali(self, val, atteso):
        assert _parse_euro(val) == atteso

    def test_hint_quota_frazionata_catturata(self):
        """Quota 1/3 nel testo deve essere imposta deterministicamente."""
        testo = "appartamento della superficie di 95 mq per la quota di piena proprietà: di 1/3 di 1/3"
        hints = _hints_deterministici(testo)
        assert hints.get("quota_proprieta") == "1/3 piena proprietà"

    def test_hint_quota_intera_nessun_falso_positivo(self):
        """Quota piena (nessuna frazione <1) non deve generare hint."""
        testo = "appartamento per la quota di 1/1 di piena proprietà, valore di mercato € 100.000"
        hints = _hints_deterministici(testo)
        assert "quota_proprieta" not in hints

    def test_hint_quota_ignora_date(self):
        """Una data tipo 1/2024 non deve essere scambiata per quota."""
        testo = "atto registrato il quota immobile rep. 1/2024 presso il tribunale"
        hints = _hints_deterministici(testo)
        assert "quota_proprieta" not in hints

    def test_applica_hint_quota_sovrascrive_llm(self):
        """L'hint quota deve sovrascrivere il valore dell'LLM."""
        a = PDFAnalyzer("", "")
        dati = a._applica_hints({"quota_proprieta": "1/1 piena proprietà"},
                                {"quota_proprieta": "1/3 piena proprietà"})
        assert dati["quota_proprieta"] == "1/3 piena proprietà"

    def test_best_mode_tiene_gemini_a_parita(self):
        a = PDFAnalyzer("", "")
        mistral = {
            "stato_occupazione": "LIBERO",
            "superficie_mq": 80,
            "valore_mercato": 100000,
            "stato_manutentivo": "BUONO",
            "note_critiche": "",
        }
        gemini = dict(mistral)
        scelto = a._scegli_migliore(gemini, mistral, "Gemini Vision", "Mistral OCR+LLM")
        assert scelto is gemini


# ─────────────────────────────────────────────────────────────
# TEST: arbitraggio automatico (secondo provider su estrazione sospetta)
# ─────────────────────────────────────────────────────────────

class TestArbitraggio:
    COMPLETO = {
        "stato_occupazione": "LIBERO",
        "superficie_mq": 80,
        "valore_mercato": 100000,
        "stato_manutentivo": "BUONO",
        "note_critiche": "",
    }

    def test_estrazione_completa_non_e_sospetta(self):
        assert PDFAnalyzer._e_sospetto(self.COMPLETO, {}) is False

    def test_valore_mercato_mancante_senza_hint_e_sospetto(self):
        dati = dict(self.COMPLETO, valore_mercato=None)
        assert PDFAnalyzer._e_sospetto(dati, {}) is True

    def test_valore_mercato_mancante_ma_con_hint_non_e_sospetto(self):
        """Se l'hint deterministico l'ha già colmato, non serve un secondo parere."""
        dati = dict(self.COMPLETO, valore_mercato=None)
        assert PDFAnalyzer._e_sospetto(dati, {"valore_mercato": 100000}) is False

    def test_superficie_fuori_range_e_sospetto(self):
        dati = dict(self.COMPLETO, superficie_mq=5000)
        assert PDFAnalyzer._e_sospetto(dati, {}) is True

    def test_anno_fuori_range_e_sospetto(self):
        dati = dict(self.COMPLETO, anno_costruzione=3050)
        assert PDFAnalyzer._e_sospetto(dati, {}) is True

    def test_analizza_testo_non_chiama_arbitro_se_primario_ok(self):
        """Estrazione Groq pulita: Gemini non deve nemmeno essere chiamato (costa quota)."""
        a = PDFAnalyzer("", "")
        a.text_provider = "groq"
        with patch.object(a, "_prova_groq", return_value=dict(self.COMPLETO)) as mock_groq, \
             patch.object(a, "_prova_gemini_chain") as mock_gemini:
            risultato = a.analizza_testo("testo perizia qualunque")
        mock_groq.assert_called_once()
        mock_gemini.assert_not_called()
        assert risultato["valore_mercato"] == 100000

    def test_analizza_testo_chiama_arbitro_se_primario_sospetto(self):
        """Groq senza valore_mercato (e nessun hint): deve scattare l'arbitraggio Gemini."""
        a = PDFAnalyzer("", "")
        a.text_provider = "groq"
        groq_result = dict(self.COMPLETO, valore_mercato=None)
        gemini_result = dict(self.COMPLETO, valore_mercato=120000)
        with patch.object(a, "_prova_groq", return_value=groq_result), \
             patch.object(a, "_prova_gemini_chain", return_value=gemini_result) as mock_gemini:
            risultato = a.analizza_testo("testo perizia senza valore chiaro")
        mock_gemini.assert_called_once()
        assert risultato["valore_mercato"] == 120000  # l'arbitro ha trovato il campo mancante

    def test_analizza_testo_tiene_primario_se_arbitro_non_migliora(self):
        """A parità/peggioramento l'arbitro non deve sostituire il primario."""
        a = PDFAnalyzer("", "")
        a.text_provider = "groq"
        groq_result = dict(self.COMPLETO, valore_mercato=None)
        gemini_result = {"valore_mercato": None}  # arbitro anche peggio: quasi tutto assente
        with patch.object(a, "_prova_groq", return_value=groq_result), \
             patch.object(a, "_prova_gemini_chain", return_value=gemini_result):
            risultato = a.analizza_testo("testo perizia senza valore chiaro")
        assert risultato["stato_occupazione"] == "LIBERO"  # resta il primario, più completo

    def test_analizza_testo_primario_none_usa_arbitro(self):
        a = PDFAnalyzer("", "")
        a.text_provider = "groq"
        gemini_result = dict(self.COMPLETO)
        with patch.object(a, "_prova_groq", return_value=None), \
             patch.object(a, "_prova_gemini_chain", return_value=gemini_result) as mock_gemini:
            risultato = a.analizza_testo("testo perizia illeggibile")
        mock_gemini.assert_called_once()
        assert risultato["valore_mercato"] == 100000


# ─────────────────────────────────────────────────────────────
# TEST: limiti dei provider — rotazione Groq e quote Gemini
# ─────────────────────────────────────────────────────────────

def _risposta(status, contenuto=None, headers=None, testo=""):
    r = MagicMock()
    r.status_code = status
    r.headers = headers or {}
    r.text = testo
    if contenuto is not None:
        r.json.return_value = {"choices": [{"message": {"content": json.dumps(contenuto)}}]}
    return r


class TestLimitiProvider:
    OK = {"stato_occupazione": "LIBERO", "superficie_mq": 80, "valore_mercato": 100000}
    MODELLI = ["qwen/qwen3.8-27b", "openai/gpt-oss-120b"]

    @pytest.fixture
    def a(self, monkeypatch):
        # Le chiamate HTTP sono mockate, ma senza chiave _prova_groq esce
        # subito: in CI il .env non c'è.
        monkeypatch.setattr("pdf_analyzer.GROQ_API_KEY", "test-key")
        a = PDFAnalyzer(GEMINI_API_KEY, GEMINI_MODEL)
        a._modelli_groq = list(self.MODELLI)   # catalogo già risolto
        return a

    def _modelli_chiamati(self, mock_post):
        return [c.kwargs["json"]["model"] for c in mock_post.call_args_list]

    def test_429_passa_al_modello_successivo_senza_attendere(self, a):
        risposte = [_risposta(429, headers={"retry-after": "40"}), _risposta(200, self.OK)]
        with patch("pdf_analyzer.requests.post", side_effect=risposte) as post, \
             patch("pdf_analyzer.time.sleep") as sleep:
            dati = a._prova_groq("testo perizia")
        assert dati["valore_mercato"] == 100000
        assert self._modelli_chiamati(post) == self.MODELLI
        sleep.assert_not_called()

    def test_tutti_al_limite_attende_il_retry_after_piu_breve(self, a):
        risposte = [_risposta(429, headers={"retry-after": "40"}),
                    _risposta(429, headers={"retry-after": "12"}),
                    _risposta(200, self.OK)]
        with patch("pdf_analyzer.requests.post", side_effect=risposte), \
             patch("pdf_analyzer.time.sleep") as sleep:
            assert a._prova_groq("testo perizia") is not None
        sleep.assert_called_once_with(13.0)

    def test_quota_giornaliera_groq_esclude_il_modello(self, a):
        risposte = [_risposta(429, headers={"retry-after": "3600"},
                              testo="Rate limit reached on tokens per day (TPD)"),
                    _risposta(200, self.OK), _risposta(200, self.OK)]
        with patch("pdf_analyzer.requests.post", side_effect=risposte) as post, \
             patch("pdf_analyzer.time.sleep"):
            a._prova_groq("perizia 1")
            a._prova_groq("perizia 2")
        # il secondo PDF non riprova il modello esaurito
        assert self._modelli_chiamati(post) == [self.MODELLI[0], self.MODELLI[1], self.MODELLI[1]]
        assert any("quota giornaliera" in av for av in a.avvisi)

    def test_413_riduce_il_testo_e_ritenta(self, a):
        testo = "riga di perizia con valore di mercato\n" * 2000
        risposte = [_risposta(413), _risposta(200, self.OK)]
        with patch("pdf_analyzer.requests.post", side_effect=risposte) as post, \
             patch("pdf_analyzer.time.sleep"):
            assert a._prova_groq(testo) is not None
        lunghezze = [len(c.kwargs["json"]["messages"][0]["content"]) for c in post.call_args_list]
        assert lunghezze[1] < lunghezze[0]
        assert self._modelli_chiamati(post) == [self.MODELLI[0]] * 2

    def test_modello_ritirato_404_viene_saltato(self, a):
        risposte = [_risposta(404), _risposta(200, self.OK)]
        with patch("pdf_analyzer.requests.post", side_effect=risposte):
            assert a._prova_groq("testo") is not None
        assert self.MODELLI[0] in a._esauriti

    def test_catalogo_scarta_i_modelli_ritirati_e_avvisa(self):
        a = PDFAnalyzer(GEMINI_API_KEY, GEMINI_MODEL)
        catalogo = MagicMock()
        catalogo.json.return_value = {"data": [{"id": "openai/gpt-oss-120b"}]}
        with patch("pdf_analyzer.GROQ_MODELS", self.MODELLI), \
             patch("pdf_analyzer.requests.get", return_value=catalogo):
            assert a._modelli_groq_disponibili() == ["openai/gpt-oss-120b"]
        assert any("ritirati" in av and "qwen" in av for av in a.avvisi)

    def test_gpt_oss_ragiona_poco(self):
        assert PDFAnalyzer._payload_groq("openai/gpt-oss-120b", "p", "json_schema")["reasoning_effort"] == "low"
        assert "reasoning_effort" not in PDFAnalyzer._payload_groq("qwen/qwen3.8-27b", "p", "json_schema")

    # errore reale di Gemini a quota giornaliera finita (ottobre 2026)
    ERRORE_GIORNALIERO = (
        "429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'Quota exceeded for metric: "
        "generate_content_free_tier_requests, limit: 20\\nPlease retry in 12h6m33.701315972s.', "
        "'details': [{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier'}, "
        "{'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '43593s'}]}}")

    def test_gemini_quota_giornaliera_non_dorme_12_ore(self, a):
        a.client = MagicMock()
        a.client.models.generate_content.side_effect = Exception(self.ERRORE_GIORNALIERO)
        with patch("pdf_analyzer.time.sleep") as sleep:
            assert a._prova_gemini_chain("prompt") is None
            chiamate = a.client.models.generate_content.call_count
            assert a._prova_gemini_chain("prompt") is None
        sleep.assert_not_called()
        # dal secondo PDF in poi i modelli esauriti non si chiamano più
        assert a.client.models.generate_content.call_count == chiamate

    def test_gemini_limite_al_minuto_attende_poco(self, a):
        a.client = MagicMock()
        ok = MagicMock(text=json.dumps(self.OK))
        a.client.models.generate_content.side_effect = [
            Exception("429 RESOURCE_EXHAUSTED 'retryDelay': '20s'"), ok]
        with patch("pdf_analyzer.time.sleep") as sleep:
            assert a._prova_modello("prompt", "gemini-x") is not None
        sleep.assert_called_once_with(22)

    @pytest.mark.parametrize("errore,secondi", [
        ("'retryDelay': '43593s'", 43593),
        ("Please retry in 12h6m33.7s.", 43593),
        ("Please retry in 41.2s", 41),
        ("nessuna indicazione", None),
    ])
    def test_parse_retry_delay(self, a, errore, secondi):
        assert a._parse_retry_delay(errore) == secondi

    def _pdf(self, tmp_path, pagine=1):
        doc = fitz.open()
        for i in range(pagine):
            doc.new_page().insert_text((72, 72), f"pagina {i + 1}")
        path = tmp_path / "scansione.pdf"
        doc.save(str(path)); doc.close()
        return path

    def test_modello_gemini_404_saltato_per_tutto_il_run(self, a, tmp_path):
        # run del 28/12/2026: google-genai 3.x su API v1, alias -latest in 404
        a.model = "gemini-flash-latest"
        a.client = MagicMock()
        ok = MagicMock(text=json.dumps(self.OK))
        a.client.models.generate_content.side_effect = [
            Exception("404 NOT_FOUND. models/gemini-flash-latest is not found for API version v1"),
            ok, ok, ok]
        pdf = self._pdf(tmp_path)
        with patch("pdf_analyzer.GEMINI_MODEL_FALLBACK", "gemini-flash-lite-latest"), \
             patch("pdf_analyzer.time.sleep") as sleep:
            for _ in range(3):
                assert a.analizza_pdf_nativo(pdf) is not None
        modelli = [c.kwargs["model"] for c in a.client.models.generate_content.call_args_list]
        assert modelli == ["gemini-flash-latest"] + ["gemini-flash-lite-latest"] * 3
        sleep.assert_not_called()
        assert any("404" in av for av in a.avvisi)

    def test_client_gemini_usa_api_v1beta(self):
        if not GEMINI_API_KEY:
            pytest.skip("serve una chiave per costruire il client")
        a = PDFAnalyzer(GEMINI_API_KEY, GEMINI_MODEL)
        assert a.client._api_client._http_options.api_version == "v1beta"

    def test_vision_sovraccarico_passa_subito_al_modello_successivo(self, a, tmp_path):
        # run del 14/11/2026: flash-latest 503/504 su ogni chiamata, flash-lite ok
        a.model = "gemini-flash-latest"
        a.client = MagicMock()
        ok = MagicMock(text=json.dumps(self.OK))
        a.client.models.generate_content.side_effect = [
            Exception("503 UNAVAILABLE. This model is currently experiencing high demand"), ok,
            Exception("504 DEADLINE_EXCEEDED. Deadline expired"), ok,
            ok]
        pdf = self._pdf(tmp_path)
        with patch("pdf_analyzer.GEMINI_MODEL_FALLBACK", "gemini-flash-lite-latest"), \
             patch("pdf_analyzer.time.sleep") as sleep:
            for _ in range(3):
                assert a.analizza_pdf_nativo(pdf) is not None
        modelli = [c.kwargs["model"] for c in a.client.models.generate_content.call_args_list]
        # nessun secondo tentativo sul modello intasato, e dal terzo PDF lo si salta
        assert modelli == ["gemini-flash-latest", "gemini-flash-lite-latest",
                           "gemini-flash-latest", "gemini-flash-lite-latest",
                           "gemini-flash-lite-latest"]
        assert "gemini-flash-latest" in a._esauriti
        sleep.assert_not_called()

    def test_testo_sovraccarico_non_ritenta_lo_stesso_modello(self, a):
        a.client = MagicMock()
        a.client.models.generate_content.side_effect = Exception("504 DEADLINE_EXCEEDED")
        with patch("pdf_analyzer.time.sleep") as sleep:
            assert a._prova_modello("prompt", "gemini-x") is None
        assert a.client.models.generate_content.call_count == 1
        sleep.assert_not_called()

    def test_pdf_pesante_ritagliato_alle_pagine_lette(self, a, tmp_path):
        from config import MAX_PDF_PAGES
        dati = a._ritaglia_pdf(self._pdf(tmp_path, pagine=MAX_PDF_PAGES + 5))
        assert len(fitz.open(stream=dati, filetype="pdf")) == MAX_PDF_PAGES

    @pytest.mark.parametrize("fuori_piano", [
        _risposta(429, headers={"x-ratelimit-limit-req-minute": "0"}),   # ottobre 2026
        _risposta(402, testo="You need a subscription to access this API."),  # dicembre 2026
    ], ids=["429-limite-zero", "402-abbonamento"])
    def test_mistral_ocr_fuori_piano_non_si_ritenta(self, a, tmp_path, fuori_piano):
        pdf = tmp_path / "scansione.pdf"
        pdf.write_bytes(b"%PDF-1.4 finto")
        with patch("pdf_analyzer.MISTRAL_API_KEY", "chiave"), \
             patch("pdf_analyzer.USE_MISTRAL_OCR", True), \
             patch("pdf_analyzer.requests.post", return_value=fuori_piano) as post:
            assert a.ocr_con_mistral(pdf) is None
            assert a.ocr_con_mistral(pdf) is None
        assert post.call_count == 1
        assert any("Mistral" in av for av in a.avvisi)


# ─────────────────────────────────────────────────────────────
# TEST: _to_float (conversione robusta numeri italiani)
# ─────────────────────────────────────────────────────────────

class TestToFloat:
    @pytest.mark.parametrize("val,expected", [
        (1000, 1000.0),
        (1234.56, 1234.56),
        ("1000", 1000.0),
        ("1.234,56", 1234.56),       # formato italiano
        ("1234,56", 1234.56),
        ("€ 82.147,20", 82147.20),
        ("120000", 120000.0),
        (None, None),
        ("", None),
        ("null", None),
        ("ND", None),
        ("abc", None),
    ])
    def test_to_float(self, val, expected):
        result = PDFAnalyzer._to_float(val)
        if expected is None:
            assert result is None, f"'{val}' → atteso None, got {result}"
        else:
            assert result is not None and abs(result - expected) < 0.01, (
                f"'{val}' → atteso {expected}, got {result}"
            )


# ─────────────────────────────────────────────────────────────
# TEST: rilevamento PDF scansionati (watermark-only)
# ─────────────────────────────────────────────────────────────

class TestScansione:
    @pytest.fixture
    def a(self):
        return PDFAnalyzer(GEMINI_API_KEY, GEMINI_MODEL)

    def _crea_pdf(self, testo_per_pagina: list) -> Path:
        """Crea un PDF di test con il testo specificato per pagina."""
        from pdf_analyzer import fitz
        doc = fitz.open()
        for testo in testo_per_pagina:
            page = doc.new_page()
            page.insert_text((72, 72), testo, fontsize=11)
        path = Path(f"/tmp/test_scan_{os.getpid()}_{id(testo_per_pagina)}.pdf")
        doc.save(str(path))
        doc.close()
        return path

    def test_pdf_solo_watermark_rilevato_come_scansione(self, a):
        """PDF con solo il watermark astalegale.net → None (scansione)."""
        wm = "Astalegale.net - E' vietata la stampa e la riproduzione dei documenti"
        path = self._crea_pdf([wm] * 10)
        try:
            testo = a.estrai_testo(path)
            assert testo is None, "Un PDF di soli watermark dev'essere rilevato come scansione"
        finally:
            path.unlink(missing_ok=True)

    def test_pdf_con_testo_reale_estratto(self, a):
        """PDF con testo reale abbondante → estratto normalmente."""
        contenuto = (
            "TRIBUNALE DI VARESE PERIZIA CTU. L'immobile e' un appartamento di 85 mq "
            "sito al terzo piano, libero da persone, in buono stato di manutenzione, "
            "valore di mercato stimato in euro 120000, conforme catastalmente."
        )
        path = self._crea_pdf([contenuto] * 5)
        try:
            testo = a.estrai_testo(path)
            assert testo is not None, "Un PDF con testo reale non deve essere scartato"
            assert "TRIBUNALE" in testo
        finally:
            path.unlink(missing_ok=True)

    def test_watermark_rimosso_dal_testo(self, a):
        """Il watermark non deve inquinare il testo estratto."""
        wm = "Astalegale.net - E' vietata la stampa"
        contenuto = (
            "Perizia immobiliare dettagliata. Appartamento di ampia metratura "
            "situato in zona centrale con tutti i servizi. Stato manutentivo buono. "
            "Superficie commerciale complessiva pari a 95 metri quadri."
        )
        path = self._crea_pdf([f"{contenuto}\n{wm}"] * 5)
        try:
            testo = a.estrai_testo(path)
            assert testo is not None
            assert "Astalegale.net" not in testo, "Il watermark non è stato rimosso"
        finally:
            path.unlink(missing_ok=True)


# ─────────────────────────────────────────────────────────────
# TEST: pipeline completa su URL reale astalegale.net
# (commentato di default — decommenta per test manuale)
# ─────────────────────────────────────────────────────────────

# Questi test richiedono un URL reale di perizia da astalegale.net.
# Trovane uno dal Google Sheet e incollalo qui.
# class TestPipelineRealePDF:
#     PERIZIA_URL = "https://documents.astalegale.net/..."
#
#     def test_pipeline_completa(self, analyzer):
#         dati = analyzer.analizza_pdf_da_url(self.PERIZIA_URL)
#         assert dati is not None
#         assert "stato_occupazione" in dati
#         print(json.dumps(dati, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    pytest.main([__file__, "-v", "--tb=short", "-s"])


# ─────────────────────────────────────────────────────────────
# TEST: la valutazione in fondo alla perizia arriva all'LLM
# (dicembre 2026: 21 perizie su 59 analizzate senza stima)
# ─────────────────────────────────────────────────────────────

def _perizia_lunga(righe_corpo=3000):
    testa = ["TRIBUNALE DI GENOVA", "Esecuzione immobiliare R.G.E. 199/2024", "Lotto unico"]
    corpo = [f"riga {i} descrizione generica del fabbricato e del contesto urbano" for i in range(righe_corpo)]
    metodo = ["Il valore di mercato si intende l'importo stimato al quale il bene dovrebbe essere scambiato"]
    finale = ["CONCLUSIONI", "Valore di stima del bene: € 71.994,00", "Deprezzamenti: € 7.077,81",
              "Valore finale di stima: € 64.916,19", "Il perito estimatore"]
    return "\n".join(testa + corpo[:1500] + metodo + corpo[1500:] + finale)


class TestRiduzioneTesto:
    def test_tiene_la_valutazione_finale_e_l_ordine_del_documento(self):
        from pdf_analyzer import _riduci_testo_per_groq
        testo = _perizia_lunga()
        rid = _riduci_testo_per_groq(testo, 13_000)
        assert len(rid) <= 13_000
        assert "Valore finale di stima: € 64.916,19" in rid
        assert "TRIBUNALE DI GENOVA" in rid
        # ordine del documento: l'intestazione prima, la stima dopo
        assert rid.index("TRIBUNALE DI GENOVA") < rid.index("Valore di stima del bene")
        assert rid.index("Valore di stima del bene") < rid.index("Valore finale di stima")
        assert "[...]" in rid

    def test_testo_corto_resta_intatto(self):
        from pdf_analyzer import _riduci_testo_per_groq
        assert _riduci_testo_per_groq("breve perizia", 13_000) == "breve perizia"

    def test_hint_formato_tribu_office(self):
        hints = _hints_deterministici(_perizia_lunga(10))
        assert hints["valore_mercato"] == pytest.approx(64_916.19)
        hints = _hints_deterministici("VALORE FINALE DI STIMA A BASE D’ASTA EURO 40.542,00")
        assert hints["valore_mercato"] == pytest.approx(40_542)
        hints = _hints_deterministici("Valore di stima del bene: € 22.000,00")
        assert hints["valore_mercato"] == pytest.approx(22_000)

    def test_estrae_anche_oltre_la_quindicesima_pagina(self, tmp_path):
        doc = fitz.open()
        for i in range(30):
            doc.new_page().insert_text((72, 72), f"Pagina {i + 1} " + "testo descrittivo " * 20)
        doc[-1].insert_text((72, 200), "Valore finale di stima: euro 88.000,00")
        path = tmp_path / "perizia.pdf"
        doc.save(str(path)); doc.close()
        testo = PDFAnalyzer("", "").estrai_testo(path)
        assert "=== PAGINA 30 ===" in testo
        assert "88.000,00" in testo

    def test_ritaglio_scansione_tiene_le_ultime_pagine(self, tmp_path):
        from config import MAX_PDF_PAGES
        doc = fitz.open()
        for i in range(40):
            doc.new_page().insert_text((72, 72), f"pagina {i + 1}")
        path = tmp_path / "scan.pdf"
        doc.save(str(path)); doc.close()
        ritagliato = fitz.open(stream=PDFAnalyzer._ritaglia_pdf(path), filetype="pdf")
        assert len(ritagliato) == MAX_PDF_PAGES
        assert "pagina 1" in ritagliato[0].get_text()
        assert "pagina 40" in ritagliato[-1].get_text()
