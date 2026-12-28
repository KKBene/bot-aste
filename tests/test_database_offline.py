"""
Query del database verificate senza Supabase (client finto): cosa si chiede
alla tabella, non cosa risponde.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from unittest.mock import MagicMock, patch

import httpx
import pytest

import database as db


def _colonne_selezionate(funzione) -> set:
    client = MagicMock()
    client.table.return_value.select.return_value.eq.return_value.eq.return_value \
        .execute.return_value.data = []
    with patch.object(db, "get_client", return_value=client):
        funzione()
    select = client.table.return_value.select.call_args.args[0]
    return {c.strip() for c in select.split(",")}


def test_aste_da_analizzare_porta_i_campi_usati_dallo_step_3():
    # comune e indirizzo mancavano: cerca_perizia_astalegale riceveva None e
    # il recupero delle perizie che PVP non allega non scattava mai nel run.
    colonne = _colonne_selezionate(db.get_aste_da_analizzare)
    assert {"comune", "indirizzo_immobile", "prezzo_base",
            "link_perizia", "link_avviso_vendita", "categoria_localita"} <= colonne


def test_client_supabase_ha_un_timeout_reale():
    # senza un client httpx nostro postgrest-py non mette alcun timeout e una
    # connessione morta blocca il run per sempre
    with patch.object(db, "_client", None), patch.object(db, "create_client") as crea:
        db.get_client()
    opzioni = crea.call_args.kwargs["options"]
    assert opzioni.httpx_client.timeout.read == 30.0


def test_progetto_in_pausa_spiegato_in_chiaro():
    client = MagicMock()
    client.table.return_value.insert.return_value.execute.side_effect = \
        httpx.ConnectError("[Errno 8] nodename nor servname provided, or not known")
    risolti = {"supabase.com"}
    with patch.object(db, "get_client", return_value=client), \
         patch.object(db, "_host_risolve", side_effect=lambda h: h in risolti):
        with pytest.raises(RuntimeError, match="in pausa.*supabase.com/dashboard/project/"):
            db.start_run()


def test_errore_di_rete_generico_resta_tale():
    client = MagicMock()
    client.table.return_value.insert.return_value.execute.side_effect = httpx.ConnectError("timeout")
    with patch.object(db, "get_client", return_value=client), \
         patch.object(db, "_host_risolve", return_value=True):
        with pytest.raises(httpx.ConnectError):
            db.start_run()
