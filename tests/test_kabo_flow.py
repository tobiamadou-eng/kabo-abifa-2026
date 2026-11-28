"""Tests E2E Backend KABO : Flux 4+1, Règle 5 cartons, Anti-fraude QR, Arithmétique Option A & WebSockets."""

import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from backend.main import app


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_kabo.db"
    os.environ["KABO_DB_PATH"] = str(db_file)
    with TestClient(app) as test_client:
        yield test_client
    os.environ.pop("KABO_DB_PATH", None)


def test_pwa_pages_and_static_assets(client: TestClient):
    for route in ("/", "/demo", "/client", "/grossiste", "/chauffeur", "/relais", "/admin"):
        resp = client.get(route)
        assert resp.status_code == 200, f"Route {route} devrait répondre 200"

    assert client.get("/health").json()["status"] == "ok"
    assert client.get("/shared/kabo.js").status_code == 200
    assert client.get("/shared/manifest.json").status_code == 200


def test_full_e2e_4_plus_1_and_option_a_arithmetic(client: TestClient):
    with client.websocket_connect("/ws/live?role=admin") as ws:
        # 1. Client consulte les pools de Maman Grâce (pool-live-01 est à 3/4)
        relais_list = client.get("/api/relais").json()
        assert len(relais_list) >= 2

        pools_resp = client.get("/api/relais/rel-001/pools").json()
        assert pools_resp["relais"]["id"] == "rel-001"
        live_pool = next(p for p in pools_resp["pools_ouverts"] if p["pool_id"] == "pool-live-01")
        assert live_pool["parts_reservees"] == 3
        assert live_pool["places_restantes"] == 1
        assert live_pool["jauge_pourcentage"] == 75

        # 2. Règle stricte des 5 cartons : à 4/5, le Chauffeur ne peut pas démarrer
        blocked_start = client.post(
            "/api/chauffeur/tournees/tour-agori-01/demarrer",
            json={"photo_controle_prise_en_charge": "mock-ok"},
        )
        assert blocked_start.status_code == 400

        # 3. Client Nadia rejoint la 4e part (MoMo) -> passage à 4/4 + auto-ouverture pool suivant
        join_resp = client.post(
            "/api/pools/pool-live-01/rejoindre",
            json={
                "client_nom": "Nadia T.",
                "client_telephone": "+229 97 88 44 11",
                "moyen_paiement": "MTN_MOMO",
            },
        )
        assert join_resp.status_code == 201
        join_data = join_resp.json()
        assert join_data["code_lot"] == "LOT D"
        assert join_data["statut_pool"] == "COMPLET_A_PREPARER"
        assert len(join_data["code_secret_secours"]) == 6
        nadia_part_id = join_data["part_id"]
        nadia_qr = join_data["qr_token_hash"]

        ws_evt_1 = ws.receive_json()
        assert ws_evt_1["event"] == "POOL_UPDATED"
        assert ws_evt_1["pool_id"] == "pool-live-01"

        # Vérifie auto-ouverture d'un nouveau pool OUVERT 0/4 pour prod-spag-01
        pools_after = client.get("/api/relais/rel-001/pools").json()
        open_spag = [p for p in pools_after["pools_ouverts"] if p["produit_id"] == "prod-spag-01"]
        assert len(open_spag) == 1
        assert open_spag[0]["parts_reservees"] == 0

        # Anti double réservation sur pool déjà complet
        dup_join = client.post(
            "/api/pools/pool-live-01/rejoindre",
            json={"client_nom": "Intrusion", "client_telephone": "+229 90 00 00 00", "moyen_paiement": "MTN_MOMO"},
        )
        assert dup_join.status_code == 409

        # Vérifie GET /api/parts/{part_id}
        part_info = client.get(f"/api/parts/{nadia_part_id}").json()
        assert part_info["code_lot"] == "LOT D"
        assert part_info["statut_part"] == "PAYEE_CONFIRMEE"
        assert part_info["relais_nom"] == "Boutique Maman Grâce"

        # 4. Grossiste voit pool-live-01 à préparer et valide le carton scellé (6 800 F)
        gros_dash = client.get("/api/grossiste/gros-001/dashboard").json()
        assert gros_dash["solde_encaisse_fcfa"] == 27200
        assert any(c["pool_id"] == "pool-live-01" for c in gros_dash["cartons_a_preparer"])

        prep_resp = client.post("/api/grossiste/pools/pool-live-01/preparer")
        assert prep_resp.status_code == 200
        assert prep_resp.json()["nombre_cartons_tournee"] == 5
        assert prep_resp.json()["statut_tournee"] == "PRETE_DEPART"
        assert ws.receive_json()["event"] == "CARTON_PRET_GROSSISTE"

        gros_dash_after = client.get("/api/grossiste/gros-001/dashboard").json()
        assert gros_dash_after["solde_encaisse_fcfa"] == 34000

        # 5. Chauffeur démarre la tournée de 5 cartons et signale son arrivée
        tournees = client.get("/api/chauffeur/tournees").json()
        assert tournees[0]["nombre_cartons"] == 5
        assert tournees[0]["statut"] == "PRETE_DEPART"

        start_resp = client.post(
            "/api/chauffeur/tournees/tour-agori-01/demarrer",
            json={"photo_controle_prise_en_charge": "mock-ok-kpota"},
        )
        assert start_resp.status_code == 200
        assert ws.receive_json()["event"] == "TOURNEE_DEMARREE"

        arrive_resp = client.post("/api/chauffeur/tournees/tour-agori-01/arriver-relais")
        assert arrive_resp.status_code == 200
        assert ws.receive_json()["event"] == "TOURNEE_ARRIVEE_RELAIS"

        # Scan refusé avant réception contradictoire au comptoir
        early_scan = client.post(
            "/api/relais/scan-retrait",
            json={"relais_id": "rel-001", "qr_token_hash": nadia_qr, "code_secret_secours": None},
        )
        assert early_scan.status_code == 400

        # 6. Commerçante Maman Grâce valide la réception contradictoire
        rec_resp = client.post("/api/relais/rel-001/recevoir-tournee/tour-agori-01")
        assert rec_resp.status_code == 200
        assert ws.receive_json()["event"] == "TOURNEE_LIVREE_RELAIS"

        # 7. Scan QR irrévocable de Nadia (+100 FCFA) + blocage anti-double scan
        scan_resp = client.post(
            "/api/relais/scan-retrait",
            json={"relais_id": "rel-001", "qr_token_hash": nadia_qr, "code_secret_secours": None},
        )
        assert scan_resp.status_code == 200
        sdata = scan_resp.json()
        assert sdata["action"] == "LOT_REMIS_AVEC_SUCCES"
        assert sdata["commission_debloquee"] == 100
        assert sdata["nouveau_solde_wallet"] == 1300
        assert ws.receive_json()["event"] == "RETRAIT_VALIDE"

        # Double scan bloqué
        dup_scan = client.post(
            "/api/relais/scan-retrait",
            json={"relais_id": "rel-001", "qr_token_hash": nadia_qr, "code_secret_secours": None},
        )
        assert dup_scan.status_code == 409

        # Fallback code secret 6 chiffres (Amina Z. = 124578)
        code_scan = client.post(
            "/api/relais/scan-retrait",
            json={"relais_id": "rel-001", "qr_token_hash": None, "code_secret_secours": "124578"},
        )
        assert code_scan.status_code == 200
        assert code_scan.json()["nouveau_solde_wallet"] == 1400
        assert ws.receive_json()["event"] == "RETRAIT_VALIDE"

        # 8. Audit Financier Option A & Métriques M+1
        metriques = client.get("/api/admin/metriques-m1").json()
        proj = metriques["projection_m1"]
        assert (
            proj["paiements_grossistes_fcfa"]
            + proj["courses_transporteurs_fcfa"]
            + proj["commissions_relais_fcfa"]
            + proj["frais_operateurs_momo_fcfa"]
            + proj["fonds_reserve_avaries_fcfa"]
            + proj["benefice_net_pur_kabo_fcfa"]
            == proj["volume_financier_total_fcfa"]
            == 8000000
        )
        assert proj["benefice_net_pur_kabo_fcfa"] == 250000
        assert proj["fonds_reserve_avaries_fcfa"] == 30000
        assert proj["marge_residuelle_avant_reserve_fcfa"] == 280000

        live = metriques["reel_temps_live"]
        # 5 cartons complets (40 000) + 1 part savon rel-001 (2 000) + 2 parts zogbadjè (4 000) = 46 000 F
        assert live["encaissements_clients_fcfa"] == 46000
        assert live["paiements_grossistes_fcfa"] == 34000
        assert live["remunerations_tricycle_fcfa"] == 2000
        assert live["commissions_relais_debloquees_fcfa"] == 200
        assert live["benefice_net_pur_kabo_fcfa"] == 1250
        assert live["fonds_reserve_avaries_disponible_fcfa"] == 150


