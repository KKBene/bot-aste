"""
Supabase database layer.
Tutte le operazioni CRUD sulle aste passano da qui.
"""
import json
import socket
import urllib.parse
from datetime import datetime
from typing import Optional

import httpx
from supabase import create_client, Client, ClientOptions
from config import SUPABASE_URL, SUPABASE_KEY

_client: Optional[Client] = None

# postgrest-py calcola un timeout di default ma crea la sessione httpx col
# parametro grezzo (None, verificato nel sorgente di postgrest 2.28-2.33): le
# richieste non scadono mai e una connessione morta bloccherebbe il run fino
# al timeout del job. Con un client nostro la richiesta fallisce dopo 30 s,
# l'errore si conta e il run prosegue.
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)


def get_client() -> Client:
    global _client
    if _client is None:
        _client = create_client(SUPABASE_URL, SUPABASE_KEY,
                                options=ClientOptions(httpx_client=httpx.Client(timeout=_TIMEOUT)))
    return _client


# ─────────────────────────────────────────────────────────────
# ASTE
# ─────────────────────────────────────────────────────────────

def get_codici_esistenti() -> set:
    """Restituisce tutti i codici asta già nel DB."""
    res = get_client().table("aste").select("codice").execute()
    return {r["codice"] for r in (res.data or [])}


def inserisci_asta(asta: dict) -> bool:
    """Inserisce un'asta nuova. Ritorna True se inserita, False se già esiste."""
    payload = {
        "codice": asta["codice"],
        "comune": asta.get("comune"),
        "prezzo_base": asta.get("prezzo_base"),
        "offerta_minima": asta.get("offerta_minima"),
        "indirizzo_immobile": asta.get("indirizzo_immobile"),
        "indirizzo_asta": asta.get("indirizzo_asta"),
        "tipologia": asta.get("tipologia"),
        "data_asta": asta.get("data_asta"),
        "termine_offerte": asta.get("termine_offerte"),
        "modalita_gara": asta.get("modalita_gara"),
        "descrizione": asta.get("descrizione"),
        "tribunale": asta.get("tribunale"),
        "numero_procedura": asta.get("numero_procedura"),
        "lotto": asta.get("lotto"),
        "link_dettaglio": asta.get("link_dettaglio"),
        "link_avviso_vendita": asta.get("link_avviso_vendita"),
        "link_perizia": asta.get("link_perizia"),
        "link_ordinanza": asta.get("link_ordinanza"),
        "link_planimetrie": asta.get("link_planimetrie"),
        "posizione_lat": asta.get("posizione_lat"),
        "posizione_lng": asta.get("posizione_lng"),
        "immagine_url": asta.get("immagine_url"),
        "sheet_type": asta.get("sheet_type", "residenziale"),
        "categoria_localita": asta.get("categoria_localita"),
        "tipologia_immobile": asta.get("tipologia_immobile"),
        # campi deterministici pre-riempiti dalla fonte quando disponibili (es.
        # PVP: impoStima, superficie, disponibilita). Per fonti che non li danno
        # restano None e verranno popolati dall'analisi PDF.
        "valore_mercato": asta.get("valore_mercato"),
        "superficie_mq": asta.get("superficie_mq"),
        "stato_occupazione": asta.get("stato_occupazione"),
        "scraping_date": datetime.now().isoformat(),
        "stato_annuncio": "attivo",
        "prima_vista": datetime.now().isoformat(),
        "ultima_vista": datetime.now().isoformat(),
        "prezzo_base_iniziale": asta.get("prezzo_base"),
    }
    try:
        get_client().table("aste").insert(payload).execute()
        return True
    except Exception as e:
        if "duplicate" in str(e).lower() or "unique" in str(e).lower():
            return False
        raise


# ─────────────────────────────────────────────────────────────
# CICLO DI VITA: prezzi e disponibilità
# ─────────────────────────────────────────────────────────────

def get_aste_attive() -> dict:
    """
    Mappa {codice: {prezzo_base, offerta_minima, comune}} delle aste attive.
    Usata per confrontare i prezzi e rilevare annunci spariti.
    """
    res = (
        get_client()
        .table("aste")
        .select("codice, comune, prezzo_base, offerta_minima")
        .eq("stato_annuncio", "attivo")
        .execute()
    )
    return {r["codice"]: r for r in (res.data or [])}


