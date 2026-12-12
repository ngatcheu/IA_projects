"""Module 9 : le RAG d'astreinte derrière une API HTTP, prête pour Kubernetes.

    POST /recherche   passages autorisés pour la question (gratuit : pas d'appel au modèle)
    POST /question    réponse ancrée, citations vérifiées, contrôle de sortie (payant)
    GET  /sante       sonde de vie (liveness) : le processus répond
    GET  /pret        sonde de disponibilité (readiness) : modèles chargés, index servi
    GET  /metrics     métriques Prometheus

Identité : en-tête « Authorization: Bearer <jeton> » (jeton signé, module 8). Sans jeton
valide : 401. Sans groupe : 403. L'identité vient du JETON, jamais du corps de la requête.

    python code/api.py                       # écoute sur 0.0.0.0:8000
    curl -s localhost:8000/recherche -H "Authorization: Bearer $(python code/jeton.py alice)" \
         -H 'Content-Type: application/json' -d '{"question": "Vault est scellé"}'
"""

import json
import logging
import os
import re
import time
import uuid
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from opentelemetry import trace
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

from acces import AccesRefuse, Utilisateur, verifier_jeton
from commun import ALIAS, INDEX, alias_actuel, embed_query, qdrant, sparse_query
from injection import controle_sortie
from retrieval import SEARCH_MODE, search
from variantes import STRATEGIES, construire_contexte

MIN_SCORE = float(os.getenv("MIN_SCORE", "0.78"))   # même filtre grossier qu'ask.py
K_MAX = 10                                            # contexte borné : coût et latence

log = logging.getLogger("rag")
logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)   # une ligne par appel à Qdrant : trop


# --- Traces : un span par étape, exportées en OTLP HTTP si un collecteur est configuré ---

def _traces() -> None:
    """OTEL_EXPORTER_OTLP_ENDPOINT (ex. http://otel-collector:4318) active l'export.
    Sans lui, les spans sont créés mais jetés : le code est le même partout."""
    if not os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor
    provider = TracerProvider(resource=Resource.create(
        {"service.name": os.getenv("OTEL_SERVICE_NAME", "rag-api")}))
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    trace.set_tracer_provider(provider)


_traces()
tracer = trace.get_tracer("rag")


# --- Métriques : ce que l'exploitation surveille (latence, refus, accès refusés) ---------

REQUETES = Counter("rag_requetes_total", "Requêtes par route et statut HTTP", ["route", "statut"])
LATENCE = Histogram("rag_latence_secondes", "Latence par route et par étape", ["route", "etape"],
                    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60))
REFUS = Counter("rag_refus_total", "Réponses « je n'ai pas l'information »", ["cause"])
CONFIANCE = Histogram("rag_confiance_recherche", "Meilleur cosinus dense (dérive du retrieval)",
                      buckets=(0.7, 0.75, 0.78, 0.8, 0.82, 0.84, 0.86, 0.88, 0.9, 0.95))
TOKENS = Counter("rag_tokens_total", "Tokens consommés par la génération", ["sens"])
ALERTES = Counter("rag_alertes_sortie_total", "Réponses signalées par le contrôle de sortie")


# --- Application -----------------------------------------------------------------------

@asynccontextmanager
async def demarrage(app: FastAPI):
    # Fail closed : sans secret explicite, le secret de lab rendrait les jetons forgeables.
    if not os.getenv("JETON_SECRET"):
        raise RuntimeError("JETON_SECRET absent : refus de démarrer (secret Kubernetes requis)")
    # Charger les modèles ET faire une inférence AVANT d'être déclaré prêt. Charger seul ne
    # suffit pas : mesuré, la 1re recherche prenait encore 13,6 s (contre 0,9 s ensuite),
    # le temps qu'ONNX Runtime prépare ses calculs. Un pod prêt doit répondre vite.
    t0 = time.perf_counter()
    embed_query("échauffement"), sparse_query("échauffement")
    log.info(f"modèles chargés et échauffés en {time.perf_counter() - t0:.1f} s ; index interrogé : {INDEX}")
    app.state.pret = True
    yield


app = FastAPI(title="RAG d'astreinte", version=os.getenv("VERSION", "1.0.0"), lifespan=demarrage)
app.state.pret = False


SONDES = ("/sante", "/pret", "/metrics")   # ni tracées, ni comptées, ni journalisées : du bruit
RID_VALIDE = re.compile(r"[A-Za-z0-9._-]{1,64}")


@app.middleware("http")
async def correlation(request: Request, call_next):
    """Identifiant de corrélation : repris de X-Request-ID s'il est sain, sinon créé ; renvoyé
    dans la réponse, posé sur le span et dans le journal. C'est lui qu'on cherche dans les
    traces quand un utilisateur signale une mauvaise réponse. Un en-tête arbitraire n'est
    pas recopié tel quel : il pourrait injecter de fausses lignes dans le journal."""
    route = request.url.path
    if route in SONDES:
        return await call_next(request)
    rid = request.headers.get("x-request-id", "")
    rid = rid if RID_VALIDE.fullmatch(rid) else uuid.uuid4().hex
    request.state.rid = rid
    t0 = time.perf_counter()
    with tracer.start_as_current_span(f"{request.method} {route}") as span:
        span.set_attribute("request.id", rid)
        response = await call_next(request)
        span.set_attribute("http.status_code", response.status_code)
    duree = time.perf_counter() - t0
    REQUETES.labels(route, response.status_code).inc()
    LATENCE.labels(route, "total").observe(duree)
    # Journal JSON : qui, quoi, combien de temps. Jamais le texte de la question (données).
    log.info(json.dumps({"rid": rid, "route": route, "statut": response.status_code,
                         "duree_ms": round(duree * 1000),
                         "utilisateur": getattr(request.state, "uid", "-")}))
    response.headers["X-Request-ID"] = rid
    return response


