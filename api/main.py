"""Le serveur — les portes d'entrée du site (FastAPI).

Tout ce que le navigateur peut demander passe par ici. Les portes :

COMPTES — /api/auth/signup, /api/auth/login, /api/auth/me,
/api/history (lire et effacer). Quand une question arrive AVEC un
jeton de compte, _user_context vérifie le jeton ET consomme un
message du quota du jour — AVANT de répondre (quota épuisé = 402).

CHAT — /api/chat (réponse complète) et /api/chat/stream (mot à
mot, en SSE). Les deux appellent api/chat.py directement.
/api/search est à part : il rend le résultat BRUT de la recherche
hybride (lignes SQL + passages), sans passer par le modèle.

DONNÉES — /api/reports, /api/pdfs, /api/pdf (le relais qui permet
d'afficher les PDF de l'AMMC dans le site : leur serveur interdit
l'affichage encadré, le nôtre retire l'en-tête bloquant ; seuls
les domaines en .ammc.ma sont acceptés), /api/tables, /api/chunks,
/api/companies, et les portes base de données : /api/db/status,
/api/companies/db, .../metrics, .../financials, .../shareholders.

ADMIN ET MESURE — /api/admin/* (comptes, historiques, mots de
passe), /api/track et /api/analytics* (le journal des événements,
api/analytics.py).

LES GARDES, avant chaque porte (middleware) :
- le jeton d'API (API_TOKEN), si configuré : sans lui, 401 — et
  la tentative est journalisée ;
- la limite de débit sur le chat : RATE_LIMIT_PER_MIN (20 par
  minute et par IP par défaut) — au-delà, 429 ;
- l'IP réelle du visiteur est récupérée derrière le proxy
  (en-têtes Cloudflare), sinon tous les visiteurs n'en feraient
  qu'un.
Et deux services de fond : un SURVEILLANT qui, toutes les 4
secondes, indexe tout nouveau PDF déposé (si WATCH_ENABLED), et
la dégradation gracieuse : si PostgreSQL est absent, le site
continue en mode vecteur seul (_DB_AVAILABLE).

Correction V2 déclarée : le secours « vecteur seul » de
/api/search appelait retrieve() avec la même signature fausse
que l'ancien adaptateur — il reçoit maintenant la collection,
comme api/chat.py l'exige.
"""
import asyncio
import csv
import json
import re
import secrets
import sys
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal, Optional

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from api import auth
from api.analytics import (append_event, get_anon_convos, get_deep, get_summary,
                           get_visitors, is_private_ip)

from extraction.build_index import (build_index, find_pdfs, iter_reports,
                                    load_registry, load_scraper_meta)
from api.chat import answer, answer_stream_tokens, invalidate, is_local_only, load_store, resolve_context
from api.suggest import suggest_questions
from api.pdf_resolver import (cache_key_for, evict_cache_to_cap,
                              extract_pdf_file_url, is_pdf_file_url)
from api.pdf_pages import render_page_jpeg
from starlette.concurrency import run_in_threadpool
from config import (API_TOKEN, CHUNKS_DIR, CORS_ORIGINS, LLM_MODEL, PDFS_DIR,
                    RATE_LIMIT_PER_MIN, RAW_DIR, WATCH_ENABLED)
from extraction.extract import sanitize_stem

# Optional PostgreSQL-backed retrieval (graceful degradation if DB not running)
from db.models import ChatHistory
from db.session import get_db

try:
    from db.session import check_connection
    from retrieval.hybrid_retriever import HybridRetriever
    from retrieval.sql_retriever import SQLRetriever
    _DB_AVAILABLE = check_connection()
except Exception:
    _DB_AVAILABLE = False

_hybrid: Optional["HybridRetriever"] = None
_sql: Optional["SQLRetriever"] = None

def _get_hybrid() -> "HybridRetriever":
    global _hybrid
    if _hybrid is None:
        from retrieval.hybrid_retriever import HybridRetriever
        _hybrid = HybridRetriever()
    return _hybrid

def _get_sql() -> "SQLRetriever":
    global _sql
    if _sql is None:
        from retrieval.sql_retriever import SQLRetriever
        _sql = SQLRetriever()
    return _sql

WATCH_INTERVAL = 4
_INGEST_LOCK = threading.Lock()
_FAILED: dict[str, float] = {}


@asynccontextmanager
async def _lifespan(app):
    if WATCH_ENABLED:
        threading.Thread(target=_watch_directory, daemon=True).start()
    yield


