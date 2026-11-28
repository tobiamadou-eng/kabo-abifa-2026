"""Logique métier KABO, transactions atomiques Option A, QR tokens & H-4 TTL."""

from datetime import datetime, timedelta, timezone
import hashlib
import math
import secrets
import sqlite3
from typing import Any, Dict, List, Optional, Tuple
import uuid

from fastapi import HTTPException

from backend.database import atomic_tx, init_db, read_conn
from backend.schemas import (
    DemarrerTourneeRequest,
    RejoindrePoolRequest,
    ScanRetraitRequest,
    SignalerLitigeRequest,
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> datetime:
    cleaned = ts.replace("Z", "+00:00")
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _hours_left(expire_at: str) -> int:
    delta = _parse_iso(expire_at) - datetime.now(timezone.utc)
    return max(0, math.ceil(delta.total_seconds() / 3600))


def _log_event(conn: sqlite3.Connection, acteur: str, action: str, details: str) -> None:
    conn.execute(
        "INSERT INTO evenements_flux (id, acteur, action, details, created_at) VALUES (?, ?, ?, ?, ?)",
        (f"evt-{uuid.uuid4().hex[:10]}", acteur, action, details, _now_iso()),
    )


def _log_audit(
    conn: sqlite3.Connection,
    ref: str,
    mouvement: str,
    montant: int,
    dc: str,
    description: str,
) -> None:
    conn.execute(
        """
        INSERT INTO transactions_audit (id, reference_entite, type_mouvement, montant, debit_credit, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (f"tx-{uuid.uuid4().hex[:10]}", ref, mouvement, montant, dc, description, _now_iso()),
    )


def _generate_unique_secret_code(conn: sqlite3.Connection) -> str:
    for _ in range(25):
        candidate = str(secrets.randbelow(900000) + 100000)
        exists = conn.execute(
            "SELECT 1 FROM parts_commandes WHERE code_secret_secours = ? AND statut != 'RETIREE_AU_COMPTOIR'",
            (candidate,),
        ).fetchone()
        if not exists:
            return candidate
    return str(secrets.randbelow(900000) + 100000)


# =========================================================================
# CLIENT
# =========================================================================

def list_relais() -> List[Dict[str, Any]]:
    with read_conn() as conn:
        rows = conn.execute(
            "SELECT id, nom_commerce, nom_gerant, quartier, repere_visuel, telephone FROM relais WHERE actif = 1 ORDER BY id"
        ).fetchall()
        return [dict(r) for r in rows]


def get_relais_pools(relais_id: str) -> Dict[str, Any]:
    with read_conn() as conn:
        relais_row = conn.execute(
            "SELECT id, nom_commerce, nom_gerant, quartier, repere_visuel FROM relais WHERE id = ? AND actif = 1",
            (relais_id,),
        ).fetchone()
        if not relais_row:
            raise HTTPException(status_code=404, detail=f"Point relais '{relais_id}' introuvable.")

        pools_rows = conn.execute(
            """
            SELECT p.*, pr.designation AS produit_nom, pr.format_packaging, pr.unites_par_part,
                   pr.unite_label, pr.prix_part_client, pr.prix_detail_reference, pr.stock_disponible
            FROM pools_cartons p
            JOIN produits pr ON pr.id = p.produit_id
            WHERE p.relais_id = ?
              AND p.statut IN ('OUVERT', 'COMPLET_A_PREPARER', 'PRET_ENLEVEMENT', 'EN_LIVRAISON', 'DISPONIBLE_AU_RELAIS')
            ORDER BY CASE WHEN p.statut = 'OUVERT' THEN 0 ELSE 1 END, p.parts_reservees DESC, p.created_at ASC
            """,
            (relais_id,),
        ).fetchall()

        pools_ouverts: List[Dict[str, Any]] = []
        pools_suivi: List[Dict[str, Any]] = []

        for p in pools_rows:
            part_rows = conn.execute(
                """
                SELECT code_lot_physique AS code_lot, client_nom, statut
                FROM parts_commandes
                WHERE pool_id = ?
                ORDER BY code_lot_physique ASC
                """,
                (p["id"],),
            ).fetchall()

            parts_total = int(p["parts_total"])
            parts_res = int(p["parts_reservees"])
            prix_part = int(p["prix_part_client"])
            prix_ref = int(p["prix_detail_reference"])

            item = {
                "pool_id": p["id"],
                "produit_id": p["produit_id"],
                "produit_nom": p["produit_nom"],
                "format_part": f"{p['unites_par_part']} {p['unite_label']}",
                "unites_par_part": int(p["unites_par_part"]),
                "prix_part": prix_part,
                "prix_normal_boutique": prix_ref,
                "economie_immediate": max(0, prix_ref - prix_part),
                "parts_total": parts_total,
                "parts_reservees": parts_res,
                "places_restantes": max(0, parts_total - parts_res),
                "jauge_pourcentage": int(round((parts_res / parts_total) * 100)) if parts_total else 0,
                "statut": p["statut"],
                "stock_disponible": int(p["stock_disponible"]),
                "expire_at": p["expire_at"],
                "expire_dans_heures": _hours_left(p["expire_at"]),
                "participants": [dict(pr) for pr in part_rows],
            }

            if p["statut"] == "OUVERT":
                pools_ouverts.append(item)
            else:
                pools_suivi.append(item)

        return {
            "relais": dict(relais_row),
            "pools_ouverts": pools_ouverts,
            "pools_suivi": pools_suivi,
        }


def rejoindre_pool(pool_id: str, payload: RejoindrePoolRequest) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    lot_labels = ["LOT A", "LOT B", "LOT C", "LOT D"]

    with atomic_tx() as conn:
        pool = conn.execute(
            """
            SELECT p.*, pr.designation AS produit_nom, pr.prix_part_client, pr.stock_disponible,
                   r.nom_commerce AS relais_nom
            FROM pools_cartons p
            JOIN produits pr ON pr.id = p.produit_id
            JOIN relais r ON r.id = p.relais_id
            WHERE p.id = ?
            """,
            (pool_id,),
        ).fetchone()

        if not pool:
            raise HTTPException(status_code=404, detail="Pool introuvable.")
        if int(pool["stock_disponible"]) == 0:
            raise HTTPException(status_code=409, detail="Produit temporairement en rupture chez le grossiste.")
        if pool["statut"] != "OUVERT" or int(pool["parts_reservees"]) >= int(pool["parts_total"]):
            raise HTTPException(status_code=409, detail="Ce carton est déjà complet (4/4) ou fermé.")

        new_reserved = int(pool["parts_reservees"]) + 1
        code_lot = lot_labels[new_reserved - 1] if new_reserved <= len(lot_labels) else f"LOT {new_reserved}"

        part_id = f"part-{uuid.uuid4().hex[:8]}"
        now_str = _now_iso()
        digest = hashlib.sha256(
            f"{pool_id}:{payload.client_telephone}:{now_str}:{secrets.token_hex(8)}".encode("utf-8")
        ).hexdigest()[:10]
        qr_token_hash = f"KABO-RETRAIT-{pool['relais_id']}-{part_id}-{digest}"
        code_secret = _generate_unique_secret_code(conn)
        montant_paye = int(pool["prix_part_client"])

        conn.execute(
            """
            INSERT INTO parts_commandes (
                id, pool_id, client_nom, client_telephone, moyen_paiement, montant_paye,
                code_lot_physique, statut, reference_paiement_momo, qr_token_hash,
                code_secret_secours, date_paiement, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'PAYEE_CONFIRMEE', ?, ?, ?, ?, ?)
            """,
            (
                part_id,
                pool_id,
                payload.client_nom,
                payload.client_telephone,
                payload.moyen_paiement,
                montant_paye,
                code_lot,
                f"MOMO-{uuid.uuid4().hex[:8].upper()}",
                qr_token_hash,
                code_secret,
                now_str,
                now_str,
            ),
        )

        # Comptabilité Option A immédiate sur la part (2 000 F encaissés, 30 F frais MoMo 1,5%)
        _log_audit(
            conn,
            part_id,
            "ENCAISSEMENT_MOMO_CLIENT",
            montant_paye,
            "CR",
            f"Paiement {payload.moyen_paiement} {payload.client_nom} ({code_lot} - {pool_id})",
        )
        _log_audit(
            conn,
            part_id,
            "FRAIS_MOMO_OPERATEUR",
            30,
            "DB",
            f"Frais opérateur MoMo 1,5% sur {part_id}",
        )

        is_complete = new_reserved >= int(pool["parts_total"])
        new_pool_status = "COMPLET_A_PREPARER" if is_complete else "OUVERT"

        conn.execute(
            "UPDATE pools_cartons SET parts_reservees = ?, statut = ? WHERE id = ?",
            (new_reserved, new_pool_status, pool_id),
        )

        if is_complete:
            # Carton complet : 8 000 F réunis -> on provisionne Réserve Avaries (30 F) + Marge Nette Pure KABO (250 F)
            _log_audit(conn, pool_id, "PROVISION_FONDS_AVARIE", 30, "CR", f"Provision réserve avaries 30 F ({pool_id})")
            _log_audit(conn, pool_id, "MARGE_NETTE_KABO", 250, "CR", f"Marge nette pure KABO 250 F ({pool_id})")

            # Auto-ouverture du pool suivant (0/4) si produit en stock et pas d'autre pool ouvert
            other_open = conn.execute(
                "SELECT 1 FROM pools_cartons WHERE relais_id = ? AND produit_id = ? AND statut = 'OUVERT'",
                (pool["relais_id"], pool["produit_id"]),
            ).fetchone()
            if not other_open and int(pool["stock_disponible"]) == 1:
                next_pool_id = f"pool-{uuid.uuid4().hex[:6]}"
                expire_next = (datetime.now(timezone.utc) + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
                conn.execute(
                    """
                    INSERT INTO pools_cartons (id, relais_id, produit_id, statut, parts_total, parts_reservees, expire_at, created_at)
                    VALUES (?, ?, ?, 'OUVERT', ?, 0, ?, ?)
                    """,
                    (next_pool_id, pool["relais_id"], pool["produit_id"], int(pool["parts_total"]), expire_next, now_str),
                )

            msg_ws = f"{payload.client_nom} a pris la 4e part — {pool['produit_nom']} COMPLET (4/4) chez {pool['relais_nom']} !"
            msg_resp = "Paiement MoMo confirmé. Carton complet (4/4) envoyé au grossiste !"
        else:
            msg_ws = f"{payload.client_nom} a rejoint {pool['produit_nom']} ({new_reserved}/{pool['parts_total']}) chez {pool['relais_nom']}."
            msg_resp = f"Paiement MoMo confirmé ({new_reserved}/{pool['parts_total']} parts réservées)."

        _log_event(conn, "client", "POOL_REJOINT", msg_ws)

        response = {
            "success": True,
            "part_id": part_id,
            "pool_id": pool_id,
            "code_lot": code_lot,
            "qr_token_hash": qr_token_hash,
            "code_secret_secours": code_secret,
            "relais_nom": pool["relais_nom"],
            "statut_pool": new_pool_status,
            "statut_part": "PAYEE_CONFIRMEE",
            "message": msg_resp,
        }
        ws_event = {
            "event": "POOL_UPDATED",
            "timestamp": now_str,
            "acteur": "client",
            "pool_id": pool_id,
            "tournee_id": pool["tournee_livraison_id"],
            "relais_id": pool["relais_id"],
            "message": msg_ws,
        }
        return response, ws_event


def get_part_details(part_id: str) -> Dict[str, Any]:
    with read_conn() as conn:
        row = conn.execute(
            """
            SELECT pc.id AS part_id, pc.pool_id, pc.montant_paye, pc.code_lot_physique AS code_lot,
                   pc.qr_token_hash, pc.code_secret_secours, pc.statut AS statut_part,
                   pc.date_paiement, pc.date_retrait,
                   p.statut AS statut_pool, p.relais_id,
                   pr.designation AS produit_nom, pr.unites_par_part, pr.unite_label,
                   r.nom_commerce AS relais_nom, r.repere_visuel AS relais_repere
            FROM parts_commandes pc
            JOIN pools_cartons p ON p.id = pc.pool_id
            JOIN produits pr ON pr.id = p.produit_id
            JOIN relais r ON r.id = p.relais_id
            WHERE pc.id = ?
            """,
            (part_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Ticket introuvable.")
        return {
            "part_id": row["part_id"],
            "pool_id": row["pool_id"],
            "produit_nom": row["produit_nom"],
            "format_part": f"{row['unites_par_part']} {row['unite_label']}",
            "unites_par_part": int(row["unites_par_part"]),
            "montant_paye": int(row["montant_paye"]),
            "code_lot": row["code_lot"],
            "qr_token_hash": row["qr_token_hash"],
            "code_secret_secours": row["code_secret_secours"],
            "statut_part": row["statut_part"],
            "statut_pool": row["statut_pool"],
            "relais_id": row["relais_id"],
            "relais_nom": row["relais_nom"],
            "relais_repere": row["relais_repere"],
            "date_paiement": row["date_paiement"],
            "date_retrait": row["date_retrait"],
        }


# =========================================================================
# GROSSISTE
# =========================================================================

def get_grossiste_dashboard(grossiste_id: str) -> Dict[str, Any]:
    with read_conn() as conn:
        gros = conn.execute("SELECT * FROM grossistes WHERE id = ?", (grossiste_id,)).fetchone()
        if not gros:
            raise HTTPException(status_code=404, detail="Grossiste introuvable.")

        def _fetch_cartons(statut: str) -> List[Dict[str, Any]]:
            rows = conn.execute(
                """
                SELECT p.id AS pool_id, pr.designation AS produit_nom, pr.format_packaging,
                       r.nom_commerce AS relais_nom, r.quartier, p.statut,
                       pr.prix_gros_carton, p.tournee_livraison_id AS tournee_id
                FROM pools_cartons p
                JOIN produits pr ON pr.id = p.produit_id
                JOIN relais r ON r.id = p.relais_id
                WHERE pr.grossiste_id = ? AND p.statut = ?
                ORDER BY p.created_at DESC
                """,
                (grossiste_id, statut),
            ).fetchall()
            return [dict(r) for r in rows]

        produits = conn.execute(
            """
            SELECT id, designation, format_packaging, prix_gros_carton, stock_disponible
            FROM produits
            WHERE grossiste_id = ? AND actif = 1
            ORDER BY id
            """,
            (grossiste_id,),
        ).fetchall()

        return {
            "grossiste": dict(gros),
            "solde_encaisse_fcfa": int(gros["solde_encaisse_fcfa"]),
            "cartons_a_preparer": _fetch_cartons("COMPLET_A_PREPARER"),
            "cartons_prets": _fetch_cartons("PRET_ENLEVEMENT"),
            "produits": [dict(p) for p in produits],
        }


def _get_or_create_active_tournee(conn: sqlite3.Connection, relais_id: str) -> sqlite3.Row:
    tournee = conn.execute(
        """
        SELECT * FROM tournees_transport
        WHERE relais_id = ? AND statut IN ('EN_CONSTITUTION', 'PRETE_DEPART')
        ORDER BY created_at ASC LIMIT 1
        """,
        (relais_id,),
    ).fetchone()
    if tournee:
        return tournee

    new_tid = f"tour-{uuid.uuid4().hex[:6]}"
    conn.execute(
        """
        INSERT INTO tournees_transport (
            id, relais_id, transporteur_nom, transporteur_telephone, vehicule_immatriculation,
            nombre_cartons, minimum_requis, remuneration_totale, statut, arrivee_signalee, created_at
        ) VALUES (?, ?, 'Moussa K.', '+229 64 55 77 88', 'BJ-TRI-402', 0, 5, 2000, 'EN_CONSTITUTION', 0, ?)
        """,
        (new_tid, relais_id, _now_iso()),
    )
    return conn.execute("SELECT * FROM tournees_transport WHERE id = ?", (new_tid,)).fetchone()


def preparer_carton_grossiste(pool_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        pool = conn.execute(
            """
            SELECT p.*, pr.grossiste_id, pr.designation AS produit_nom, pr.prix_gros_carton, r.nom_commerce AS relais_nom
            FROM pools_cartons p
            JOIN produits pr ON pr.id = p.produit_id
            JOIN relais r ON r.id = p.relais_id
            WHERE p.id = ?
            """,
            (pool_id,),
        ).fetchone()
        if not pool:
            raise HTTPException(status_code=404, detail="Carton introuvable.")
        if pool["statut"] != "COMPLET_A_PREPARER":
            raise HTTPException(status_code=409, detail=f"Action invalide : statut actuel '{pool['statut']}'.")

        tournee = _get_or_create_active_tournee(conn, pool["relais_id"])
        new_nb = int(tournee["nombre_cartons"]) + 1
        min_req = int(tournee["minimum_requis"])
        new_t_statut = "PRETE_DEPART" if new_nb >= min_req else "EN_CONSTITUTION"
        new_remun = max(2000, new_nb * 400)

        conn.execute(
            "UPDATE pools_cartons SET statut = 'PRET_ENLEVEMENT', tournee_livraison_id = ? WHERE id = ?",
            (tournee["id"], pool_id),
        )
        conn.execute(
            "UPDATE tournees_transport SET nombre_cartons = ?, statut = ?, remuneration_totale = ? WHERE id = ?",
            (new_nb, new_t_statut, new_remun, tournee["id"]),
        )

        prix_gros = int(pool["prix_gros_carton"])
        conn.execute(
            "UPDATE grossistes SET solde_encaisse_fcfa = solde_encaisse_fcfa + ? WHERE id = ?",
            (prix_gros, pool["grossiste_id"]),
        )
        _log_audit(
            conn,
            pool_id,
            "PAIEMENT_GROSSISTE",
            prix_gros,
            "DB",
            f"Paiement carton scellé grossiste ({pool['produit_nom']} - {pool_id})",
        )

        if new_nb >= min_req:
            msg = f"Carton scellé prêt ({pool_id}) ! Tournée {tournee['id']} à {new_nb}/{min_req} cartons — DÉPART DÉBLOQUÉ !"
        else:
            msg = f"Carton scellé prêt ({pool_id}) ! Tournée {tournee['id']} : {new_nb}/{min_req} cartons."

        _log_event(conn, "grossiste", "CARTON_PRET_GROSSISTE", msg)

        return (
            {
                "success": True,
                "pool_id": pool_id,
                "tournee_id": tournee["id"],
                "nombre_cartons_tournee": new_nb,
                "statut_tournee": new_t_statut,
                "message": msg,
            },
            {
                "event": "CARTON_PRET_GROSSISTE",
                "timestamp": _now_iso(),
                "acteur": "grossiste",
                "pool_id": pool_id,
                "tournee_id": tournee["id"],
                "relais_id": pool["relais_id"],
                "message": msg,
            },
        )


def toggle_produit_stock(produit_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        prod = conn.execute("SELECT * FROM produits WHERE id = ?", (produit_id,)).fetchone()
        if not prod:
            raise HTTPException(status_code=404, detail="Produit introuvable.")
        new_stock = 0 if int(prod["stock_disponible"]) == 1 else 1
        conn.execute("UPDATE produits SET stock_disponible = ? WHERE id = ?", (new_stock, produit_id))

        etat_txt = "EN STOCK" if new_stock == 1 else "RUPTURE TEMPORAIRE"
        msg = f"Grossiste : {prod['designation']} marqué {etat_txt}."
        _log_event(conn, "grossiste", "STOCK_TOGGLED", msg)

        return (
            {"success": True, "produit_id": produit_id, "stock_disponible": new_stock, "message": msg},
            {
                "event": "STOCK_TOGGLED",
                "timestamp": _now_iso(),
                "acteur": "grossiste",
                "pool_id": None,
                "tournee_id": None,
                "relais_id": None,
                "message": msg,
            },
        )


# =========================================================================
# CHAUFFEUR TRICYCLE
# =========================================================================

def list_chauffeur_tournees() -> List[Dict[str, Any]]:
    with read_conn() as conn:
        rows = conn.execute(
            """
            SELECT t.*, r.nom_commerce, r.quartier, r.repere_visuel
            FROM tournees_transport t
            JOIN relais r ON r.id = t.relais_id
            ORDER BY CASE t.statut
                WHEN 'PRETE_DEPART' THEN 0
                WHEN 'EN_ROUTE' THEN 1
                WHEN 'EN_CONSTITUTION' THEN 2
                ELSE 3
            END, t.created_at DESC
            """
        ).fetchall()

        result: List[Dict[str, Any]] = []
        for t in rows:
            cartons_rows = conn.execute(
                """
                SELECT p.id AS pool_id, pr.designation AS produit_nom, p.statut
                FROM pools_cartons p
                JOIN produits pr ON pr.id = p.produit_id
                WHERE p.tournee_livraison_id = ?
                ORDER BY p.id ASC
                """,
                (t["id"],),
            ).fetchall()
            result.append(
                {
                    "id": t["id"],
                    "statut": t["statut"],
                    "nombre_cartons": int(t["nombre_cartons"]),
                    "minimum_requis": int(t["minimum_requis"]),
                    "remuneration_totale": int(t["remuneration_totale"]),
                    "transporteur_nom": t["transporteur_nom"],
                    "vehicule_immatriculation": t["vehicule_immatriculation"],
                    "arrivee_signalee": bool(t["arrivee_signalee"]),
                    "relais": {
                        "id": t["relais_id"],
                        "nom_commerce": t["nom_commerce"],
                        "quartier": t["quartier"],
                        "repere_visuel": t["repere_visuel"],
                    },
                    "cartons": [dict(c) for c in cartons_rows],
                }
            )
        return result


def demarrer_tournee(tournee_id: str, payload: DemarrerTourneeRequest) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        t = conn.execute(
            """
            SELECT t.*, r.nom_commerce AS relais_nom
            FROM tournees_transport t
            JOIN relais r ON r.id = t.relais_id
            WHERE t.id = ?
            """,
            (tournee_id,),
        ).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Tournée introuvable.")
        if int(t["nombre_cartons"]) < int(t["minimum_requis"]):
            raise HTTPException(
                status_code=400,
                detail=f"Départ bloqué : minimum {t['minimum_requis']} cartons requis (actuellement {t['nombre_cartons']}).",
            )
        if t["statut"] not in ("PRETE_DEPART", "EN_CONSTITUTION"):
            raise HTTPException(status_code=409, detail=f"Tournée déjà au statut '{t['statut']}'.")

        not_ready = conn.execute(
            "SELECT COUNT(*) AS cnt FROM pools_cartons WHERE tournee_livraison_id = ? AND statut != 'PRET_ENLEVEMENT'",
            (tournee_id,),
        ).fetchone()
        if not_ready["cnt"] > 0:
            raise HTTPException(status_code=409, detail="Tous les cartons de la tournée ne sont pas encore prêts chez le grossiste.")

        now_str = _now_iso()
        conn.execute(
            """
            UPDATE tournees_transport
            SET statut = 'EN_ROUTE', photo_controle_enlevement_url = ?, started_at = ?
            WHERE id = ?
            """,
            (payload.photo_controle_prise_en_charge, now_str, tournee_id),
        )
        conn.execute(
            "UPDATE pools_cartons SET statut = 'EN_LIVRAISON' WHERE tournee_livraison_id = ?",
            (tournee_id,),
        )

        msg = f"Tricycle {t['transporteur_nom']} en route avec {t['nombre_cartons']} cartons scellés vers {t['relais_nom']} !"
        _log_event(conn, "chauffeur", "TOURNEE_DEMARREE", msg)

        return (
            {"success": True, "tournee_id": tournee_id, "statut": "EN_ROUTE", "message": msg},
            {
                "event": "TOURNEE_DEMARREE",
                "timestamp": now_str,
                "acteur": "chauffeur",
                "pool_id": None,
                "tournee_id": tournee_id,
                "relais_id": t["relais_id"],
                "message": msg,
            },
        )


def signaler_arrivee_relais(tournee_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        t = conn.execute(
            """
            SELECT t.*, r.nom_commerce AS relais_nom
            FROM tournees_transport t
            JOIN relais r ON r.id = t.relais_id
            WHERE t.id = ?
            """,
            (tournee_id,),
        ).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Tournée introuvable.")
        if t["statut"] != "EN_ROUTE":
            raise HTTPException(status_code=409, detail="La tournée doit être 'EN_ROUTE' pour signaler l'arrivée.")

        conn.execute("UPDATE tournees_transport SET arrivee_signalee = 1 WHERE id = ?", (tournee_id,))
        msg = f"Tricycle arrivé devant {t['relais_nom']} — ouverture contradictoire demandée !"
        _log_event(conn, "chauffeur", "TOURNEE_ARRIVEE_RELAIS", msg)

        return (
            {"success": True, "tournee_id": tournee_id, "arrivee_signalee": True, "message": msg},
            {
                "event": "TOURNEE_ARRIVEE_RELAIS",
                "timestamp": _now_iso(),
                "acteur": "chauffeur",
                "pool_id": None,
                "tournee_id": tournee_id,
                "relais_id": t["relais_id"],
                "message": msg,
            },
        )


# =========================================================================
# POINT RELAIS (COMMERÇANTE)
# =========================================================================

def get_relais_dashboard(relais_id: str) -> Dict[str, Any]:
    with read_conn() as conn:
        relais = conn.execute(
            "SELECT id, nom_commerce, nom_gerant, quartier, repere_visuel, solde_wallet_commissions FROM relais WHERE id = ?",
            (relais_id,),
        ).fetchone()
        if not relais:
            raise HTTPException(status_code=404, detail=f"Point relais '{relais_id}' introuvable.")

        t_rows = conn.execute(
            "SELECT * FROM tournees_transport WHERE relais_id = ? AND statut = 'EN_ROUTE' ORDER BY created_at DESC",
            (relais_id,),
        ).fetchall()
        tournees_attente: List[Dict[str, Any]] = []
        for t in t_rows:
            cartons = conn.execute(
                """
                SELECT p.id AS pool_id, pr.designation AS produit_nom, p.statut
                FROM pools_cartons p JOIN produits pr ON pr.id = p.produit_id
                WHERE p.tournee_livraison_id = ?
                """,
                (t["id"],),
            ).fetchall()
            tournees_attente.append(
                {
                    "id": t["id"],
                    "statut": t["statut"],
                    "nombre_cartons": int(t["nombre_cartons"]),
                    "arrivee_signalee": bool(t["arrivee_signalee"]),
                    "cartons": [dict(c) for c in cartons],
                }
            )

        comptoir_rows = conn.execute(
            """
            SELECT p.id AS pool_id, pr.designation AS produit_nom, pr.format_packaging, p.statut
            FROM pools_cartons p
            JOIN produits pr ON pr.id = p.produit_id
            WHERE p.relais_id = ? AND p.statut IN ('DISPONIBLE_AU_RELAIS', 'ARCHIVE_SOLDE')
            ORDER BY CASE WHEN p.statut = 'DISPONIBLE_AU_RELAIS' THEN 0 ELSE 1 END, p.date_livraison_relais DESC
            """,
            (relais_id,),
        ).fetchall()
        cartons_comptoir: List[Dict[str, Any]] = []
        for c in comptoir_rows:
            parts = conn.execute(
                """
                SELECT id AS part_id, code_lot_physique AS code_lot, client_nom, statut,
                       retrait_valide_par_relais, date_retrait
                FROM parts_commandes
                WHERE pool_id = ?
                ORDER BY code_lot_physique ASC
                """,
                (c["pool_id"],),
            ).fetchall()
            cartons_comptoir.append(
                {
                    "pool_id": c["pool_id"],
                    "produit_nom": c["produit_nom"],
                    "format_packaging": c["format_packaging"],
                    "statut": c["statut"],
                    "parts": [
                        {
                            "part_id": p["part_id"],
                            "code_lot": p["code_lot"],
                            "client_nom": p["client_nom"],
                            "statut": p["statut"],
                            "retrait_valide_par_relais": bool(p["retrait_valide_par_relais"]),
                            "date_retrait": p["date_retrait"],
                        }
                        for p in parts
                    ],
                }
            )

        comms = conn.execute(
            """
            SELECT id, reference_entite, montant, description, created_at
            FROM transactions_audit
            WHERE type_mouvement = 'COMMISSION_RELAIS_DEBLOQUEE'
              AND (description LIKE ? OR reference_entite IN (
                    SELECT pc.id FROM parts_commandes pc
                    JOIN pools_cartons p ON p.id = pc.pool_id
                    WHERE p.relais_id = ?
              ))
            ORDER BY created_at DESC LIMIT 20
            """,
            (f"%{relais_id}%", relais_id),
        ).fetchall()

        return {
            "relais": dict(relais),
            "solde_wallet_commissions": int(relais["solde_wallet_commissions"]),
            "tournees_en_attente_reception": tournees_attente,
            "cartons_au_comptoir": cartons_comptoir,
            "historique_commissions": [dict(cm) for cm in comms],
        }


def recevoir_tournee_relais(relais_id: str, tournee_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        t = conn.execute(
            """
            SELECT t.*, r.nom_commerce AS relais_nom
            FROM tournees_transport t
            JOIN relais r ON r.id = t.relais_id
            WHERE t.id = ? AND t.relais_id = ?
            """,
            (tournee_id, relais_id),
        ).fetchone()
        if not t:
            raise HTTPException(status_code=404, detail="Tournée introuvable pour ce point relais.")
        if t["statut"] != "EN_ROUTE":
            raise HTTPException(status_code=409, detail=f"Réception impossible : statut '{t['statut']}'.")

        now_str = _now_iso()
        conn.execute(
            "UPDATE tournees_transport SET statut = 'LIVREE_AU_RELAIS', delivered_at = ? WHERE id = ?",
            (now_str, tournee_id),
        )
        conn.execute(
            "UPDATE pools_cartons SET statut = 'DISPONIBLE_AU_RELAIS', date_livraison_relais = ? WHERE tournee_livraison_id = ?",
            (now_str, tournee_id),
        )
        conn.execute(
            """
            UPDATE parts_commandes
            SET statut = 'DISPONIBLE_RETRAIT'
            WHERE pool_id IN (SELECT id FROM pools_cartons WHERE tournee_livraison_id = ?)
              AND statut = 'PAYEE_CONFIRMEE'
            """,
            (tournee_id,),
        )

        remun = int(t["nombre_cartons"]) * 400
        _log_audit(
            conn,
            tournee_id,
            "REMUNERATION_TRANSPORTEUR",
            remun,
            "DB",
            f"Course tricycle ({t['nombre_cartons']} cartons x 400 F) livrée à {t['relais_nom']}",
        )

        msg = f"Ouverture contradictoire validée chez {t['relais_nom']} ({t['nombre_cartons']} cartons disponibles pour retrait) !"
        _log_event(conn, "relais", "TOURNEE_LIVREE_RELAIS", msg)

        return (
            {"success": True, "tournee_id": tournee_id, "statut": "LIVREE_AU_RELAIS", "message": msg},
            {
                "event": "TOURNEE_LIVREE_RELAIS",
                "timestamp": now_str,
                "acteur": "relais",
                "pool_id": None,
                "tournee_id": tournee_id,
                "relais_id": relais_id,
                "message": msg,
            },
        )


def scan_retrait_comptoir(payload: ScanRetraitRequest) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    if not payload.qr_token_hash and not payload.code_secret_secours:
        raise HTTPException(status_code=400, detail="Fournissez un QR token ou un code secret 6 chiffres.")

    with atomic_tx() as conn:
        if payload.qr_token_hash:
            part = conn.execute(
                """
                SELECT pc.*, p.relais_id, p.statut AS statut_pool,
                       pr.designation AS produit_nom, pr.unites_par_part, pr.unite_label,
                       r.nom_commerce AS relais_nom, r.solde_wallet_commissions
                FROM parts_commandes pc
                JOIN pools_cartons p ON p.id = pc.pool_id
                JOIN produits pr ON pr.id = p.produit_id
                JOIN relais r ON r.id = p.relais_id
                WHERE pc.qr_token_hash = ?
                """,
                (payload.qr_token_hash,),
            ).fetchone()
        else:
            part = conn.execute(
                """
                SELECT pc.*, p.relais_id, p.statut AS statut_pool,
                       pr.designation AS produit_nom, pr.unites_par_part, pr.unite_label,
                       r.nom_commerce AS relais_nom, r.solde_wallet_commissions
                FROM parts_commandes pc
                JOIN pools_cartons p ON p.id = pc.pool_id
                JOIN produits pr ON pr.id = p.produit_id
                JOIN relais r ON r.id = p.relais_id
                WHERE pc.code_secret_secours = ? AND p.relais_id = ?
                """,
                (payload.code_secret_secours, payload.relais_id),
            ).fetchone()

        if not part:
            raise HTTPException(status_code=404, detail="Ticket ou code secret invalide pour ce Point Relais.")
        if part["relais_id"] != payload.relais_id:
            raise HTTPException(status_code=403, detail="Ce ticket appartient à un autre Point Relais.")
        if int(part["retrait_valide_par_relais"]) == 1 or part["statut"] == "RETIREE_AU_COMPTOIR":
            raise HTTPException(status_code=409, detail="Ce lot a déjà été retiré. Fraude bloquée !")
        if part["statut"] == "LITIGE_AVARIE":
            raise HTTPException(status_code=409, detail="Cette part fait l'objet d'un litige avarie en cours.")
        if part["statut"] != "DISPONIBLE_RETRAIT":
            raise HTTPException(
                status_code=400,
                detail="Carton non encore réceptionné au comptoir. Validez d'abord l'arrivée de la tournée.",
            )

        now_str = _now_iso()
        conn.execute(
            """
            UPDATE parts_commandes
            SET statut = 'RETIREE_AU_COMPTOIR', retrait_valide_par_relais = 1, date_retrait = ?
            WHERE id = ?
            """,
            (now_str, part["id"]),
        )
        new_wallet = int(part["solde_wallet_commissions"]) + 100
        conn.execute(
            "UPDATE relais SET solde_wallet_commissions = ? WHERE id = ?",
            (new_wallet, payload.relais_id),
        )

        _log_audit(
            conn,
            part["id"],
            "COMMISSION_RELAIS_DEBLOQUEE",
            100,
            "DB",
            f"Commission retrait {part['code_lot_physique']} ({part['client_nom']}) chez {part['relais_nom']} [{payload.relais_id}]",
        )

        # Clôturer le pool si les 4 parts ont été retirées
        remaining = conn.execute(
            "SELECT COUNT(*) AS cnt FROM parts_commandes WHERE pool_id = ? AND statut != 'RETIREE_AU_COMPTOIR'",
            (part["pool_id"],),
        ).fetchone()
        if remaining["cnt"] == 0:
            conn.execute("UPDATE pools_cartons SET statut = 'ARCHIVE_SOLDE' WHERE id = ?", (part["pool_id"],))

        unites = int(part["unites_par_part"])
        lot_desc = f"{part['code_lot_physique']} ({unites} {part['unite_label']})"
        msg_ws = f"Retrait irrévocable validé : {part['client_nom']} ({part['code_lot_physique']}) — +100 FCFA wallet {part['relais_nom']}."
        _log_event(conn, "relais", "RETRAIT_VALIDE", msg_ws)

        return (
            {
                "success": True,
                "action": "LOT_REMIS_AVEC_SUCCES",
                "part_id": part["id"],
                "client_nom": part["client_nom"],
                "code_lot": part["code_lot_physique"],
                "produit_nom": part["produit_nom"],
                "unites_a_remettre": unites,
                "lot_a_remettre": lot_desc,
                "commission_debloquee": 100,
                "nouveau_solde_wallet": new_wallet,
                "message": "Remise irrévocable validée. +100 FCFA crédités sur votre wallet.",
            },
            {
                "event": "RETRAIT_VALIDE",
                "timestamp": now_str,
                "acteur": "relais",
                "pool_id": part["pool_id"],
                "tournee_id": None,
                "relais_id": payload.relais_id,
                "message": msg_ws,
            },
        )


def signaler_litige_relais(payload: SignalerLitigeRequest) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        part = conn.execute(
            """
            SELECT pc.*, p.relais_id
            FROM parts_commandes pc
            JOIN pools_cartons p ON p.id = pc.pool_id
            WHERE pc.id = ? AND p.relais_id = ?
            """,
            (payload.part_id, payload.relais_id),
        ).fetchone()
        if not part:
            raise HTTPException(status_code=404, detail="Part introuvable sur ce point relais.")
        if part["statut"] == "RETIREE_AU_COMPTOIR":
            raise HTTPException(status_code=409, detail="Litige impossible : la part a déjà été retirée et scannée au comptoir.")

        conn.execute(
            "UPDATE parts_commandes SET statut = 'LITIGE_AVARIE', motif_litige = ?, description_litige = ? WHERE id = ?",
            (payload.motif, payload.description, payload.part_id),
        )
        msg = f"Avarie signalée ({part['code_lot_physique']} — {part['client_nom']}) : {payload.description}"
        _log_event(conn, "relais", "LITIGE_SIGNALE", msg)

        return (
            {"success": True, "part_id": payload.part_id, "statut": "LITIGE_AVARIE", "message": "Avarie transmise au cockpit Admin."},
            {
                "event": "LITIGE_SIGNALE",
                "timestamp": _now_iso(),
                "acteur": "relais",
                "pool_id": part["pool_id"],
                "tournee_id": None,
                "relais_id": payload.relais_id,
                "message": msg,
            },
        )


# =========================================================================
# ADMIN SUPERVISEUR & MÉTRIQUES M+1
# =========================================================================

def get_admin_overview() -> Dict[str, Any]:
    with read_conn() as conn:
        pools_ouverts = conn.execute("SELECT COUNT(*) AS c FROM pools_cartons WHERE statut = 'OUVERT'").fetchone()["c"]
        cartons_prets = conn.execute("SELECT COUNT(*) AS c FROM pools_cartons WHERE statut = 'PRET_ENLEVEMENT'").fetchone()["c"]
        tournees_actives = conn.execute(
            "SELECT COUNT(*) AS c FROM tournees_transport WHERE statut IN ('EN_CONSTITUTION', 'PRETE_DEPART', 'EN_ROUTE')"
        ).fetchone()["c"]
        retraits_valides = conn.execute(
            "SELECT COUNT(*) AS c FROM parts_commandes WHERE statut = 'RETIREE_AU_COMPTOIR'"
        ).fetchone()["c"]
        litiges_actifs = conn.execute(
            "SELECT COUNT(*) AS c FROM parts_commandes WHERE statut = 'LITIGE_AVARIE'"
        ).fetchone()["c"]

        pools = conn.execute(
            """
            SELECT p.id, p.id AS pool_id, p.produit_id, pr.designation AS produit_nom,
                   p.parts_reservees, p.parts_total, p.statut, p.relais_id
            FROM pools_cartons p
            JOIN produits pr ON pr.id = p.produit_id
            ORDER BY p.created_at DESC
            """
        ).fetchall()

        tournees = conn.execute("SELECT * FROM tournees_transport ORDER BY created_at DESC").fetchall()
        flux = conn.execute("SELECT * FROM evenements_flux ORDER BY created_at DESC LIMIT 50").fetchall()
        litiges = conn.execute(
            """
            SELECT pc.id, pc.id AS part_id, pc.code_lot_physique, pc.code_lot_physique AS code_lot,
                   pc.client_nom, pc.motif_litige, pc.description_litige AS description, pc.montant_paye
            FROM parts_commandes pc
            WHERE pc.statut = 'LITIGE_AVARIE'
            ORDER BY pc.created_at DESC
            """
        ).fetchall()
        audit = conn.execute("SELECT * FROM transactions_audit ORDER BY created_at DESC LIMIT 100").fetchall()

        return {
            "kpis": {
                "pools_ouverts": int(pools_ouverts),
                "cartons_prets": int(cartons_prets),
                "tournees_actives": int(tournees_actives),
                "retraits_valides": int(retraits_valides),
                "litiges_actifs": int(litiges_actifs),
            },
            "pools": [dict(r) for r in pools],
            "tournees": [dict(r) for r in tournees],
            "evenements_flux": [dict(r) for r in flux],
            "litiges": [dict(r) for r in litiges],
            "transactions_audit": [dict(r) for r in audit],
        }


def get_admin_metriques_m1() -> Dict[str, Any]:
    with read_conn() as conn:
        def _sum_mvt(mvt: str) -> int:
            row = conn.execute(
                "SELECT COALESCE(SUM(montant), 0) AS total FROM transactions_audit WHERE type_mouvement = ?",
                (mvt,),
            ).fetchone()
            return int(row["total"])

        prov_avaries = _sum_mvt("PROVISION_FONDS_AVARIE")
        indem_avaries = _sum_mvt("INDEMNISATION_AVARIE")

        return {
            "reel_temps_live": {
                "encaissements_clients_fcfa": _sum_mvt("ENCAISSEMENT_MOMO_CLIENT"),
                "paiements_grossistes_fcfa": _sum_mvt("PAIEMENT_GROSSISTE"),
                "remunerations_tricycle_fcfa": _sum_mvt("REMUNERATION_TRANSPORTEUR"),
                "commissions_relais_debloquees_fcfa": _sum_mvt("COMMISSION_RELAIS_DEBLOQUEE"),
                "frais_momo_fcfa": _sum_mvt("FRAIS_MOMO_OPERATEUR"),
                "fonds_reserve_avaries_disponible_fcfa": max(0, prov_avaries - indem_avaries),
                "benefice_net_pur_kabo_fcfa": _sum_mvt("MARGE_NETTE_KABO"),
            },
            "projection_m1": {
                "base_relais_actifs": 25,
                "cartons_distribues_mois": 1000,
                "volume_financier_total_fcfa": 8000000,
                "paiements_grossistes_fcfa": 6800000,
                "economie_restituee_familles_fcfa": 1000000,
                "courses_transporteurs_fcfa": 400000,
                "commissions_relais_fcfa": 400000,
                "frais_operateurs_momo_fcfa": 120000,
                "fonds_reserve_avaries_fcfa": 30000,
                "benefice_net_pur_kabo_fcfa": 250000,
                "marge_residuelle_avant_reserve_fcfa": 280000,
            },
        }


def indemniser_litige_admin(part_id: str) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        part = conn.execute(
            "SELECT * FROM parts_commandes WHERE id = ? AND statut = 'LITIGE_AVARIE'",
            (part_id,),
        ).fetchone()
        if not part:
            raise HTTPException(status_code=404, detail="Litige actif introuvable pour cette part.")

        montant = int(part["montant_paye"])
        conn.execute("UPDATE parts_commandes SET statut = 'REMBOURSE_AVARIE' WHERE id = ?", (part_id,))
        _log_audit(
            conn,
            part_id,
            "INDEMNISATION_AVARIE",
            montant,
            "DB",
            f"Indemnisation client {part['client_nom']} via Fonds Réserve Avaries",
        )
        msg = f"Litige {part['code_lot_physique']} ({part['client_nom']}) indemnisé ({montant} FCFA) via Fonds Avaries."
        _log_event(conn, "admin", "LITIGE_INDEMNISE", msg)

        return (
            {"success": True, "part_id": part_id, "montant_indemnise": montant, "message": msg},
            {
                "event": "LITIGE_INDEMNISE",
                "timestamp": _now_iso(),
                "acteur": "admin",
                "pool_id": part["pool_id"],
                "tournee_id": None,
                "relais_id": None,
                "message": msg,
            },
        )


def simuler_timeout_h4() -> Tuple[Dict[str, Any], Dict[str, Any]]:
    with atomic_tx() as conn:
        open_pools = conn.execute(
            """
            SELECT p.*, pr.designation AS produit_nom, r.nom_commerce AS relais_nom
            FROM pools_cartons p
            JOIN produits pr ON pr.id = p.produit_id
            JOIN relais r ON r.id = p.relais_id
            WHERE p.statut = 'OUVERT'
            ORDER BY p.parts_reservees DESC, p.created_at ASC
            """
        ).fetchall()

        if not open_pools:
            msg = "Aucun pool ouvert à surveiller pour le contrôle H-4."
            _log_event(conn, "admin", "ALERTE_TIMEOUT_H4", msg)
            return (
                {"success": True, "action": "AUCUN_POOL", "message": msg},
                {
                    "event": "ALERTE_TIMEOUT_H4",
                    "timestamp": _now_iso(),
                    "acteur": "admin",
                    "pool_id": None,
                    "tournee_id": None,
                    "relais_id": None,
                    "message": msg,
                },
            )

        now_dt = datetime.now(timezone.utc)
        for p in open_pools:
            if _parse_iso(p["expire_at"]) <= now_dt:
                conn.execute("UPDATE pools_cartons SET statut = 'ANNULE_REMBOURSE' WHERE id = ?", (p["id"],))
                parts = conn.execute("SELECT * FROM parts_commandes WHERE pool_id = ?", (p["id"],)).fetchall()
                for pt in parts:
                    conn.execute("UPDATE parts_commandes SET statut = 'REMBOURSE_TIMEOUT' WHERE id = ?", (pt["id"],))
                    _log_audit(conn, pt["id"], "REMBOURSEMENT_TIMEOUT_MOMO", int(pt["montant_paye"]), "DB", f"Remboursement MoMo auto H-48 ({pt['client_nom']})")
                msg = f"Pool expiré {p['id']} clôturé : remboursement MoMo intégral effectué."
                _log_event(conn, "admin", "ALERTE_TIMEOUT_H4", msg)
                return (
                    {"success": True, "action": "REMBOURSEMENT_48H", "pool_id": p["id"], "message": msg},
                    {
                        "event": "ALERTE_TIMEOUT_H4",
                        "timestamp": _now_iso(),
                        "acteur": "admin",
                        "pool_id": p["id"],
                        "tournee_id": None,
                        "relais_id": p["relais_id"],
                        "message": msg,
                    },
                )

        target = open_pools[0]
        new_exp = (now_dt + timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        conn.execute("UPDATE pools_cartons SET expire_at = ? WHERE id = ?", (new_exp, target["id"]))
        restant = int(target["parts_total"]) - int(target["parts_reservees"])
        msg = f"🔥 Alerte H-4 : plus que {restant} part(s) sur {target['produit_nom']} chez {target['relais_nom']} !"
        _log_event(conn, "admin", "ALERTE_TIMEOUT_H4", msg)

        return (
            {"success": True, "action": "ALERTE_H4_ENVOYEE", "pool_id": target["id"], "message": msg},
            {
                "event": "ALERTE_TIMEOUT_H4",
                "timestamp": _now_iso(),
                "acteur": "admin",
                "pool_id": target["id"],
                "tournee_id": None,
                "relais_id": target["relais_id"],
                "message": msg,
            },
        )


def reset_demo_db() -> Tuple[Dict[str, Any], Dict[str, Any]]:
    init_db(reset=True)
    msg = "Base kabo_core.db réinitialisée : 4 cartons prêts + Pool Spaghettis à 3/4 chez Maman Grâce."
    return (
        {"success": True, "message": msg},
        {
            "event": "DEMO_RESET",
            "timestamp": _now_iso(),
            "acteur": "admin",
            "pool_id": "pool-live-01",
            "tournee_id": "tour-agori-01",
            "relais_id": "rel-001",
            "message": msg,
        },
    )
