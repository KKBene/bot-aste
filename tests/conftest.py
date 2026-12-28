"""
I test marcati `network` parlano con servizi reali (PVP, astalegale, LLM,
Supabase di produzione): sono lenti, consumano quote gratuite e cambiano
risultato col tempo, quindi di default si saltano. Così `pytest` resta
veloce e ripetibile, anche nella CI su GitHub.

    pytest                  # solo test offline
    RUN_NETWORK=1 pytest    # anche quelli che chiamano i servizi veri
"""
import os

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "network: chiama servizi esterni reali")


def pytest_collection_modifyitems(config, items):
    if os.getenv("RUN_NETWORK") == "1":
        return
    salta = pytest.mark.skip(reason="servizio esterno reale — RUN_NETWORK=1 per includerlo")
    for item in items:
        if "network" in item.keywords:
            item.add_marker(salta)