app = FastAPI(
    title="Module d'analyse des publications financieres AMMC",
    version="1.0.0",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_CHAT_PATHS = {"/api/chat", "/api/chat/stream"}
_PDF_PATH = "/api/pdf"
_PDF_PAGE_PATH = "/api/pdf/page"
_RATE_HITS: dict[str, deque[float]] = {}
_RATE_LOCK = threading.Lock()


def _client_ip(request: Request) -> str:
    """Real visitor IP, honouring the reverse proxy in front of the app.

    Production binds the container to loopback only (docker-compose.prod.yml),
    so request.client.host is the proxy/Cloudflare edge and every visitor would
    otherwise collapse into a single identity with a "Private Network" location.
    These headers are only trustworthy because nothing else can reach the port.
    """
    for header in ("cf-connecting-ip", "x-real-ip"):
        value = request.headers.get(header, "").strip()
        if value:
            return value
    forwarded = request.headers.get("x-forwarded-for", "")
    hops = [hop.strip() for hop in forwarded.split(",") if hop.strip()]
    for hop in hops:
        if not is_private_ip(hop):
            return hop
    if hops:
        return hops[0]
    return request.client.host if request.client else ""


@app.middleware("http")
async def _api_guard(request: Request, call_next):
    if request.method == "OPTIONS":
        return await call_next(request)
    if request.url.path.startswith("/api"):
        ua = request.headers.get("user-agent", "")
        ip = _client_ip(request)
        if API_TOKEN:
            provided = request.headers.get("x-api-token", "")
            if not provided:
                auth = request.headers.get("authorization", "")
                if auth[:7].lower() == "bearer ":
                    provided = auth[7:].strip()
                elif request.method == "GET" and request.url.path.rstrip("/") in (_PDF_PATH, _PDF_PAGE_PATH):
                    provided = request.query_params.get("token", "")
            if not secrets.compare_digest(provided, API_TOKEN):
                # Someone guessing the API token — record it so a failed
                # attempt shows up in the dashboard instead of vanishing.
                await asyncio.to_thread(
                    append_event, "error", ua, ip, "",
                    {"kind": "unauthorized", "path": request.url.path},
                )
                return JSONResponse({"detail": "unauthorized"}, status_code=401)
        if request.url.path.rstrip("/") in _CHAT_PATHS:
            rate_key = ip or "unknown"
            now = time.time()
            with _RATE_LOCK:
                hits = _RATE_HITS.setdefault(rate_key, deque())
                while hits and now - hits[0] > 60:
                    hits.popleft()
                limited = len(hits) >= RATE_LIMIT_PER_MIN
                if not limited:
                    hits.append(now)
            if limited:
                await asyncio.to_thread(
                    append_event, "error", ua, ip, "",
                    {"kind": "rate_limited", "path": request.url.path},
                )
                return JSONResponse(
                    {"detail": "trop de requetes, reessayez dans un instant"},
                    status_code=429,
                )
    return await call_next(request)

DIST = ROOT / "frontend" / "dist"


def _pending_pdfs(stems: set[str]) -> list[Path]:
    pending = []
    for r in iter_reports():
        stem = r["stem"]
        if stem in stems:
            continue
        p = r["pdf"]
        try:
            mtime = p.stat().st_mtime
        except OSError:
            continue
        if _FAILED.get(stem) == mtime:
            continue
        pending.append(p)
    return pending


def _ingest_new() -> int:
    with _INGEST_LOCK:
        stems = {r["stem"] for r in load_registry()}
        pending = _pending_pdfs(stems)
        if not pending:
            return 0
        try:
            n = build_index(force=False)
            if n:
                invalidate()
                _FAILED.clear()
            return n
        except Exception as exc:
            pending_map = {
                r["stem"]: r["pdf"] for r in iter_reports() if r["pdf"] in pending
            }
            if not pending_map:
                pending_map = {sanitize_stem(p.name): p for p in pending}
            for stem, p in pending_map.items():
                try:
                    _FAILED[stem] = p.stat().st_mtime
                except OSError:
                    pass
            print(f"[ingest] {type(exc).__name__}: {exc}")
            return 0


def _watch_directory() -> None:
    while True:
        time.sleep(WATCH_INTERVAL)
        try:
            n = _ingest_new()
            if n:
                print(f"[watch] {n} nouveau(x) rapport(s) indexe(s)")
        except Exception as exc:
            print(f"[watch] {type(exc).__name__}: {exc}")


def _total_counts():
    reg = {}
    try:
        reg = {r["stem"]: r for r in load_registry()}
    except Exception:
        reg = {}
    store = load_store()
    chunks = 0
    try:
        chunks = store.count() if store else 0
    except Exception:
        chunks = 0
    return reg, store, chunks


class TrackRequest(BaseModel):
    type: Literal[
        "visit", "demo_login", "demo_message", "demo_exhausted",
        "login_attempt", "signup", "chat_message", "pdf_open", "company_select",
        "logout", "error",
    ]
    role: Literal["", "demo", "admin", "user"] = ""
    meta: dict = {}


@app.post("/api/track")
async def track(req: TrackRequest, request: Request):
    ua = request.headers.get("user-agent", "")
    append_event(req.type, ua=ua, ip=_client_ip(request), role=req.role, meta=req.meta)
    return {"ok": True}


@app.get("/api/analytics")
def analytics():
    return get_summary()


@app.get("/api/analytics/visitors")
def analytics_visitors(limit: int = Query(200, ge=1, le=1000)):
    return {"visitors": get_visitors(limit)}


@app.get("/api/analytics/deep")
def analytics_deep(visitors: int = Query(300, ge=1, le=1000)):
    """Single call for the whole admin dashboard.

    The dashboard needs ~9 different views; issuing one request keeps the
    30s auto-refresh from opening a burst of connections, and guarantees every
    card is rendered from a single consistent snapshot of the event log.
    """
    return get_deep(visitors)


class ChatRequest(BaseModel):
    message: str
    history: list[dict] = []
    rapport: str | None = None
    company: str | None = None
    year: str | None = None
    sector: str | None = None
    # Étape Conversations : l'identifiant de la conversation en
    # cours et son fil AVANT cet échange — ils ne servent qu'à
    # l'historique du compte (le serveur y ajoute la nouvelle
    # paire avant de stocker).
    conversation_id: str | None = None
    thread: list[dict] = []
    # client-declared role, purely for analytics attribution
    role: Literal["", "demo", "admin", "user"] = ""
    # account session token; when present the daily quota is enforced and the
    # Q&A is saved to the user's server-side history
    token: str = ""


class SignupRequest(BaseModel):
    full_name: str
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


def _bearer_token(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return ""


def _user_context(request_token: str, *, consume: bool = True) -> tuple:
    """Authorize an account token and consume one daily message.

    Returns (db, user). Raises 503/401/402 (via HTTPException) when the
    database is down, the token is invalid, or the daily quota is used up.

    Étape 60 : avec consume=False, la session est validée mais le
    quota n'est ni consommé ni exigé — réservé aux messages que la
    couche conversation répond localement (salutations, aide…).
    """
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    db = get_db().__enter__()
    try:
        user = auth.get_user_by_token(db, request_token)
        if user is None:
            raise HTTPException(status_code=401, detail="Session invalide ou expirée.")
        if consume:
            try:
                auth.consume_message(db, user)
            except auth.QuotaExceeded:
                raise HTTPException(
                    status_code=402,
                    detail=f"Quota quotidien atteint ({auth.DAILY_QUOTA} messages). Revenez demain.",
                )
        return db, user
    except Exception:
        db.close()
        raise


# ── Account routes ──────────────────────────────────────────────────────────

@app.post("/api/auth/signup")
def signup(req: SignupRequest, request: Request):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    try:
        with get_db() as db:
            user = auth.signup(db, req.full_name, req.email, req.password)
            left = auth.quota_left(db, user)
            result = {
                "user": auth.public_user(user),
                "token": user.token,
                "quota_day": auth.DAILY_QUOTA,
                "quota_left": left,
                "quota_unlimited": auth.is_unlimited(user),
            }
    except auth.AuthError as exc:
        tracking = {"email": req.email, "ok": False, "reason": exc.message[:200]}
        try:
            append_event("signup", ua=request.headers.get("user-agent", ""),
                         ip=_client_ip(request), role="user", meta=tracking)
        except Exception:
            pass
        raise HTTPException(status_code=exc.status, detail=exc.message)
    try:
        append_event("signup", ua=request.headers.get("user-agent", ""),
                     ip=_client_ip(request), role="user", meta={"email": user.email, "ok": True})
    except Exception:
        pass
    return result


@app.post("/api/auth/login")
def login(req: LoginRequest, request: Request):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    try:
        with get_db() as db:
            user = auth.login(db, req.email, req.password)
            left = auth.quota_left(db, user)
            result = {
                "user": auth.public_user(user),
                "token": user.token,
                "quota_day": auth.DAILY_QUOTA,
                "quota_left": left,
                "quota_unlimited": auth.is_unlimited(user),
            }
    except auth.AuthError as exc:
        try:
            append_event("login_attempt", ua=request.headers.get("user-agent", ""),
                         ip=_client_ip(request), role="user",
                         meta={"email": req.email, "ok": False})
        except Exception:
            pass
        raise HTTPException(status_code=exc.status, detail=exc.message)
    try:
        append_event("login_attempt", ua=request.headers.get("user-agent", ""),
                     ip=_client_ip(request), role="user",
                     meta={"email": user.email, "ok": True})
    except Exception:
        pass
    return result


@app.get("/api/auth/me")
def auth_me(request: Request):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    with get_db() as db:
        user = auth.get_user_by_token(db, _bearer_token(request))
        if user is None:
            raise HTTPException(status_code=401, detail="Session invalide ou expirée.")
        left = auth.quota_left(db, user)
        result = {
            "user": auth.public_user(user),
            "token": user.token,
            "quota_day": auth.DAILY_QUOTA,
            "quota_left": left,
            "quota_unlimited": auth.is_unlimited(user),
        }
    return result


def _clean_thread(raw) -> list[dict]:
    """Étape Conversations : le fil envoyé par le client,
    nettoyé avant stockage — rôles connus seulement, contenus
    texte, 60 messages au plus. Le client envoie le fil AVANT
    l'échange en cours ; _thread_for_storage y ajoute la
    nouvelle paire."""
    out = []
    for m in (raw or [])[:60]:
        if not isinstance(m, dict):
            continue
        role = m.get("role")
        content = m.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        out.append({"role": role, "content": content[:40000]})
    return out


def _thread_for_storage(request: ChatRequest, reply: str) -> list[dict]:
    """Le fil complet à stocker pour la conversation : le fil
    nettoyé du client + la paire qui vient d'être échangée."""
    thread = _clean_thread(request.thread)
    thread.append({"role": "user", "content": (request.message or "")[:40000]})
    thread.append({"role": "assistant", "content": (reply or "")[:40000]})
    return thread[-60:]


# Le libellé d'une source se termine par « , p.106 », parfois
# précédé de l'année : « COSUMAR (2024), p.106 ».
_SOURCE_LABEL_TAIL_RE = re.compile(r"\s*(\(\d{4}\)\s*)?,\s*p\.\d+\s*$")


def _company_for_history(request: ChatRequest, sources) -> str | None:
    """La société à ranger dans l'historique : la sélection de
    la barre latérale si elle existe ; sinon celle que la
    réponse cite réellement (le libellé de sa première
    source). Avant, sans sélection, l'entrée de conversation
    restait sans société alors que la réponse parlait d'une
    société précise — le badge manquait dans la liste."""
    if request.company:
        return request.company
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        name = _SOURCE_LABEL_TAIL_RE.sub("", s.get("label") or "").strip()
        if name:
            return name
    return request.company


@app.get("/api/history")
def history(request: Request, limit: int = Query(200, ge=1, le=500)):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    with get_db() as db:
        user = auth.get_user_by_token(db, _bearer_token(request))
        if user is None:
            raise HTTPException(status_code=401, detail="Session invalide ou expirée.")
        messages = auth.get_history(db, user, limit)
    return {"messages": messages}


@app.delete("/api/history")
def history_delete(request: Request):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    with get_db() as db:
        user = auth.get_user_by_token(db, _bearer_token(request))
        if user is None:
            raise HTTPException(status_code=401, detail="Session invalide ou expirée.")
        db.query(ChatHistory).filter(ChatHistory.user_id == user.id).delete()
    return {"ok": True}


@app.delete("/api/history/{item_id}")
def history_item_delete(item_id: int, request: Request):
    """Étape Conversations : la suppression d'UN élément —
    avant, elle n'existait que côté affichage et l'élément
    réapparaissait au rechargement."""
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    with get_db() as db:
        user = auth.get_user_by_token(db, _bearer_token(request))
        if user is None:
            raise HTTPException(status_code=401, detail="Session invalide ou expirée.")
        if not auth.delete_history_item(db, user, item_id):
            raise HTTPException(status_code=404, detail="Élément introuvable.")
    return {"ok": True}


@app.get("/api/admin/users")
def admin_users(request: Request, limit: int = Query(500, ge=1, le=2000)):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    with get_db() as db:
        return auth.admin_users(db, limit)


@app.get("/api/admin/users/{user_id}/history")
def admin_user_history(user_id: int, request: Request, limit: int = Query(100, ge=1, le=500)):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    with get_db() as db:
        result = auth.admin_user_history(db, user_id, limit)
    if result is None:
        raise HTTPException(status_code=404, detail="Compte introuvable.")
    return result


class AdminResetPasswordBody(BaseModel):
    password: Optional[str] = None


@app.get("/api/admin/anon")
def admin_anon(limit: int = Query(200, ge=1, le=1000)):
    convos = get_anon_convos(limit)
    return {"total": len(convos), "convos": convos}


@app.post("/api/admin/users/{user_id}/reset-password")
def admin_reset_password(user_id: int, body: Optional[AdminResetPasswordBody] = None):
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="Base de données indisponible.")
    try:
        with get_db() as db:
            result = auth.admin_reset_password(db, user_id, body.password if body else None)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    if result is None:
        raise HTTPException(status_code=404, detail="Compte introuvable.")
    return result


def _read_csv(name: str) -> list[dict]:
    path = RAW_DIR / name / f"{name}.csv"
    if not path.exists():
        return []
    tables: dict[tuple[int, int], list[list[str]]] = {}
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            key = (int(row["page"]), int(row["tableau"]))
            cols = [
                row[f"col{i}"].strip()
                for i in range(1, 13)
                if row.get(f"col{i}", "").strip()
            ]
            if any(cols):
                tables.setdefault(key, []).append(cols)
    return [
        {"rapport": name, "page": p, "table": t, "rows": rows[:60]}
        for (p, t), rows in sorted(tables.items())
    ]


@app.get("/api/health")
def health():
    _, store, chunks = _total_counts()
    return {
        "ok": True,
        "model": LLM_MODEL,
        "rapports": len(load_registry()),
        "index": chunks > 0,
        "chunks": chunks,
    }


@app.get("/api/reports")
def reports():
    reg, store, chunks = _total_counts()
    items = list(reg.values())
    total_pages = sum(r.get("pages") or 0 for r in items)
    total_rows = sum(r.get("csv_rows") or 0 for r in items)
    return {
        "rapports": items,
        "total": {
            "rapports": len(items),
            "pages": total_pages,
            "chunks": chunks,
            "csv_rows": total_rows,
            "index": chunks > 0,
        },
    }


@app.post("/api/ingest")
def ingest():
    try:
        n = _ingest_new()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"{type(exc).__name__}: {exc}")
    reg, _, chunks = _total_counts()
    return {"added": n, "total_chunks": chunks, "rapports": len(reg)}


