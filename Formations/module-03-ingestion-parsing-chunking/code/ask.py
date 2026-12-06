"""Phase de REQUÊTE (en ligne) : question -> recherche dans Qdrant -> prompt -> Claude.

    uv run python code/ask.py --passages "Combien de clés faut-il pour desceller Vault ?"
"""

import argparse
import os

import anthropic
from qdrant_client import models

from commun import ALIAS, embed_query, qdrant

MODEL = os.getenv("LLM_MODEL", "claude-opus-5-5")
# Le seuil dépend du modèle d'embedding (chaque modèle a sa propre échelle de scores) :
# 0.82 pour multilingual-e5-large, 0.35 pour MiniLM. À recalibrer si le modèle change.
MIN_SCORE = float(os.getenv("MIN_SCORE", "0.82"))
SYSTEM = (
    "Tu es l'assistant d'astreinte de la Banque Horizon. "
    "Réponds uniquement à partir du contexte. Si l'information est absente, dis-le. "
    "Cite les sources [n] après chaque affirmation. Reprends les commandes et seuils "
    "exactement comme dans le contexte."
)


def search(question: str, k: int, service: str | None = None) -> list:
    """Vectorise la question avec le MÊME modèle que l'ingestion, puis interroge l'alias.
    Avec service, seuls les passages de ce service sont candidats (filtre appliqué
    PENDANT la recherche : on obtient bien k passages du service)."""
    vector = embed_query(question)
    query_filter = None
    if service:
        query_filter = models.Filter(must=[
            models.FieldCondition(key="service", match=models.MatchValue(value=service))
        ])
    return qdrant().query_points(ALIAS, query=vector, limit=k, with_payload=True,
                                 query_filter=query_filter).points


def expand_to_parents(hits: list, max_docs: int = 2) -> list:
    """Parent-document : remplace les passages trouvés par TOUTES les sections de leurs
    runbooks (au plus max_docs, par ordre de meilleur score), dans l'ordre du document.
    La recherche reste précise, le contexte devient complet."""
    doc_ids = list(dict.fromkeys(h.payload["doc_id"] for h in hits))[:max_docs]
    parents = []
    for doc_id in doc_ids:
        records, _ = qdrant().scroll(
            ALIAS, limit=100, with_payload=True, with_vectors=False,
            scroll_filter=models.Filter(must=[models.FieldCondition(
                key="doc_id", match=models.MatchValue(value=doc_id))]))
        parents += sorted(records, key=lambda r: r.payload.get("position", 0))
    return parents


def build_prompt(question: str, hits: list) -> str:
    context = "\n\n".join(
        f"[{i}] (source : {h.payload['source']})\n{h.payload['text']}"
        for i, h in enumerate(hits, 1)
    )
    return f"Contexte :\n{context}\n\nQuestion : {question}"


def generate(system: str, prompt: str) -> str:
    if not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY absente : la renseigner dans IA_projects/.env "
                         "(ou utiliser --recherche-seule)")
    response = anthropic.Anthropic().beta.messages.create(
        model=MODEL,
        max_tokens=4000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",                  # repli serveur si le filtre de sécurité refuse
        output_config={"effort": "low"},      # question factuelle : peu de réflexion suffit
        system=system,
        messages=[{"role": "user", "content": prompt}],
    )
    if response.stop_reason == "refusal":
        return "(requête déclinée par le modèle)"
    return "".join(b.text for b in response.content if b.type == "text").strip()


def main() -> None:
    parser = argparse.ArgumentParser(description="RAG d'astreinte, index Qdrant (module 2)")
    parser.add_argument("question")
    parser.add_argument("-k", type=int, default=3, help="nombre de passages (défaut : 3)")
    parser.add_argument("--passages", action="store_true", help="afficher les passages retrouvés")
    parser.add_argument("--prompt", action="store_true", help="afficher le prompt sans appeler Claude")
    parser.add_argument("--sans-rag", action="store_true", help="interroger le modèle seul")
    parser.add_argument("--recherche-seule", action="store_true", help="ne pas appeler Claude")
    parser.add_argument("--service", help="limiter la recherche à un service (ex. svc-sepa)")
    parser.add_argument("--parent", action="store_true",
                        help="donner au modèle les runbooks entiers des passages trouvés")
    args = parser.parse_args()

    if args.sans_rag:
        print(generate("Tu es l'assistant d'astreinte de la Banque Horizon.", args.question))
        return

    hits = search(args.question, args.k, args.service)

    if args.prompt:
        print(SYSTEM, "\n\n", build_prompt(args.question, hits))
        return

    if args.passages or args.recherche_seule:
        print("Passages retrouvés :")
        for i, h in enumerate(hits, 1):
            print(f"  [{i}] {h.score:.2f}  {h.payload['source']} — {h.payload['section']}")
        print()

    if not hits or hits[0].score < MIN_SCORE:
        print("Je n'ai pas cette information dans les runbooks.")
        return

    if args.parent:
        hits = expand_to_parents(hits)
        print(f"Contexte élargi : {len(hits)} sections de "
              f"{len({h.payload['doc_id'] for h in hits})} runbook(s)\n")

    if not args.recherche_seule:
        print(generate(SYSTEM, build_prompt(args.question, hits)))


if __name__ == "__main__":
    main()