def test_stock_toggle_litige_timeout_and_reset(client: TestClient):
    # Toggle rupture sur Savon bloque de nouveaux achats
    t_resp = client.post("/api/grossiste/produits/prod-savon-01/toggle-stock")
    assert t_resp.status_code == 200
    assert t_resp.json()["stock_disponible"] == 0

    blocked_join = client.post(
        "/api/pools/pool-live-02/rejoindre",
        json={"client_nom": "Test Rupture", "client_telephone": "+229 91 00 00 00", "moyen_paiement": "MTN_MOMO"},
    )
    assert blocked_join.status_code == 409

    # Simulation H-4
    h4 = client.post("/api/admin/simuler-timeout-h4")
    assert h4.status_code == 200
    assert h4.json()["action"] == "ALERTE_H4_ENVOYEE"

    # Litige & indemnisation
    litige = client.post(
        "/api/relais/signaler-litige",
        json={
            "relais_id": "rel-001",
            "part_id": "part-02",
            "motif": "degat_eaux",
            "description": "Paquet mouillé constaté au comptoir",
        },
    )
    assert litige.status_code == 200
    overview = client.get("/api/admin/overview").json()
    assert overview["kpis"]["litiges_actifs"] == 1

    indem = client.post("/api/admin/litiges/part-02/indemniser")
    assert indem.status_code == 200
    assert indem.json()["montant_indemnise"] == 2000

    # Reset Démo restaure l'état initial
    reset_resp = client.post("/api/admin/reset-demo")
    assert reset_resp.status_code == 200
    pools_after_reset = client.get("/api/relais/rel-001/pools").json()
    live_pool = next(p for p in pools_after_reset["pools_ouverts"] if p["pool_id"] == "pool-live-01")
    assert live_pool["parts_reservees"] == 3
    relais_dash = client.get("/api/relais/rel-001/dashboard").json()
    assert relais_dash["solde_wallet_commissions"] == 1200