@app.get("/api/metrics")
def metrics():
    path = ROOT / "data" / "metrics.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


@app.get("/api/pdfs")
def pdfs():
    meta = load_scraper_meta()
    indexed = {r["stem"] for r in load_registry()}
    out = []
    for stem, m in meta.items():
        if stem not in indexed:
            continue
        if not m.get("document_url"):
            continue
        out.append({
            "stem": stem,
            "company": m.get("company", stem),
            "company_normalized": m.get("company_normalized", stem),
            "year": m.get("year", ""),
            "sector": m.get("sector", ""),
            "url": m["document_url"],
        })
    out.sort(key=lambda r: (r["company"], int(r["year"] or 0), r["stem"]))
    return out


# Étape 57 — mémoire des résolutions page AMMC → fichier PDF.
# Résoudre une page prend un aller-retour chez l'AMMC ; le résultat ne
# change pas, donc on le garde pour la vie du serveur.
_PDF_FILE_CACHE: dict[str, str] = {}

# Étape 58 — cache DISQUE des fichiers PDF (data/pdfs/cache, volume
# persistant en production). Plafond : au-delà, les plus vieux fichiers
# sont supprimés (voir evict_cache_to_cap).
_PDF_CACHE_DIR = PDFS_DIR / "cache"
_PDF_CACHE_CAP_BYTES = 500 * 1024 * 1024