def _quasi_uguale(a, b, tol: float = 1.0) -> bool:
    """Confronto robusto tra prezzi (None-safe)."""
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= tol


def sincronizza_esistente(codice: str, prezzo_base, offerta_minima,
                          prezzo_base_db, offerta_db) -> bool:
    """
    Aggiorna un annuncio già esistente: segna 'ultima_vista' e, se il prezzo è
    cambiato, registra lo storico e incrementa numero_ribassi (se è un ribasso).
    Ritorna True se è stata registrata una variazione di prezzo.
    """
    client = get_client()
    update = {
        "ultima_vista": datetime.now().isoformat(),
        "stato_annuncio": "attivo",  # se era 'sparito' ed è riapparso, riattiva
    }

    variazione = not (_quasi_uguale(prezzo_base, prezzo_base_db)
                      and _quasi_uguale(offerta_minima, offerta_db))

    if variazione:
        # Registra l'osservazione nello storico
        client.table("prezzi_storico").insert({
            "codice": codice,
            "prezzo_base": prezzo_base,
            "offerta_minima": offerta_minima,
            "rilevato_il": datetime.now().isoformat(),
        }).execute()
        update["prezzo_base"] = prezzo_base
        update["offerta_minima"] = offerta_minima
        # Ribasso = il nuovo prezzo base è inferiore al precedente
        if prezzo_base is not None and prezzo_base_db is not None and prezzo_base < prezzo_base_db:
            res = client.table("aste").select("numero_ribassi").eq("codice", codice).execute()
            attuale = (res.data or [{}])[0].get("numero_ribassi") or 0
            update["numero_ribassi"] = attuale + 1

    client.table("aste").update(update).eq("codice", codice).execute()
    return variazione


def marca_sparite(codici: list) -> int:
    """
    Marca come 'sparito' (o 'venduto' se la data asta è passata) gli annunci che
    non sono più stati trovati nello scrape. Ritorna il numero di annunci marcati.
    """
    if not codici:
        return 0
    client = get_client()
    for codice in codici:
        # Se la data asta è passata, è probabilmente venduto; altrimenti ritirato
        res = client.table("aste").select("data_asta").eq("codice", codice).execute()
        data_asta = (res.data or [{}])[0].get("data_asta")
        nuovo_stato = "venduto" if _data_asta_passata(data_asta) else "sparito"
        client.table("aste").update({"stato_annuncio": nuovo_stato}).eq("codice", codice).execute()
    return len(codici)


def marca_scadute() -> int:
    """
    Igiene DB: marca 'venduto' le aste ancora 'attivo' la cui data asta è già
    passata. Rete di sicurezza oltre a marca_sparite (che dipende dal ri-vedere
    il comune nello scrape): un'asta la cui data è trascorsa non è più un'offerta
    valida per un investitore. Ritorna quante ne ha marcate.
    """
    client = get_client()
    res = (
        client.table("aste")
        .select("codice, data_asta")
        .eq("stato_annuncio", "attivo")
        .execute()
    )
    scadute = [r["codice"] for r in (res.data or []) if _data_asta_passata(r.get("data_asta"))]
    for codice in scadute:
        client.table("aste").update({"stato_annuncio": "venduto"}).eq("codice", codice).execute()
    return len(scadute)


def marca_fuori_zona(codici: list) -> int:
    """
    Toglie dal giro gli annunci di comuni non seguiti: non verrebbero mai più
    rivisti dallo scrape, quindi resterebbero 'attivo' (e nel report) per
    sempre. Stato distinto da sparito/venduto: non dice nulla sull'asta.
    """
    if not codici:
        return 0
    get_client().table("aste").update({"stato_annuncio": "fuori_zona"}).in_("codice", codici).execute()
    return len(codici)


def _data_asta_passata(data_asta: Optional[str]) -> bool:
    """True se la data asta (formato 'DD/MM/YYYY ...') è già passata."""
    if not data_asta:
        return False
    import re
    m = re.search(r"(\d{1,2})/(\d{1,2})/(\d{4})", str(data_asta))
    if not m:
        return False
    try:
        g, mese, anno = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return datetime(anno, mese, g).date() < datetime.now().date()
    except ValueError:
        return False


