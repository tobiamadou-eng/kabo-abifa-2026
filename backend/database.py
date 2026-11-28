"""Gestion SQLite (kabo_core.db), DDL relationnel et Seed Démo 5 cartons."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sqlite3
from typing import Iterator
import uuid

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = ROOT_DIR / "kabo_core.db"


def get_db_path() -> Path:
    env_path = os.environ.get("KABO_DB_PATH")
    return Path(env_path) if env_path else DEFAULT_DB_PATH


def _open_connection(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), check_same_thread=False, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    return conn


@contextmanager
def read_conn() -> Iterator[sqlite3.Connection]:
    conn = _open_connection(get_db_path())
    try:
        yield conn
    finally:
        conn.close()


@contextmanager
def atomic_tx() -> Iterator[sqlite3.Connection]:
    conn = _open_connection(get_db_path())
    try:
        conn.execute("BEGIN IMMEDIATE;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


DDL_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS relais (
    id VARCHAR(36) PRIMARY KEY,
    nom_commerce VARCHAR(100) NOT NULL,
    nom_gerant VARCHAR(100) NOT NULL,
    telephone VARCHAR(20) NOT NULL UNIQUE,
    quartier VARCHAR(50) NOT NULL,
    repere_visuel TEXT NOT NULL,
    latitude REAL,
    longitude REAL,
    kyc_statut VARCHAR(20) DEFAULT 'VALIDE',
    solde_wallet_commissions INTEGER DEFAULT 0,
    fonds_garantie INTEGER DEFAULT 5000,
    score_confiance REAL DEFAULT 5.0,
    actif BOOLEAN DEFAULT 1,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS grossistes (
    id VARCHAR(36) PRIMARY KEY,
    nom_societe VARCHAR(100) NOT NULL,
    depot_adresse VARCHAR(150) NOT NULL,
    telephone VARCHAR(20) NOT NULL,
    compte_marchand_momo VARCHAR(50) NOT NULL,
    solde_encaisse_fcfa INTEGER DEFAULT 0,
    actif BOOLEAN DEFAULT 1
);

CREATE TABLE IF NOT EXISTS produits (
    id VARCHAR(36) PRIMARY KEY,
    grossiste_id VARCHAR(36) NOT NULL,
    designation VARCHAR(150) NOT NULL,
    format_packaging VARCHAR(50) NOT NULL,
    nb_parts_par_carton INTEGER NOT NULL,
    unites_par_part INTEGER NOT NULL,
    unite_label VARCHAR(40) NOT NULL DEFAULT 'unités',
    prix_gros_carton INTEGER NOT NULL,
    prix_part_client INTEGER NOT NULL,
    prix_detail_reference INTEGER NOT NULL,
    frais_transport_unitaire INTEGER NOT NULL DEFAULT 400,
    commission_relais_unitaire INTEGER NOT NULL DEFAULT 400,
    frais_momo_estimes INTEGER NOT NULL DEFAULT 120,
    fonds_reserve_avarie INTEGER NOT NULL DEFAULT 30,
    marge_nette_unitaire INTEGER NOT NULL DEFAULT 250,
    stock_disponible BOOLEAN NOT NULL DEFAULT 1,
    image_url TEXT,
    actif BOOLEAN DEFAULT 1,
    FOREIGN KEY (grossiste_id) REFERENCES grossistes(id)
);

CREATE TABLE IF NOT EXISTS tournees_transport (
    id VARCHAR(36) PRIMARY KEY,
    relais_id VARCHAR(36) NOT NULL,
    transporteur_nom VARCHAR(100) NOT NULL,
    transporteur_telephone VARCHAR(20) NOT NULL,
    vehicule_immatriculation VARCHAR(50),
    nombre_cartons INTEGER NOT NULL DEFAULT 0,
    minimum_requis INTEGER NOT NULL DEFAULT 5,
    remuneration_totale INTEGER NOT NULL DEFAULT 2000,
    statut VARCHAR(30) DEFAULT 'EN_CONSTITUTION',
    arrivee_signalee BOOLEAN DEFAULT 0,
    photo_controle_enlevement_url TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    started_at DATETIME,
    delivered_at DATETIME,
    FOREIGN KEY (relais_id) REFERENCES relais(id)
);

CREATE TABLE IF NOT EXISTS pools_cartons (
    id VARCHAR(36) PRIMARY KEY,
    relais_id VARCHAR(36) NOT NULL,
    produit_id VARCHAR(36) NOT NULL,
    statut VARCHAR(30) DEFAULT 'OUVERT',
    parts_total INTEGER NOT NULL DEFAULT 4,
    parts_reservees INTEGER DEFAULT 0,
    expire_at DATETIME NOT NULL,
    tournee_livraison_id VARCHAR(36),
    date_livraison_relais DATETIME,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (relais_id) REFERENCES relais(id),
    FOREIGN KEY (produit_id) REFERENCES produits(id),
    FOREIGN KEY (tournee_livraison_id) REFERENCES tournees_transport(id)
);

CREATE TABLE IF NOT EXISTS parts_commandes (
    id VARCHAR(36) PRIMARY KEY,
    pool_id VARCHAR(36) NOT NULL,
    client_nom VARCHAR(100) NOT NULL,
    client_telephone VARCHAR(20) NOT NULL,
    moyen_paiement VARCHAR(30) DEFAULT 'MTN_MOMO',
    montant_paye INTEGER NOT NULL,
    code_lot_physique VARCHAR(10) NOT NULL,
    statut VARCHAR(30) DEFAULT 'PAYEE_CONFIRMEE',
    reference_paiement_momo VARCHAR(100),
    qr_token_hash VARCHAR(128) NOT NULL UNIQUE,
    code_secret_secours VARCHAR(6) NOT NULL,
    motif_litige VARCHAR(60),
    description_litige TEXT,
    date_paiement DATETIME,
    date_retrait DATETIME,
    retrait_valide_par_relais BOOLEAN DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (pool_id) REFERENCES pools_cartons(id)
);

CREATE TABLE IF NOT EXISTS transactions_audit (
    id VARCHAR(36) PRIMARY KEY,
    reference_entite VARCHAR(36) NOT NULL,
    type_mouvement VARCHAR(50) NOT NULL,
    montant INTEGER NOT NULL,
    debit_credit VARCHAR(2) NOT NULL,
    description TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS evenements_flux (
    id VARCHAR(36) PRIMARY KEY,
    acteur VARCHAR(30) NOT NULL,
    action VARCHAR(60) NOT NULL,
    details TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
"""