@app.get("/api/pdf")
async def pdf_proxy(request: Request):
    """Proxy un PDF AMMC pour l'afficher dans la visionneuse integree.

    Le serveur source envoie `X-Frame-Options: SAMEORIGIN`, donc on ne peut pas
    l'encadrer directement depuis le navigateur : on transit par notre backend
    (meme origine) en retirant l'entete bloquant et en relayant le Range.

    Étape 57 — l'adresse reçue vise la PAGE du document chez l'AMMC,
    pas le fichier : on lit d'abord la page et on y cherche le lien
    « Pièce jointe » (api/pdf_resolver.py), puis on sert le vrai
    fichier. Avant ce correctif, la page HTML partait avec l'étiquette
    « application/pdf » et la visionneuse restait blanche.

    Étape 58 — le fichier est téléchargé UNE fois et gardé sur le
    disque du serveur, puis servi par FileResponse : longueur exacte
    (Content-Length) et lectures par morceaux (Range/206) comprises.
    L'ancien envoi « en flux », sans longueur et sans Range, était
    refusé par la visionneuse PDF d'iOS (cadre blanc, point « ? »).
    La mécanique vit dans _ensure_pdf_cached, partagée avec le rendu
    de page en image (Étape 59, /api/pdf/page).
    """
    url = request.query_params.get("url", "")
    cache_file = await _ensure_pdf_cached(url)
    return FileResponse(
        cache_file,
        media_type="application/pdf",
        headers={
            "Content-Disposition": "inline",
            "Cache-Control": "public, max-age=3600",
        },
    )