def get_storico_prezzi(codice: str) -> list:
    """Storico delle variazioni di prezzo di un annuncio (cronologico)."""
    res = (
        get_client()
        .table("prezzi_storico")
        .select("*")
        .eq("codice", codice)
        .order("rilevato_il")
        .execute()
    )
    return res.data or []


def aggiorna_analisi_pdf(codice: str, dati: dict):
    get_client().table("aste").update({
        "stato_occupazione": dati.get("stato_occupazione"),
        "occupazione_opponibile": dati.get("occupazione_opponibile"),
        "costi_sanatoria": dati.get("costi_sanatoria"),
        "superficie_mq": dati.get("superficie_mq"),
        "stato_manutentivo": dati.get("stato_manutentivo"),
        "piano_ascensore": dati.get("piano_ascensore"),
        "distanza_stazione_km": dati.get("distanza_stazione_km"),
        "qualita_posizione": dati.get("qualita_posizione"),
        "valore_mercato": dati.get("valore_mercato"),
        "spese_condominiali_arretrate": dati.get("spese_condominiali_arretrate"),
        "spese_condominiali_annue": dati.get("spese_condominiali_annue"),
        "spese_straordinarie_deliberate": dati.get("spese_straordinarie_deliberate"),
        "rendita_catastale": dati.get("rendita_catastale"),
        "canone_locazione_annuo": dati.get("canone_locazione_annuo"),
        "pertinenze": dati.get("pertinenze"),
        "quota_proprieta": dati.get("quota_proprieta"),
        "categoria_catastale": dati.get("categoria_catastale"),
        "anno_costruzione": dati.get("anno_costruzione"),
        "classe_energetica": dati.get("classe_energetica"),
        "tipologia_immobile": dati.get("tipologia_immobile"),
        "note_critiche": dati.get("note_critiche"),
        "analisi_pdf": True,
        "data_analisi": datetime.now().isoformat(),
    }).eq("codice", codice).execute()


def aggiorna_coordinate(codice: str, lat: float, lng: float):
    """Salva le coordinate ricavate per geocoding (vedi main STEP 4)."""
    get_client().table("aste").update(
        {"posizione_lat": lat, "posizione_lng": lng}).eq("codice", codice).execute()


def aggiorna_valore_mercato(codice: str, valore):
    get_client().table("aste").update({"valore_mercato": valore}).eq("codice", codice).execute()


def aggiorna_quota(codice: str, quota: str):
    get_client().table("aste").update({"quota_proprieta": quota}).eq("codice", codice).execute()


def aggiorna_link_perizia(codice: str, link: str):
    """Salva una perizia recuperata da una fonte di riserva (vedi main STEP 3)."""
    get_client().table("aste").update({"link_perizia": link}).eq("codice", codice).execute()


def aggiorna_score(codice: str, score: float, breakdown: dict):
    get_client().table("aste").update({
        "score": score,
        "score_breakdown": breakdown,
    }).eq("codice", codice).execute()


def get_aste_senza_analisi() -> list:
    """Aste con link_perizia ma senza analisi PDF completata."""
    res = (
        get_client()
        .table("aste")
        .select("codice, link_perizia")
        .eq("analisi_pdf", False)
        .not_.is_("link_perizia", "null")
        .neq("link_perizia", "")
        .execute()
    )
    return res.data or []


def get_aste_da_analizzare() -> list:
    """
    Aste attive senza analisi PDF che hanno ALMENO un documento analizzabile
    (perizia o, in mancanza, avviso di vendita). Ritorna anche i campi
    deterministici PVP e il prezzo base, per il merge che li preserva.
    L'avviso è un fallback valido: contiene occupazione/superficie/valore/catasto.
    """
    res = (
        get_client()
        .table("aste")
        .select("codice, link_perizia, link_avviso_vendita, link_dettaglio, "
                "prezzo_base, valore_mercato, superficie_mq, stato_occupazione, "
                "comune, indirizzo_immobile, categoria_localita, descrizione")
        .eq("analisi_pdf", False)
        .eq("stato_annuncio", "attivo")
        .execute()
    )
    out = []
    for r in (res.data or []):
        if r.get("link_perizia") or r.get("link_avviso_vendita"):
            out.append(r)
    return out