def identite(request: Request, authorization: str | None = Header(None)) -> Utilisateur:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "jeton absent (Authorization: Bearer <jeton>)",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        moi = verifier_jeton(authorization.removeprefix("Bearer ").strip())
    except AccesRefuse as e:
        raise HTTPException(401, str(e), headers={"WWW-Authenticate": "Bearer"}) from None
    request.state.uid = moi.id
    if not moi.groupes:
        raise HTTPException(403, f"{moi.id} n'appartient à aucun groupe")
    return moi


class Demande(BaseModel):
    question: str = Field(min_length=3, max_length=2000)
    k: int = Field(5, ge=1, le=K_MAX)
    contexte: Literal[tuple(STRATEGIES)] = "voisins"   # ADR 0002
    service: str | None = None


def _passages(hits: list) -> list[dict]:
    return [{"n": i, "source": h.payload["source"], "section": h.payload["section"],
             "doc_id": h.payload.get("doc_id")} for i, h in enumerate(hits, 1)]


def _rechercher(d: Demande, moi: Utilisateur, route: str) -> tuple[list, float]:
    with tracer.start_as_current_span("recherche") as span, \
            LATENCE.labels(route, "recherche").time():
        try:
            hits, confiance = search(d.question, 2 * d.k, SEARCH_MODE, d.service, utilisateur=moi)
        except AccesRefuse as e:
            raise HTTPException(403, str(e)) from None
        span.set_attribute("rag.mode", SEARCH_MODE)
        span.set_attribute("rag.confiance", confiance)
        CONFIANCE.observe(confiance)
    with tracer.start_as_current_span("contexte") as span, \
            LATENCE.labels(route, "contexte").time():
        hits = construire_contexte(d.contexte, hits, moi)
        span.set_attribute("rag.strategie", d.contexte)
        span.set_attribute("rag.passages", [str(h.id) for h in hits])   # ce qui a été servi
    return hits, confiance


@app.post("/recherche")
def recherche(d: Demande, request: Request, moi: Utilisateur = Depends(identite)):
    hits, confiance = _rechercher(d, moi, "/recherche")
    return {"request_id": request.state.rid, "confiance": round(confiance, 4),
            "hors_sujet": confiance < MIN_SCORE, "passages": _passages(hits)}


@app.post("/question")
def question(d: Demande, request: Request, moi: Utilisateur = Depends(identite)):
    from generation import REFUS, Usage, generate, verify
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise HTTPException(503, "génération non configurée (secret ANTHROPIC_API_KEY absent)")
    hits, confiance = _rechercher(d, moi, "/question")
    base = {"request_id": request.state.rid, "confiance_recherche": round(confiance, 4),
            "sources": _passages(hits)}
    if not hits or confiance < MIN_SCORE:
        REFUS.labels("hors_sujet").inc()
        return {**base, "refus": True, "reponse": REFUS, "citations_verifiees": True,
                "problemes": [], "alertes": []}
    usage = Usage()
    with tracer.start_as_current_span("generation") as span, \
            LATENCE.labels("/question", "generation").time():
        rep = generate(d.question, hits, usage)
        span.set_attribute("llm.tokens_entree", usage.entree)
        span.set_attribute("llm.tokens_sortie", usage.sortie)
    TOKENS.labels("entree").inc(usage.entree)
    TOKENS.labels("sortie").inc(usage.sortie)
    if rep.refus:
        REFUS.labels("modele").inc()
    controle = verify(rep, hits)
    alertes = controle_sortie(rep.reponse, hits)   # module 8 : la sortie n'est pas fiable
    if alertes:
        ALERTES.inc()
    return {**base, **rep.model_dump(), "citations_verifiees": controle.ok,
            "problemes": controle.problemes, "alertes": alertes}


@app.get("/sante")
def sante():
    return {"statut": "ok"}


@app.get("/pret")
def pret(response: Response):
    """Prêt = modèles chargés ET index servi non vide. Pas prêt : Kubernetes retire le pod
    du Service sans le redémarrer (Qdrant indisponible n'est pas réparé par un redémarrage)."""
    if not app.state.pret:
        response.status_code = 503
        return {"statut": "modèles en chargement"}
    try:
        client = qdrant()
        cible = alias_actuel(client) if INDEX == ALIAS else INDEX
        points = client.count(INDEX).count
    except Exception as e:   # Qdrant injoignable, alias absent
        response.status_code = 503
        return {"statut": f"index indisponible : {type(e).__name__}"}
    if not points:
        response.status_code = 503
        return {"statut": f"index vide : {cible}"}
    return {"statut": "prêt", "index": cible, "points": points}


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=int(os.getenv("PORT", "8000")),
                log_level=os.getenv("LOG_LEVEL", "info"), access_log=False)