async def _ensure_pdf_cached(url: str) -> Path:
    """Amène le vrai fichier PDF d'une adresse AMMC dans le cache disque.

    Étapes : vérifier le domaine, résoudre la PAGE vers son fichier
    (Étape 57), télécharger le fichier s'il n'est pas déjà en cache
    (Étape 58). Renvoie le chemin du fichier en cache ; lève une
    HTTPException honnête (400/502) quand une étape échoue. Partagé
    par le relais PDF et par le rendu de page en image (Étape 59).
    """
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="URL PDF invalide.")
    try:
        host = (url.split("/")[2] or "").split(":")[0].lower()
    except Exception:
        host = ""
    if not host.endswith("ammc.ma"):
        raise HTTPException(status_code=400, detail="Domaine PDF non autorise.")

    cache_file = _PDF_CACHE_DIR / f"{cache_key_for(url)}.pdf"
    if cache_file.exists():
        return cache_file

    client = httpx.AsyncClient(
        follow_redirects=True,
        timeout=httpx.Timeout(300.0, connect=20.0),
        headers={"User-Agent": "Mozilla/5.0 (compatible; AMMC-Chatbot/1.0)"},
    )
    try:
        # Étape 57 — résoudre la page vers son fichier, si besoin.
        target = url
        if not is_pdf_file_url(url):
            target = _PDF_FILE_CACHE.get(url)
            if target is None:
                try:
                    page = await client.get(url)
                except Exception as exc:
                    raise HTTPException(
                        status_code=502,
                        detail=f"Page AMMC injoignable : {type(exc).__name__}",
                    )
                if page.status_code >= 400:
                    raise HTTPException(status_code=502, detail="Page AMMC indisponible.")
                content_type = page.headers.get("content-type", "")
                if "application/pdf" in content_type or page.content[:5] == b"%PDF-":
                    # La page redirigeait directement vers le fichier.
                    target = str(page.url)
                else:
                    target = extract_pdf_file_url(page.text, url)
                if not target:
                    raise HTTPException(
                        status_code=502,
                        detail="Aucun fichier PDF trouvé sur la page AMMC.",
                    )
                try:
                    target_host = (target.split("/")[2] or "").split(":")[0].lower()
                except Exception:
                    target_host = ""
                if not target_host.endswith("ammc.ma"):
                    raise HTTPException(
                        status_code=502, detail="Fichier PDF hors domaine AMMC."
                    )
                _PDF_FILE_CACHE[url] = target

        # Étape 58 — télécharger le fichier dans le cache disque.
        try:
            resp = await client.get(target)
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"PDF injoignable : {type(exc).__name__}"
            )
        if resp.status_code >= 400:
            raise HTTPException(status_code=502, detail="PDF indisponible.")
        if resp.content[:5] != b"%PDF-":
            raise HTTPException(
                status_code=502, detail="Le fichier résolu n'est pas un PDF."
            )
        try:
            _PDF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp_file = cache_file.with_suffix(".tmp")
            tmp_file.write_bytes(resp.content)
            tmp_file.replace(cache_file)  # renommage atomique : jamais de fichier à moitié écrit
        except OSError:
            raise HTTPException(
                status_code=502, detail="Cache PDF non inscriptible sur le serveur."
            )
        evict_cache_to_cap(_PDF_CACHE_DIR, _PDF_CACHE_CAP_BYTES, keep=cache_file)
        return cache_file
    finally:
        await client.aclose()


