# KABO — Achat Groupé « Relais-First » & Arbitrage Logistique

> **Plateforme Web Progressive (PWA) temps réel & API unifiée « 4+1 en 1 »**  
> **Contexte :** Hackathon ABIFA 2026 (Abomey-Calavi, Bénin)  
> **Application en ligne :** [https://kabo.pentalightcode.com/](https://kabo.pentalightcode.com/)

---

## Le problème résolu : La « Taxe de la Pauvreté » à Abomey-Calavi

Dans les quartiers populaires d'Abomey-Calavi (Agori, Zogbadjè, Kpota), les ménages modestes et les étudiants de l'UAC achètent leurs vivres au détail, paquet par paquet, faute de trésorerie pour acheter un carton entier. Ce fractionnement coûte **24 % à 30 % plus cher** :

- **Prix au détail (20 paquets de spaghettis 500 g à 450 FCFA) :** `9 000 FCFA`
- **Prix d'achat direct grossiste (carton scellé) :** `6 800 FCFA`
- **Écart brut arbitré par KABO :** `2 200 FCFA` par carton

Les approches e-commerce classiques échouent localement parce que la livraison B2C à domicile coûte `1 000` à `1 500 FCFA` par course (détruisant l'économie), les paniers multi-produits dispersés bloquent le groupement, et les paiements passent par Mobile Money.

### Les 3 piliers du modèle KABO

1. **Hub Spatial « Relais-First » :** aucun panier dispersé et aucune livraison à domicile. Les achats sont ancrés dans un **Point Relais physique de quartier** (*Boutique Maman Grâce*, carrefour Agori) où des inconnus complètent un même carton sans jamais avoir besoin de se concerter.
2. **Tournées Tricycle de 5 cartons minimum :** aucune course pour 1 carton isolé. Les livraisons groupées garantissent `2 000 FCFA` au transporteur (`400 FCFA / carton`).
3. **Contrôle Contradictoire & Scan QR irrévocable au comptoir :**
   - Le grossiste sort uniquement des **cartons scellés d'usine**.
   - Le livreur et la commerçante ouvrent les cartons ensemble devant le comptoir (transfert de responsabilité).
   - Le client inspecte ses 5 paquets et présente son **QR Code** (ou **code secret à 6 chiffres** sans caméra). Le scan crédite instantanément `+100 FCFA` sur le wallet de la commerçante et clôt la part sans litige possible.

---

## Accès en ligne — Architecture « 4+1 en 1 »

Un seul backend **FastAPI + SQLite + WebSockets** sert **5 interfaces dédiées** synchronisées en temps réel sur mobile, tablette et ordinateur :

| Interface | URL Live | Rôle dans le flux |
|---|---|---|
| **Portail Multi-Smartphones** | [kabo.pentalightcode.com/](https://kabo.pentalightcode.com/) | Hub de lancement avec QR codes d'accès direct aux 5 rôles |
| **1. Acheteur (Client)** | [`/client`](https://kabo.pentalightcode.com/client) | Choix du Point Relais unique, jauge dynamique `3/4 → 4/4`, paiement MoMo simulé, ticket QR + code 6 chiffres et suivi live |
| **2. Grossiste (Kpota)** | [`/grossiste`](https://kabo.pentalightcode.com/grossiste) | Réception instantanée des bons `4/4`, préparation des cartons scellés (`6 800 FCFA`), gestion disponibilité stock |
| **3. Chauffeur Tricycle** | [`/chauffeur`](https://kabo.pentalightcode.com/chauffeur) | Règle stricte `≥ 5 cartons` (`2 000 FCFA` garantis), contrôle photo dépôt, signalement d'arrivée au relais |
| **4. Commerçante Relais** | [`/relais`](https://kabo.pentalightcode.com/relais) | Ouverture contradictoire, scanner QR caméra + saisie 6 chiffres, wallet commissions live (`+100 F/part`), signalement avarie |
| **5. Cockpit Admin** | [`/admin`](https://kabo.pentalightcode.com/admin) | Supervision temps réel, audit comptable au franc près, métriques M+1, simulation alerte H-4, indemnisation avaries et Reset Démo |

---

## Arithmétique Financière (Option A — Au franc près)

Sur un carton standard vendu en **4 parts de `2 000 FCFA`** (`8 000 FCFA` collectés, contre `9 000 FCFA` au détail) :

| Poste | Par carton | Projection M+1 *(25 relais × 10 cartons/sem = 1 000 cartons/mois)* |
|---|---|---|
| **Collecte totale clients** | `8 000 FCFA` | `8 000 000 FCFA` |
| **Achat grossiste (carton scellé)** | `6 800 FCFA` | `6 800 000 FCFA` |
| **Transporteur tricycle** | `400 FCFA` | `400 000 FCFA` |
| **Commission commerçante relais** *(100 F × 4)* | `400 FCFA` | `400 000 FCFA` |
| **Frais Mobile Money (1,5 %)** | `120 FCFA` | `120 000 FCFA` |
| **Fonds de Réserve Avaries** | `30 FCFA` | `30 000 FCFA` |
| **Bénéfice Net Pur KABO** *(280 F avant réserve)* | **`250 FCFA`** | **`250 000 FCFA`** |
| **Pouvoir d'achat restitué aux ménages** | **`1 000 FCFA`** | **`1 000 000 FCFA`** |

---

## Cycle de vie temps réel (Machine à états)

```text
OUVERT (0..3/4 parts)
  │  └─► Timeout 48h sans 4/4 ──► ANNULE_REMBOURSE
  ▼  4e part payée (8 000 F collectés + auto-ouverture d'un nouveau pool 0/4)
COMPLET_A_PREPARER       [/grossiste : carton scellé sorti du stock]
  ▼
PRET_ENLEVEMENT          [/chauffeur : incrémente la jauge 5 cartons min.]
  ▼  Départ autorisé uniquement si nombre_cartons >= 5
EN_LIVRAISON             [Suivi live sur /client, /relais et /admin]
  ▼  Ouverture contradictoire Chauffeur ↔ Commerçante au comptoir
DISPONIBLE_AU_RELAIS     [Parts passent à DISPONIBLE_RETRAIT]
  ▼  Scan QR ou code 6 chiffres irrévocable (+100 FCFA wallet relais)
ARCHIVE_SOLDE
```

---

## Stack Technique & Structure du Dépôt

- **Backend :** Python 3.12+, **FastAPI**, **Uvicorn**, **Pydantic v2**, **SQLite** (`PRAGMA foreign_keys = ON`, mode WAL, transactions atomiques `BEGIN IMMEDIATE`) et **WebSockets** natifs (`/ws/live`).
- **Frontend PWA :** HTML5, Tailwind CSS, Vanilla JavaScript responsive (mobile, tablette, desktop), `qrcodejs` et `html5-qrcode` (scanner caméra HTTPS + fallback 6 chiffres).
- **Tests :** `pytest` + `httpx` (tests E2E complets : flux 4+1, règle des 5 cartons, anti-double réservation `409`, anti-double scan QR `409`, arithmétique Option A, litiges, alerte H-4 et Reset Démo).

```text
├── backend/
│   ├── __init__.py
│   ├── main.py            # App FastAPI, routes PWA, statiques /shared, WebSocket /ws/live, /health
│   ├── database.py        # DDL SQLite, seed Abomey-Calavi (4+1 cartons), reset démo
│   ├── schemas.py         # Modèles Pydantic stricts
│   ├── services.py        # Règles métier, arithmétique Option A, H-4 TTL, tokens QR
│   └── requirements.txt
├── frontend/
│   ├── shared/            # Client WebSocket (kabo.js), styles.css, manifest.json, icon.svg
│   ├── index.html         # /
│   ├── client.html        # /client
│   ├── grossiste.html     # /grossiste
│   ├── chauffeur.html     # /chauffeur
│   ├── relais.html        # /relais
│   └── admin.html         # /admin
├── tests/
│   └── test_kabo_flow.py  # Suite E2E automatisée
├── Dockerfile             # Image conteneur prête pour production
├── render.yaml            # Déploiement Render + health check /health
├── pyproject.toml         # Configuration pytest
└── start.sh               # Lancement Uvicorn avec --proxy-headers pour HTTPS / WSS
```

---

## Démarrage Local & Tests

```bash
# 1. Créer l'environnement virtuel et installer les dépendances
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt

# 2. Lancer les tests E2E automatisés
.venv/bin/pytest -v

# 3. Démarrer l'application unifiée sur http://127.0.0.1:8000
./start.sh
```

La base `kabo_core.db` est automatiquement initialisée et peuplée au démarrage (`lifespan`) avec les données de démonstration d'Abomey-Calavi (4 cartons prêts sur la tournée `tour-agori-01` + `pool-live-01` à `3/4` chez *Boutique Maman Grâce*).

### Déploiement Production

L'application fonctionne derrière un reverse-proxy TLS (`--proxy-headers --forwarded-allow-ips='*'`) via `render.yaml` ou `Dockerfile`, avec WebSockets sécurisés `wss://`. Endpoint de santé : `GET /health`.

---

## Scénario de Démonstration Live (5 minutes)

1. **`0:00 – 1:00` (`/client`) :** montrer le pool Spaghettis à `3/4` chez *Boutique Maman Grâce* (`2 000 FCFA` la part au lieu de `2 250 FCFA`).
2. **`1:00 – 2:00` (`/client` + `/grossiste`) :** acheter la 4e part via Mobile Money simulé $\rightarrow$ jauge à `4/4`, QR Code + code 6 chiffres générés, et bon transmis en direct au grossiste.
3. **`2:00 – 3:00` (`/grossiste` + `/chauffeur`) :** le grossiste valide le carton scellé (`6 800 FCFA`), débloquant la tournée à `5/5` (`2 000 FCFA` garantis). Le chauffeur démarre puis signale son arrivée au relais.
4. **`3:00 – 4:00` (`/relais`) :** ouverture contradictoire des 5 cartons, puis scan caméra du QR Code client (ou saisie du code 6 chiffres) $\rightarrow$ remise irrévocable et `+100 FCFA` crédités en direct sur le wallet de Maman Grâce (et blocage immédiat si on re-scanne le même ticket).
5. **`4:00 – 5:00` (`/admin`) :** grand livre d'audit Option A en temps réel et projection M+1 (`250 000 FCFA` de bénéfice net pur/mois + `30 000 FCFA` de réserve avaries + `1 000 000 FCFA` restitués aux ménages). Bouton **Reset Démo** pour repartir en 1 clic.