def get_aste_senza_score() -> list:
    """Aste senza score calcolato."""
    res = (
        get_client()
        .table("aste")
        .select("*")
        .is_("score", "null")
        .execute()
    )
    return res.data or []


def get_aste_attive_complete() -> list:
    """Record completi delle aste attive (per il ricalcolo dello score)."""
    res = (
        get_client()
        .table("aste")
        .select("*")
        .eq("stato_annuncio", "attivo")
        .execute()
    )
    return res.data or []


def get_aste_da_notificare(min_score: float, limit: int) -> list:
    """Top aste non ancora notificate, ordinate per score decrescente."""
    res = (
        get_client()
        .table("aste")
        .select("*")
        .eq("notificato", False)
        .eq("stato_annuncio", "attivo")     # mai notificare venduti/spariti
        .not_.is_("score", "null")
        .gte("score", min_score)
        .order("score", desc=True)
        .limit(limit)
        .execute()
    )
    return res.data or []


def segna_notificate(codici: list):
    """
    Marca le aste come notificate e salva il prezzo al momento della notifica:
    serve per rilevare se in futuro il prezzo cala in modo significativo
    (→ get_aste_ribassate_da_notificare per la re-notifica).
    """
    c = get_client()
    for codice in codici:
        res = c.table("aste").select("prezzo_base").eq("codice", codice).execute()
        prezzo = (res.data or [{}])[0].get("prezzo_base")
        c.table("aste").update({
            "notificato": True,
            "prezzo_ultima_notifica": prezzo,
        }).eq("codice", codice).execute()


def get_aste_ribassate_da_notificare(soglia_pct: float = 5.0) -> list:
    """
    Aste già notificate il cui prezzo_base è calato di almeno `soglia_pct`%
    rispetto al prezzo registrato al momento dell'ultima notifica.
    """
    # filtro lato Python (Supabase non supporta confronti tra colonne nelle query REST)
    res = (
        get_client()
        .table("aste")
        .select("*")
        .eq("notificato", True)
        .eq("stato_annuncio", "attivo")
        .not_.is_("prezzo_ultima_notifica", "null")
        .not_.is_("prezzo_base", "null")
        .execute()
    )
    out = []
    fattore = 1.0 - soglia_pct / 100.0
    for r in (res.data or []):
        try:
            cur = float(r["prezzo_base"])
            prec = float(r["prezzo_ultima_notifica"])
        except (TypeError, ValueError):
            continue
        if prec > 0 and cur < prec * fattore:
            r["_ribasso_da"] = prec
            r["_ribasso_pct"] = round((prec - cur) / prec * 100, 1)
            out.append(r)
    return out


# ─────────────────────────────────────────────────────────────
# RUNS (log esecuzioni)
# ─────────────────────────────────────────────────────────────

def _host_risolve(host: str) -> bool:
    try:
        socket.gethostbyname(host)
        return True
    except OSError:
        return False


def start_run() -> str:
    """Prima scrittura del run: se il DB non risponde, dice perché in chiaro."""
    try:
        res = get_client().table("runs").insert({
            "started_at": datetime.now().isoformat(),
            "status": "running",
        }).execute()
    except httpx.ConnectError as e:
        # Il piano gratuito mette in pausa i progetti dopo una settimana senza
        # attività e il loro dominio smette di risolversi (successo a novembre
        # 2026, dopo settimane di job cloud fermi). L'errore grezzo
        # "nodename nor servname provided" su Telegram non direbbe nulla.
        host = urllib.parse.urlparse(SUPABASE_URL).hostname or ""
        if host and not _host_risolve(host) and _host_risolve("supabase.com"):
            progetto = host.split(".")[0]
            raise RuntimeError(
                "Database Supabase in pausa per inattività (piano gratuito): "
                f"riattivalo da https://supabase.com/dashboard/project/{progetto}") from e
        raise
    return res.data[0]["id"]


def end_run(run_id: str, status: str, nuovi: int, pdf: int, errori: int):
    get_client().table("runs").update({
        "finished_at": datetime.now().isoformat(),
        "status": status,
        "nuovi_annunci": nuovi,
        "pdf_analizzati": pdf,
        "errori": errori,
    }).eq("id", run_id).execute()