@app.get("/api/pdf/page")
async def pdf_page_image(request: Request, page: int = Query(1, ge=1)):
    """Une page d'un rapport AMMC, rendue en image JPEG (Étape 59).

    Sur iPhone, le lecteur PDF d'iOS dans un cadre ne montre que la
    première page : le téléphone demande donc les pages une à une en
    images, à partir du même fichier cache que le relais PDF.
    L'en-tête « X-Page-Count » donne le nombre total de pages, pour
    les boutons Précédent / Suivant du panneau.
    """
    url = request.query_params.get("url", "")
    cache_file = await _ensure_pdf_cached(url)
    rendered = await run_in_threadpool(render_page_jpeg, cache_file, page)
    if rendered is None:
        raise HTTPException(
            status_code=404, detail="Page inexistante dans ce rapport."
        )
    image, total = rendered
    return Response(
        content=image,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "public, max-age=86400",
            "X-Page-Count": str(total),
        },
    )


@app.get("/api/tables")
def tables(rapport: str | None = None):
    if rapport:
        names = [rapport]
    else:
        pdfs = sorted(p.stem for p in PDFS_DIR.glob("*.pdf")) if PDFS_DIR.is_dir() else []
        names = [r["stem"] for r in load_registry()] or pdfs
    out: list[dict] = []
    for name in names:
        out.extend(_read_csv(name))
    return out


@app.get("/api/chunks")
def chunks(rapport: str | None = None):
    out: list[dict] = []
    for f in sorted(CHUNKS_DIR.glob("*.json")):
        if rapport and f.stem != rapport:
            continue
        for c in json.loads(f.read_text(encoding="utf-8")):
            out.append({"rapport": c.get("report", f.stem), "page": c["page"], "text": c["text"]})
    return out[:500]


@app.get("/api/companies")
def companies():
    meta = load_scraper_meta()
    indexed = {r["stem"] for r in load_registry()}
    seen: dict[str, dict] = {}
    for stem, m in meta.items():
        if stem not in indexed:
            continue
        key = m.get("company_normalized", stem)
        if key not in seen:
            seen[key] = {
                "company": m.get("company", key),
                "company_normalized": key,
                "sector": m.get("sector", ""),
                "years": [],
            }
        year = m.get("year", "")
        if year and year not in seen[key]["years"]:
            seen[key]["years"].append(year)
    result = sorted(seen.values(), key=lambda x: x["company"])
    for r in result:
        r["years"] = sorted(r["years"], reverse=True)
    return result


_suggest_avail: dict = {"at": 0.0, "metrics": None, "statements": None}


def _suggest_availability():
    """Ce que la base sait RÉPONDRE, pour que le suggesteur ne
    propose que des questions répondables : les triplets
    (société, indicateur, année) présents dans financial_metrics
    (confiance >= 0,40) et (société, état, année) dont l'état
    structuré a au moins 3 lignes remplies. Cache de 2 minutes.
    Base éteinte -> (None, None) : aucun filtre, comme avant."""
    now = time.time()
    if _suggest_avail["metrics"] is not None and now - _suggest_avail["at"] < 120:
        return _suggest_avail["metrics"], _suggest_avail["statements"]
    try:
        from api.statement_tables import _STATEMENTS as _SPECS
        from db.models import Company, FinancialMetric, Report
        from db.session import SessionLocal

        db = SessionLocal()
        try:
            names = {c.id: c.normalized_name for c in db.query(Company).all()}
            metrics = {
                (names.get(cid), metric, str(year))
                for cid, metric, year in db.query(
                    FinancialMetric.company_id,
                    FinancialMetric.normalized_metric_name,
                    FinancialMetric.year,
                )
                .filter(
                    FinancialMetric.value.isnot(None),
                    FinancialMetric.confidence >= 0.4,
                )
                .distinct()
                .all()
                if names.get(cid)
            }
            statements: set[tuple[str, str, str]] = set()
            reports = db.query(Report).all()
            for report in reports:
                norm = names.get(report.company_id)
                if not norm:
                    continue
                for spec in _SPECS:
                    statement = getattr(report, spec["relation"])
                    if statement is None:
                        continue
                    filled = sum(
                        1
                        for attr, _label in spec["fields"]
                        if getattr(statement, attr) is not None
                    )
                    if filled >= 3:
                        statements.add((norm, spec["kind"], str(report.year)))
        finally:
            db.close()
    except Exception:
        return None, None
    _suggest_avail.update(at=now, metrics=metrics, statements=statements)
    return metrics, statements


