"""Point d'entrée FastAPI KABO (API REST, WebSockets /ws/live, PWA 4+1)."""

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List

from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.database import init_db
from backend.schemas import (
    DemarrerTourneeRequest,
    RejoindrePoolRequest,
    ScanRetraitRequest,
    SignalerLitigeRequest,
)
from backend import services

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
SHARED_DIR = FRONTEND_DIR / "shared"


class ConnectionManager:
    """Gestionnaire WebSocket temps réel partagé entre les 5 interfaces."""

    def __init__(self) -> None:
        self.active: List[WebSocket] = []

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.active.append(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        if websocket in self.active:
            self.active.remove(websocket)

    async def broadcast(self, message: Dict[str, Any]) -> None:
        stale: List[WebSocket] = []
        for ws in list(self.active):
            try:
                await ws.send_json(message)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)


ws_manager = ConnectionManager()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(reset=False)
    yield


app = FastAPI(
    title="KABO API — Arbitrage & Logistique Relais-First",
    version="1.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://kabo.pentalightcode.com",
        "https://pentalightcode.com",
        "https://www.pentalightcode.com",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
    allow_origin_regex=r"^https://([a-z0-9-]+\.)?pentalightcode\.com$|^https?://(localhost|127\.0\.0\.1|192\.168\.\d+\.\d+)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

if SHARED_DIR.exists():
    app.mount("/shared", StaticFiles(directory=str(SHARED_DIR)), name="shared")


# =========================================================================
# HEALTH & PAGES PWA (4+1)
# =========================================================================

@app.api_route("/health", methods=["GET", "HEAD"])
def health() -> Dict[str, str]:
    return {"status": "ok", "service": "kabo"}


@app.api_route("/", methods=["GET", "HEAD"])
def page_index() -> FileResponse:
    target = FRONTEND_DIR / "index.html"
    if not target.exists():
        target = FRONTEND_DIR / "client.html"
    return FileResponse(str(target))


@app.get("/demo")
def page_demo() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "demo.html"))


@app.get("/client")
def page_client() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "client.html"))


@app.get("/grossiste")
def page_grossiste() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "grossiste.html"))


@app.get("/chauffeur")
def page_chauffeur() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "chauffeur.html"))


@app.get("/relais")
def page_relais() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "relais.html"))


@app.get("/admin")
def page_admin() -> FileResponse:
    return FileResponse(str(FRONTEND_DIR / "admin.html"))


# =========================================================================
# WEBSOCKET TEMPS RÉEL
# =========================================================================

@app.websocket("/ws/live")
async def websocket_live(websocket: WebSocket, role: str = Query(default="client")) -> None:
    await ws_manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_manager.disconnect(websocket)
    except Exception:
        ws_manager.disconnect(websocket)


# =========================================================================
# API CLIENT
# =========================================================================

@app.get("/api/relais")
def api_list_relais():
    return services.list_relais()


@app.get("/api/relais/{relais_id}/pools")
def api_get_relais_pools(relais_id: str):
    return services.get_relais_pools(relais_id)


@app.post("/api/pools/{pool_id}/rejoindre", status_code=201)
async def api_rejoindre_pool(pool_id: str, payload: RejoindrePoolRequest):
    resp, ws_event = services.rejoindre_pool(pool_id, payload)
    await ws_manager.broadcast(ws_event)
    return resp


@app.get("/api/parts/{part_id}")
def api_get_part(part_id: str):
    return services.get_part_details(part_id)


# =========================================================================
# API GROSSISTE
# =========================================================================

@app.get("/api/grossiste/{grossiste_id}/dashboard")
def api_grossiste_dashboard(grossiste_id: str):
    return services.get_grossiste_dashboard(grossiste_id)


@app.post("/api/grossiste/pools/{pool_id}/preparer")
async def api_grossiste_preparer(pool_id: str):
    resp, ws_event = services.preparer_carton_grossiste(pool_id)
    await ws_manager.broadcast(ws_event)
    return resp


@app.post("/api/grossiste/produits/{produit_id}/toggle-stock")
async def api_grossiste_toggle_stock(produit_id: str):
    resp, ws_event = services.toggle_produit_stock(produit_id)
    await ws_manager.broadcast(ws_event)
    return resp


# =========================================================================
# API CHAUFFEUR TRICYCLE
# =========================================================================

@app.get("/api/chauffeur/tournees")
def api_chauffeur_tournees():
    return services.list_chauffeur_tournees()


@app.post("/api/chauffeur/tournees/{tournee_id}/demarrer")
async def api_chauffeur_demarrer(tournee_id: str, payload: DemarrerTourneeRequest):
    resp, ws_event = services.demarrer_tournee(tournee_id, payload)
    await ws_manager.broadcast(ws_event)
    return resp


@app.post("/api/chauffeur/tournees/{tournee_id}/arriver-relais")
async def api_chauffeur_arriver(tournee_id: str):
    resp, ws_event = services.signaler_arrivee_relais(tournee_id)
    await ws_manager.broadcast(ws_event)
    return resp


# =========================================================================
# API POINT RELAIS (COMMERÇANTE)
# =========================================================================

@app.get("/api/relais/{relais_id}/dashboard")
def api_relais_dashboard(relais_id: str):
    return services.get_relais_dashboard(relais_id)


@app.post("/api/relais/{relais_id}/recevoir-tournee/{tournee_id}")
async def api_relais_recevoir_tournee(relais_id: str, tournee_id: str):
    resp, ws_event = services.recevoir_tournee_relais(relais_id, tournee_id)
    await ws_manager.broadcast(ws_event)
    return resp


@app.post("/api/relais/scan-retrait")
async def api_relais_scan_retrait(payload: ScanRetraitRequest):
    resp, ws_event = services.scan_retrait_comptoir(payload)
    await ws_manager.broadcast(ws_event)
    return resp


@app.post("/api/relais/signaler-litige")
async def api_relais_signaler_litige(payload: SignalerLitigeRequest):
    resp, ws_event = services.signaler_litige_relais(payload)
    await ws_manager.broadcast(ws_event)
    return resp


# =========================================================================
# API ADMIN SUPERVISEUR
# =========================================================================

@app.get("/api/admin/overview")
def api_admin_overview():
    return services.get_admin_overview()


@app.get("/api/admin/metriques-m1")
def api_admin_metriques_m1():
    return services.get_admin_metriques_m1()


@app.post("/api/admin/litiges/{part_id}/indemniser")
async def api_admin_indemniser_litige(part_id: str):
    resp, ws_event = services.indemniser_litige_admin(part_id)
    await ws_manager.broadcast(ws_event)
    return resp


@app.post("/api/admin/simuler-timeout-h4")
async def api_admin_simuler_timeout():
    resp, ws_event = services.simuler_timeout_h4()
    await ws_manager.broadcast(ws_event)
    return resp


@app.post("/api/admin/reset-demo")
async def api_admin_reset_demo():
    resp, ws_event = services.reset_demo_db()
    await ws_manager.broadcast(ws_event)
    return resp
