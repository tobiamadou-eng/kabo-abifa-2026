# KABO — Architecture « 4+1 en 1 » (ABIFA 2026)

Application unifiée **FastAPI + SQLite + WebSockets + PWA Responsive** dédiée à l'achat groupé en Point Relais.

## Structure du dépôt

- `backend/` : API REST FastAPI, base SQLite (`kabo_core.db`) auto-initialisée au démarrage (`lifespan`), WebSockets temps réel (`/ws/live`).
- `frontend/` : 5+1 interfaces PWA responsive (`/`, `/client`, `/grossiste`, `/chauffeur`, `/relais`, `/admin`) et assets partagés (`/shared`).
- `tests/` : suite E2E `pytest` (`tests/test_kabo_flow.py`).

## Démarrage local

```bash
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
./start.sh
```

Puis ouvrir `http://127.0.0.1:8000` (portail) ou `/client`, `/grossiste`, `/chauffeur`, `/relais`, `/admin`.

## Tests automatisés

```bash
.venv/bin/pytest -v
```

## Déploiement en ligne (`kabo.pentalightcode.com`)

Prêt pour **Render** (`render.yaml`), **Railway / Koyeb / Fly.io** ou **Docker** (`Dockerfile`) avec support HTTPS proxy et WebSockets `wss://`.