@app.get("/api/suggest")
def suggest(q: str = "", company: str = "", year: str = ""):
    """Suggestions de questions pendant la frappe : questions
    complètes construites avec les sociétés et années réelles
    (voir api/suggest.py — aucun modèle de langage). Si une
    société est sélectionnée dans la barre latérale, elle est
    transmise ici et les suggestions ne parlent que d'elle.
    Seules les questions répondables sont proposées (la base
    décide : voir _suggest_availability)."""
    metrics, statements = _suggest_availability()
    return {
        "suggestions": suggest_questions(
            q,
            companies(),
            focus_company=company or None,
            focus_year=year or None,
            available_metrics=metrics,
            available_statements=statements,
        )
    }


def _log_question(
    request: "ChatRequest",
    http_request: Request,
    started: float,
    sources: list | None,
    answer_text: str = "",
    error: str = "",
) -> None:
    """Record one question in the analytics log.

    Done server-side on purpose: the client already reports demo messages for
    its own counter, but this also captures admin traffic, questions sent
    straight to the API, and answers that never made it back to the browser.
    """
    meta = {
        "question": request.message,
        "company": request.company or "",
        "year": request.year or "",
        "sector": request.sector or "",
        "scope": request.rapport or "all",
        "latency_ms": int((time.time() - started) * 1000),
        "sources": len(sources) if sources is not None else 0,
        "chars": len(answer_text),
    }
    if error:
        meta["error"] = error
    try:
        append_event(
            "chat_message",
            ua=http_request.headers.get("user-agent", ""),
            ip=_client_ip(http_request),
            role=request.role,
            meta=meta,
        )
    except Exception:
        pass


@app.post("/api/chat")
def chat(request: ChatRequest, http_request: Request):
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message vide.")
    started = time.time()

    db, user = (None, None)
    if request.token:
        # Étape 60 : un message répondu localement (salutation,
        # aide…) ne consomme pas le quota quotidien.
        db, user = _user_context(
            request.token, consume=not is_local_only(request.message, request.history)
        )
        try:
            reply, sources = answer(
                request.message,
                request.history,
                rapport=request.rapport,
                company=request.company,
                year=request.year,
                sector=request.sector,
            )
        except Exception as exc:
            db.commit()
            db.close()
            _log_question(request, http_request, started, None, error=f"{type(exc).__name__}: {exc}")
            raise
        auth.add_history(db, user, request.message, reply, _company_for_history(request, sources), request.year, sources,
                         conversation_id=request.conversation_id,
                         thread=_thread_for_storage(request, reply))
        db.commit()
        db.close()
    else:
        try:
            reply, sources = answer(
                request.message,
                request.history,
                rapport=request.rapport,
                company=request.company,
                year=request.year,
                sector=request.sector,
            )
        except Exception as exc:
            _log_question(request, http_request, started, None, error=f"{type(exc).__name__}: {exc}")
            raise
    _log_question(request, http_request, started, sources, reply)
    # Étape 69 : le contexte effectif part dans la réponse — le
    # client affiche le vrai couple et range l'échange sous lui.
    ctx = resolve_context(
        request.message, request.company, request.year, request.history
    )
    return {
        "role": "assistant", "content": reply, "sources": sources,
        "context": ctx, "asked_question": ctx["asked_question"],
    }


@app.post("/api/chat/stream")
def chat_stream(request: ChatRequest, http_request: Request):
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message vide.")
    started = time.time()

    db, user = (None, None)
    if request.token:
        # Étape 60 : même règle qu'en non-flux — le local est gratuit.
        db, user = _user_context(
            request.token, consume=not is_local_only(request.message, request.history)
        )

    def generate():
        # Accumulated here so the log records the answer that was actually
        # streamed, not just the sources.
        parts: list[str] = []
        sources: list | None = None
        error = ""
        # Étape 69 : le contexte effectif, calculé avant le flux
        # (mêmes fonctions pures que celles du flux : même résultat),
        # part avec l'événement final.
        ctx = resolve_context(
            request.message, request.company, request.year, request.history
        )
        try:
            for token, srcs in answer_stream_tokens(
                request.message,
                request.history,
                rapport=request.rapport,
                company=request.company,
                year=request.year,
                sector=request.sector,
            ):
                if token:
                    parts.append(token)
                    yield f"data: {json.dumps({'token': token})}\n\n"
                if srcs is not None:
                    sources = srcs
                    yield f"data: {json.dumps({'done': True, 'sources': sources, 'context': ctx, 'asked_question': ctx['asked_question']})}\n\n"
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            # A client that disconnects mid-stream still gets logged, which is
            # exactly the case worth knowing about.
            _log_question(request, http_request, started, sources, "".join(parts), error)
            if db is not None:
                try:
                    if not error:
                        auth.add_history(db, user, request.message, "".join(parts),
                                         _company_for_history(request, sources), request.year, sources,
                                         conversation_id=request.conversation_id,
                                         thread=_thread_for_storage(request, "".join(parts)))
                    db.commit()
                finally:
                    db.close()

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/db/status")
def db_status():
    """Check PostgreSQL availability."""
    try:
        from db.session import check_connection
        ok = check_connection()
    except Exception as exc:
        return {"available": False, "error": str(exc)}
    return {"available": ok}