def _iso_offset(hours: int = 0) -> str:
    dt = datetime.now(timezone.utc) + timedelta(hours=hours)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _insert_audit(
    conn: sqlite3.Connection,
    ref: str,
    mouvement: str,
    montant: int,
    dc: str,
    description: str,
    created_at: str,
) -> None:
    conn.execute(
        """
        INSERT INTO transactions_audit (id, reference_entite, type_mouvement, montant, debit_credit, description, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (f"tx-{uuid.uuid4().hex[:10]}", ref, mouvement, montant, dc, description, created_at),
    )


def seed_demo_data(conn: sqlite3.Connection) -> None:
    """Injecte le scénario de démo réaliste (4 cartons prêts + pool vedette à 3/4)."""
    t_seed_old = _iso_offset(-6)
    t_3h = _iso_offset(-3)
    t_2h = _iso_offset(-2)
    t_1h = _iso_offset(-1)
    t_now = _iso_offset(0)

    # 1. Points Relais
    conn.execute(
        """
        INSERT INTO relais (id, nom_commerce, nom_gerant, telephone, quartier, repere_visuel, latitude, longitude, solde_wallet_commissions)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("rel-001", "Boutique Maman Grâce", "Grâce Dossou", "+229 97 00 11 22", "Agori", "Carrefour Agori, face pharmacie", 6.4485, 2.3452, 1200),
    )
    conn.execute(
        """
        INSERT INTO relais (id, nom_commerce, nom_gerant, telephone, quartier, repere_visuel, latitude, longitude, solde_wallet_commissions)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("rel-002", "Kiosque Espoir Zogbadjè", "Mireille Houngbédji", "+229 96 22 33 44", "Zogbadjè", "Entrée campus UAC, portail bleu", 6.4210, 2.3412, 800),
    )

    # 2. Grossiste (27 200 F déjà sécurisés pour les 4 cartons prêts de la tournée)
    conn.execute(
        """
        INSERT INTO grossistes (id, nom_societe, depot_adresse, telephone, compte_marchand_momo, solde_encaisse_fcfa)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        ("gros-001", "Dépôt Central Vivres Calavi", "Zone Dépôt Gros Kpota", "+229 95 33 44 55", "MOMO-MERCHANT-GROS-99", 27200),
    )

    # 3. Catalogue (Option A : 6800 + 400 + 400 + 120 + 30 + 250 = 8000 FCFA)
    conn.execute(
        """
        INSERT INTO produits (
            id, grossiste_id, designation, format_packaging, nb_parts_par_carton,
            unites_par_part, unite_label, prix_gros_carton, prix_part_client, prix_detail_reference,
            frais_transport_unitaire, commission_relais_unitaire, frais_momo_estimes,
            fonds_reserve_avarie, marge_nette_unitaire, stock_disponible
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "prod-spag-01",
            "gros-001",
            "Carton Spaghettis Matanti (20 x 500g)",
            "Carton scellé 20 paquets",
            4,
            5,
            "paquets de 500g",
            6800,
            2000,
            2250,
            400,
            400,
            120,
            30,
            250,
            1,
        ),
    )
    conn.execute(
        """
        INSERT INTO produits (
            id, grossiste_id, designation, format_packaging, nb_parts_par_carton,
            unites_par_part, unite_label, prix_gros_carton, prix_part_client, prix_detail_reference,
            frais_transport_unitaire, commission_relais_unitaire, frais_momo_estimes,
            fonds_reserve_avarie, marge_nette_unitaire, stock_disponible
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "prod-savon-01",
            "gros-001",
            "Carton Savon Palme (24 pcs)",
            "Carton scellé 24 savons",
            4,
            6,
            "savons",
            6800,
            2000,
            2250,
            400,
            400,
            120,
            30,
            250,
            1,
        ),
    )

    # 4. Tournée active Agori (4/5 cartons déjà prêts : attend le 5e carton !)
    conn.execute(
        """
        INSERT INTO tournees_transport (
            id, relais_id, transporteur_nom, transporteur_telephone, vehicule_immatriculation,
            nombre_cartons, minimum_requis, remuneration_totale, statut, arrivee_signalee, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("tour-agori-01", "rel-001", "Moussa K.", "+229 64 55 77 88", "BJ-TRI-402", 4, 5, 2000, "EN_CONSTITUTION", 0, t_seed_old),
    )

    # 5. Quatre cartons complets déjà préparés au dépôt pour la tournée (règle des 5 cartons)
    seed_ready = [
        ("pool-seed-01", "prod-spag-01"),
        ("pool-seed-02", "prod-spag-01"),
        ("pool-seed-03", "prod-savon-01"),
        ("pool-seed-04", "prod-savon-01"),
    ]
    lots = ["LOT A", "LOT B", "LOT C", "LOT D"]
    sample_names = ["Sèna D.", "Bio T.", "Fatou M.", "Pascal K."]

    for p_idx, (pool_id, prod_id) in enumerate(seed_ready, start=1):
        conn.execute(
            """
            INSERT INTO pools_cartons (id, relais_id, produit_id, statut, parts_total, parts_reservees, expire_at, tournee_livraison_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (pool_id, "rel-001", prod_id, "PRET_ENLEVEMENT", 4, 4, _iso_offset(36), "tour-agori-01", t_seed_old),
        )
        for l_idx, lot_code in enumerate(lots, start=1):
            part_id = f"part-s{p_idx}-{l_idx}"
            sec_code = f"{310000 + p_idx * 100 + l_idx}"
            conn.execute(
                """
                INSERT INTO parts_commandes (
                    id, pool_id, client_nom, client_telephone, moyen_paiement, montant_paye,
                    code_lot_physique, statut, reference_paiement_momo, qr_token_hash,
                    code_secret_secours, date_paiement, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    part_id,
                    pool_id,
                    sample_names[l_idx - 1],
                    f"+229 90 1{p_idx} 2{l_idx} 00",
                    "MTN_MOMO",
                    2000,
                    lot_code,
                    "PAYEE_CONFIRMEE",
                    f"MOMO-SEED-{p_idx}-{l_idx}",
                    f"KABO-RETRAIT-rel-001-{part_id}-seed{p_idx}{l_idx}",
                    sec_code,
                    t_seed_old,
                    t_seed_old,
                ),
            )
        _insert_audit(conn, pool_id, "ENCAISSEMENT_MOMO_CLIENT", 8000, "CR", f"Collecte complète 4/4 pour {pool_id}", t_seed_old)
        _insert_audit(conn, pool_id, "FRAIS_MOMO_OPERATEUR", 120, "DB", f"Frais MoMo 1,5% sur {pool_id}", t_seed_old)
        _insert_audit(conn, pool_id, "PAIEMENT_GROSSISTE", 6800, "DB", f"Achat carton scellé grossiste ({pool_id})", t_seed_old)
        _insert_audit(conn, pool_id, "PROVISION_FONDS_AVARIE", 30, "CR", f"Réserve avaries 30 F ({pool_id})", t_seed_old)
        _insert_audit(conn, pool_id, "MARGE_NETTE_KABO", 250, "CR", f"Marge nette pure KABO ({pool_id})", t_seed_old)

    # 6. Pool vedette à 3/4 chez Maman Grâce (Minute 1 du pitch !)
    conn.execute(
        """
        INSERT INTO pools_cartons (id, relais_id, produit_id, statut, parts_total, parts_reservees, expire_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("pool-live-01", "rel-001", "prod-spag-01", "OUVERT", 4, 3, _iso_offset(42), t_3h),
    )
    live_parts = [
        ("part-01", "Amina Z.", "+229 61 11 22 33", "LOT A", "KABO-RETRAIT-rel-001-part-01-amina01", "124578", t_3h),
        ("part-02", "Koffi A.", "+229 62 44 55 66", "LOT B", "KABO-RETRAIT-rel-001-part-02-koffi02", "349012", t_2h),
        ("part-03", "Christian B.", "+229 66 77 88 99", "LOT C", "KABO-RETRAIT-rel-001-part-03-chris03", "781245", t_1h),
    ]
    for pid, cnom, ctel, lot, qrh, sec, dt in live_parts:
        conn.execute(
            """
            INSERT INTO parts_commandes (
                id, pool_id, client_nom, client_telephone, moyen_paiement, montant_paye,
                code_lot_physique, statut, reference_paiement_momo, qr_token_hash,
                code_secret_secours, date_paiement, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (pid, "pool-live-01", cnom, ctel, "MTN_MOMO", 2000, lot, "PAYEE_CONFIRMEE", f"MOMO-{pid}", qrh, sec, dt, dt),
        )
        _insert_audit(conn, pid, "ENCAISSEMENT_MOMO_CLIENT", 2000, "CR", f"Paiement MoMo {cnom} ({lot} - pool-live-01)", dt)
        _insert_audit(conn, pid, "FRAIS_MOMO_OPERATEUR", 30, "DB", f"Frais MoMo 1,5% sur {pid}", dt)

    # 7. Deuxième pool ouvert sur rel-001 (Savon 1/4) + Pool Zogbadjè (2/4)
    conn.execute(
        """
        INSERT INTO pools_cartons (id, relais_id, produit_id, statut, parts_total, parts_reservees, expire_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("pool-live-02", "rel-001", "prod-savon-01", "OUVERT", 4, 1, _iso_offset(45), t_2h),
    )
    conn.execute(
        """
        INSERT INTO parts_commandes (
            id, pool_id, client_nom, client_telephone, moyen_paiement, montant_paye,
            code_lot_physique, statut, reference_paiement_momo, qr_token_hash,
            code_secret_secours, date_paiement, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("part-sav-01", "pool-live-02", "Yvette O.", "+229 67 01 02 03", "MOOV_FLOOZ", 2000, "LOT A", "PAYEE_CONFIRMEE", "MOMO-sav-01", "KABO-RETRAIT-rel-001-part-sav01-yvette", "456123", t_2h, t_2h),
    )
    _insert_audit(conn, "part-sav-01", "ENCAISSEMENT_MOMO_CLIENT", 2000, "CR", "Paiement Moov Flooz Yvette O. (pool-live-02)", t_2h)
    _insert_audit(conn, "part-sav-01", "FRAIS_MOMO_OPERATEUR", 30, "DB", "Frais MoMo 1,5% sur part-sav-01", t_2h)

    conn.execute(
        """
        INSERT INTO pools_cartons (id, relais_id, produit_id, statut, parts_total, parts_reservees, expire_at, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        ("pool-zog-01", "rel-002", "prod-spag-01", "OUVERT", 4, 2, _iso_offset(40), t_2h),
    )
    for z_idx, (znom, zlot, zsec) in enumerate([("Jean-Luc G.", "LOT A", "612340"), ("Mariam K.", "LOT B", "612341")], start=1):
        zpid = f"part-zog-0{z_idx}"
        conn.execute(
            """
            INSERT INTO parts_commandes (
                id, pool_id, client_nom, client_telephone, moyen_paiement, montant_paye,
                code_lot_physique, statut, reference_paiement_momo, qr_token_hash,
                code_secret_secours, date_paiement, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (zpid, "pool-zog-01", znom, f"+229 65 99 88 0{z_idx}", "MTN_MOMO", 2000, zlot, "PAYEE_CONFIRMEE", f"MOMO-zog-{z_idx}", f"KABO-RETRAIT-rel-002-{zpid}-zog", zsec, t_2h, t_2h),
        )
        _insert_audit(conn, zpid, "ENCAISSEMENT_MOMO_CLIENT", 2000, "CR", f"Paiement MoMo {znom} (pool-zog-01)", t_2h)
        _insert_audit(conn, zpid, "FRAIS_MOMO_OPERATEUR", 30, "DB", f"Frais MoMo 1,5% sur {zpid}", t_2h)

    # 8. Événement initial dans le flux Admin
    conn.execute(
        "INSERT INTO evenements_flux (id, acteur, action, details, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            f"evt-{uuid.uuid4().hex[:10]}",
            "admin",
            "SEED_INITIALISE",
            "4 cartons prêts chez Dépôt Kpota + Pool Vedette Spaghettis à 3/4 chez Maman Grâce.",
            t_now,
        ),
    )


def init_db(reset: bool = False) -> None:
    """Crée le schéma SQLite et injecte le seed si base vide (ou si reset=True)."""
    db_path = get_db_path()
    conn = _open_connection(db_path)
    try:
        conn.executescript(DDL_SQL)
        if reset:
            conn.execute("BEGIN IMMEDIATE;")
            for tbl in (
                "evenements_flux",
                "transactions_audit",
                "parts_commandes",
                "pools_cartons",
                "tournees_transport",
                "produits",
                "grossistes",
                "relais",
            ):
                conn.execute(f"DELETE FROM {tbl};")
            seed_demo_data(conn)
            conn.commit()
        else:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM relais").fetchone()
            if row["cnt"] == 0:
                conn.execute("BEGIN IMMEDIATE;")
                seed_demo_data(conn)
                conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