@app.get("/api/companies/db")
def companies_db(sector: Optional[str] = Query(None)):
    """List companies from PostgreSQL (requires DB)."""
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="PostgreSQL not available")
    result = _get_sql().list_companies(sector=sector)
    if result.error:
        raise HTTPException(status_code=500, detail=result.error)
    return result.rows


@app.get("/api/companies/{company_slug}/metrics")
def company_metrics(
    company_slug: str,
    year: Optional[int] = Query(None),
    metric: Optional[str] = Query(None),
):
    """Get financial metrics for a company from PostgreSQL."""
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="PostgreSQL not available")
    sql = _get_sql()
    if metric:
        result = sql.get_metric(company_slug, metric, year)
    else:
        result = sql.compare_metric_across_years(company_slug, metric or "net_income")
    if result.error:
        raise HTTPException(status_code=500, detail=result.error)
    return {"company": company_slug, "rows": result.rows, "count": result.row_count}


@app.get("/api/companies/{company_slug}/financials")
def company_financials(company_slug: str, year: int = Query(...)):
    """Get all financial statements for a company/year from PostgreSQL."""
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="PostgreSQL not available")
    sql = _get_sql()
    income  = sql.get_income_statement(company_slug, year)
    balance = sql.get_balance_sheet(company_slug, year)
    cashflow = sql.get_cash_flow(company_slug, year)
    ratios  = sql.get_financial_ratios(company_slug, year)
    return {
        "company": company_slug,
        "year":    year,
        "income_statement": income.rows[0] if income.rows else None,
        "balance_sheet":    balance.rows[0] if balance.rows else None,
        "cash_flow":        cashflow.rows[0] if cashflow.rows else None,
        "ratios":           ratios.rows,
    }


@app.get("/api/companies/{company_slug}/shareholders")
def company_shareholders(
    company_slug: str,
    year: Optional[int] = Query(None),
):
    """Get shareholder structure for a company."""
    if not _DB_AVAILABLE:
        raise HTTPException(status_code=503, detail="PostgreSQL not available")
    result = _get_sql().get_shareholders(company_slug, year=year)
    if result.error:
        raise HTTPException(status_code=500, detail=result.error)
    return result.rows


@app.post("/api/search")
def hybrid_search(request: "ChatRequest"):
    """
    Hybrid search: route to SQL and/or vector based on question type.
    Returns raw retrieval results (not LLM-generated).
    """
    if not request.message.strip():
        raise HTTPException(status_code=400, detail="Message vide.")

    year_int = None
    try:
        year_int = int(request.year) if request.year else None
    except ValueError:
        pass

    if _DB_AVAILABLE:
        result = _get_hybrid().retrieve(
            request.message,
            company=request.company,
            year=year_int,
            sector=request.sector,
        )
        return {
            "query_type": result.query_type,
            "confidence": result.router_result.confidence,
            "reasoning":  result.router_result.reasoning,
            "sql_rows":   result.sql_result.rows if result.sql_result else [],
            "chunks":     result.vector_result.chunks[:5] if result.vector_result else [],
        }
    else:
        # Fallback: vector only
        # Correction V2 : retrieve() exige la collection (voir api/chat.py).
        from api.chat import load_store, retrieve as _retrieve
        _collection = load_store()
        chunks = _retrieve(
            _collection,
            request.message,
            company=request.company,
            year=request.year,
            sector=request.sector,
        ) if _collection is not None else []
        return {
            "query_type": "vector",
            "confidence": 0.5,
            "reasoning":  "PostgreSQL not available — vector only",
            "sql_rows":   [],
            "chunks":     chunks[:5] if chunks else [],
        }


if DIST.exists():
    app.mount("/", StaticFiles(directory=str(DIST), html=True), name="frontend")


# Serve index.html without caching so an admin clicking refresh always picks up
# the latest deployment (the JS/CSS bundles keep their hashed filenames, so a
# hard Ctrl+F5 is never required to see the newest dashboard).
@app.middleware("http")
async def _no_cache_html(request, call_next):
    response = await call_next(request)
    if "text/html" in response.headers.get("content-type", ""):
        response.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return response