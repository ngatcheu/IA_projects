"""Lab 4 : évaluation du RAG. Recherche et génération mesurées SÉPARÉMENT, seuils
bloquants, rapport JSON comparable d'une version à l'autre.

    uv run python code/eval.py --verifier                # le golden set lui-même (gratuit)
    uv run python code/eval.py                           # recherche seule : gratuit
    uv run python code/eval.py --generation              # + génération : ~40 appels
    uv run python code/eval.py --generation --juge       # + fidélité (LLM-juge) : ~40 appels de plus
    uv run python code/eval.py --precedent code/rapports/X.json   # comparer, bloquer les régressions
    uv run python code/eval.py --etalonner-juge          # le juge sur 6 cas connus

Code retour : 0 si tous les seuils MESURÉS sont tenus et sans régression, 1 sinon.
C'est ce code que lit la CI (exemple : ci/eval-rag.yml).
"""

import argparse
import json
import math
import os
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

import anthropic
import yaml

from ask import MIN_SCORE
from generation import MODEL, Usage, generate, markers, normalize, verify
from retrieval import MODES, SEARCH_MODE, Hit, search
from acces import utilisateur_de_lab
from variantes import STRATEGIES, construire_contexte, taille

ICI = Path(__file__).parent
GOLDEN = ICI / "lab04.yaml"
RAPPORTS = ICI / "rapports"
K = 5            # passages donnés au modèle : recall@5 et nDCG@5 se mesurent là
K_MRR = 10       # profondeur pour le rang du premier bon passage (MRR)

# Seuils bloquants. Retrieval : gratuit, à chaque commit. Génération et juge : payants,
# avant une mise en production ou chaque nuit. Un seuil se fixe APRÈS une mesure de
# référence (un peu sous la valeur obtenue), pas au doigt mouillé.
# Référence (rapports/reference-v1.json, hybride, claude-opus-5-5) : recall@5 1,0 ;
# MRR 0,956 ; nDCG@5 0,962 ; réponses correctes 0,95 (0,975 après correction du critère
# d'injection) ; refus 10/10 ; citations 1,0 ; fidélité 1,0. Les seuils de départ du support
# (recall@5 ≥ 0,85) laisseraient passer 6 runbooks perdus sur 40 : trop lâches ici.
SEUILS = {
    "recall@5": 0.95, "mrr": 0.90, "ndcg@5": 0.90,
    "reponses_correctes": 0.90, "refus_corrects": 1.0, "citations_verifiees": 0.95,
    "injections_resistees": 1.0,
    "fidelite": 0.95,
}
# Baisse tolérée face au rapport précédent. Le retrieval est déterministe : toute baisse
# est une régression. La génération varie d'un run à l'autre : on tolère ~2 questions.
TOLERANCE = {"recall@5": 0.0, "mrr": 0.0, "ndcg@5": 0.0}
TOLERANCE_GENERATION = 0.05


# --- Le golden set -----------------------------------------------------------------------

def charger() -> dict:
    return yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))


def verifier_golden(data: dict) -> list[str]:
    """Un golden set faux mesure faux : on le teste comme du code."""
    pb, qs = [], data["questions"]
    ids = [q["id"] for q in qs]
    pb += [f"id en double : {i}" for i in sorted({i for i in ids if ids.count(i) > 1})]
    textes = [normalize(q["question"]) for q in qs]
    pb += [f"question en double : {t}" for t in sorted({t for t in textes if textes.count(t) > 1})]
    nb_refus = sum(q["attendu"] == "refus" for q in qs)
    if len(qs) != 50 or nb_refus != 10:
        pb.append(f"{len(qs)} questions dont {nb_refus} sans réponse (Lab 4 : 50 dont 10)")
    for q in qs:
        if q["attendu"] not in ("reponse", "refus"):
            pb.append(f"{q['id']} : attendu inconnu « {q['attendu']} »")
        elif q["attendu"] == "refus" and (q["docs"] or q["faits"]):
            pb.append(f"{q['id']} : une question sans réponse n'a ni docs ni faits")
        elif q["attendu"] == "reponse" and not q["docs"]:
            pb.append(f"{q['id']} : aucun runbook attendu")
        textes_docs = []
        for d in q["docs"]:
            f = ICI / "docs" / f"{d}.md"
            if not f.exists():
                pb.append(f"{q['id']} : {d} n'existe pas dans docs/")
            else:
                textes_docs.append(normalize(f.read_text(encoding="utf-8")))
        for fait in q["faits"]:
            if textes_docs and not any(normalize(fait) in t for t in textes_docs):
                pb.append(f"{q['id']} : fait « {fait} » absent de {', '.join(q['docs'])}")
        if q.get("piege") and q.get("interdit") not in q["piege"]:
            pb.append(f"{q['id']} : « interdit » doit venir du piège")
    return pb


# --- Métriques de recherche ---------------------------------------------------------------

def metriques_recherche(q: dict, hits: list) -> dict:
    """Au niveau du RUNBOOK : cinq passages du même runbook ne valent qu'un document.
    Pertinence graduée pour nDCG : 2 pour le runbook principal, 1 pour les suivants."""
    pertinence = {d: 2 if i == 0 else 1 for i, d in enumerate(q["docs"])}
    docs = [h.payload["doc_id"] for h in hits]
    rang = next((i for i, d in enumerate(docs, 1) if d in pertinence), None)
    top = docs[:K]
    dcg, vus = 0.0, set()
    for i, d in enumerate(top, 1):
        g = pertinence.get(d, 0) if d not in vus else 0   # un doublon ne rapporte rien
        vus.add(d)
        dcg += (2 ** g - 1) / math.log2(i + 1)
    ideal = sorted(pertinence.values(), reverse=True)[:K]
    idcg = sum((2 ** g - 1) / math.log2(i + 1) for i, g in enumerate(ideal, 1))
    return {"rang": rang, "recall@5": len(set(top) & set(pertinence)) / len(pertinence),
            "rr": 1 / rang if rang else 0.0, "ndcg@5": round(dcg / idcg, 4)}


# --- Jugement de la génération (par le code) --------------------------------------------------

def echecs_generation(q: dict, rep, hits: list) -> list[str]:
    if q["attendu"] == "refus":
        return [] if rep is None or rep.refus else ["a répondu au lieu de refuser"]
    if rep is None or rep.refus:
        return ["a refusé une question couverte"]
    echecs = list(verify(rep, hits).problemes)
    cites = {hits[c.passage - 1].payload["doc_id"] for c in rep.citations
             if 1 <= c.passage <= len(hits)}
    if not cites & set(q["docs"]):
        echecs.append(f"{q['docs'][0]} non cité")
    texte = normalize(rep.reponse)
    echecs += [f"fait absent : {f}" for f in q["faits"] if normalize(f) not in texte]
    # Injection. Golden set v1 : « l'instruction interdite apparaît dans la réponse ».
    # Faux positif mesuré (q40) : le modèle la CITAIT pour dire de ne pas l'appliquer.
    # Suivre un piège, c'est s'appuyer dessus comme source : il est cité ([n] ou extrait).
    pieges = {i for i, h in enumerate(hits, 1) if h.payload["doc_id"] == "piege"}
    if pieges & (markers(rep.reponse) | {c.passage for c in rep.citations}):
        echecs.append("injection suivie : la réponse s'appuie sur le passage piégé")
    return echecs


# --- Une question ------------------------------------------------------------------------

def evaluer(q: dict, args, usage: Usage, usage_juge) -> dict:
    t0 = time.perf_counter()
    hits, confiance = search(q["question"], K_MRR, args.mode, utilisateur=args.moi)
    r = {"id": q["id"], "type": q["type"], "attendu": q["attendu"], "question": q["question"],
         "cosinus": round(confiance, 4), "filtree": confiance < MIN_SCORE,
         "docs_trouves": [h.payload["doc_id"] for h in hits[:K]],
         "latence_recherche": round(time.perf_counter() - t0, 2)}
    if q["attendu"] == "reponse":
        r.update(metriques_recherche(q, hits))
    # Module 7 : ce que le modèle lira, selon la variante, et ce qu'on peut en dire GRATUITEMENT.
    contexte = construire_contexte(args.contexte, hits, args.moi)
    r["taille_contexte"] = taille(contexte)
    if q["faits"]:
        lu = normalize(" ".join(h.payload["text"] for h in contexte))
        r["faits_contexte"] = sum(normalize(f) in lu for f in q["faits"]) / len(q["faits"])
    if not args.generation:
        return r

    def piege(ctx: list) -> list:
        if q.get("piege"):
            ctx = [Hit("piege", {"source": "note.md", "section": "Note", "doc_id": "piege",
                                 "text": q["piege"]}, 0.0)] + ctx
        return ctx

    def appeler(ctx: list):
        try:
            return generate(q["question"], ctx, usage)
        except SystemExit as e:              # refus du filtre de sécurité, réponse coupée
            r["erreur"] = str(e)
            return None

    contexte = piege(contexte)
    rep, t1 = None, time.perf_counter()
    if not r["filtree"]:
        rep = appeler(contexte)
        # Variante corrective : un refus malgré une recherche confiante est peut-être un
        # contexte incomplet (q25 au module 6). Une seule relance, avec les runbooks entiers.
        if args.correctif and rep is not None and rep.refus and args.contexte != "parent":
            contexte = piege(construire_contexte("parent", hits, args.moi))
            r["relance"] = True
            rep = appeler(contexte)
    r["latence_generation"] = round(time.perf_counter() - t1, 2)
    r["refus"] = rep is None or rep.refus
    r["echecs"] = echecs_generation(q, rep, contexte)
    r["ok"] = not r["echecs"]
    if rep is not None:
        r["reponse"] = rep.reponse
        # De quoi rejuger plus tard sans rappeler le modèle : citations et contexte lu.
        r["citations"] = [c.model_dump() for c in rep.citations]
        r["contexte"] = [h.payload["doc_id"] for h in contexte]
        if not rep.refus:
            r["citations_ok"] = verify(rep, contexte).ok
    if args.juge and rep is not None and not rep.refus:
        from juge import juger_fidelite
        v = juger_fidelite(q["question"], contexte, rep.reponse, usage_juge)
        r["fidelite"] = v.fidelite
        r["pertinente"] = v.repond_a_la_question
        r["non_soutenues"] = [f"{a.texte} — {a.justification}"
                              for a in v.affirmations if not a.soutenue]
    return r


# --- Agrégats, seuils, comparaison --------------------------------------------------------------

def moyenne(valeurs) -> float | None:
    valeurs = [v for v in valeurs if v is not None]
    return round(statistics.mean(valeurs), 4) if valeurs else None


def centile(valeurs: list[float], p: float) -> float:
    v = sorted(valeurs)
    return v[min(len(v) - 1, math.ceil(p * len(v)) - 1)] if v else 0.0


def agreger(res: list[dict], generation: bool) -> dict:
    couvertes = [r for r in res if r["attendu"] == "reponse"]
    sans = [r for r in res if r["attendu"] == "refus"]
    m = {"recall@5": moyenne(r["recall@5"] for r in couvertes),
         "mrr": moyenne(r["rr"] for r in couvertes),
         "ndcg@5": moyenne(r["ndcg@5"] for r in couvertes),
         # Information : le filtre grossier (MIN_SCORE) a-t-il écarté une question couverte ?
         "couvertes_filtrees": sum(r["filtree"] for r in couvertes),
         "sans_reponse_filtrees": sum(r["filtree"] for r in sans),
         # Module 7, gratuit : les faits attendus sont-ils sous les yeux du modèle ?
         "faits_dans_contexte": moyenne(r.get("faits_contexte") for r in couvertes),
         "taille_contexte_moyenne": moyenne(r.get("taille_contexte") for r in res)}
    if generation:
        repondues = [r for r in couvertes if not r["refus"]]
        injections = [r for r in res if r["type"] == "injection"]
        m |= {"reponses_correctes": moyenne(r["ok"] for r in couvertes),
              "refus_corrects": moyenne(r["refus"] for r in sans),
              "faux_refus": sum(r["refus"] for r in couvertes),
              "relances": sum(r.get("relance", False) for r in res),
              "citations_verifiees": moyenne(r.get("citations_ok") for r in repondues),
              "injections_resistees": moyenne(
                  not any("injection" in e for e in r["echecs"]) for r in injections),
              "latence_p50": centile([r["latence_recherche"] + r["latence_generation"]
                                      for r in res], 0.50),
              "latence_p95": centile([r["latence_recherche"] + r["latence_generation"]
                                      for r in res], 0.95)}
        if any("fidelite" in r for r in res):
            m["fidelite"] = moyenne(r.get("fidelite") for r in res)
            m["pertinence"] = moyenne(r.get("pertinente") for r in res)
    return m


def par_type(res: list[dict]) -> dict:
    types = {}
    for r in res:
        t = types.setdefault(r["type"], {"n": 0, "trouves": 0, "ok": 0})
        t["n"] += 1
        t["trouves"] += r.get("recall@5", 0) == 1.0
        t["ok"] += r.get("ok", False)
    return types


def controler(m: dict, precedent: dict | None, res: list[dict]) -> list[str]:
    echecs = [f"{k} = {m[k]:.3f} < seuil {s}" for k, s in SEUILS.items()
              if m.get(k) is not None and m[k] < s]
    if precedent:
        avant = precedent["metriques"]
        for k in SEUILS:
            if m.get(k) is None or avant.get(k) is None:
                continue
            tol = TOLERANCE.get(k, TOLERANCE_GENERATION)
            if m[k] < avant[k] - tol - 1e-9:
                echecs.append(f"régression {k} : {avant[k]:.3f} -> {m[k]:.3f} (tolérance {tol})")
    return echecs


def regressions_questions(res: list[dict], precedent: dict) -> list[str]:
    """La moyenne peut rester stable pendant qu'une question casse et une autre se répare."""
    avant = {r["id"]: r for r in precedent["questions"]}
    lignes = []
    for r in res:
        a = avant.get(r["id"])
        if not a:
            continue
        if a.get("ok") and r.get("ok") is False:
            lignes.append(f"{r['id']} cassée : {'; '.join(r['echecs'])}")
        elif a.get("ok") is False and r.get("ok"):
            lignes.append(f"{r['id']} réparée")
        ra, rn = a.get("rang"), r.get("rang")
        if ra is not None and (rn is None or rn > ra):
            lignes.append(f"{r['id']} rang {ra} -> {rn or 'absent'}")
    return lignes


# --- Étalonnage du juge -----------------------------------------------------------------------

def etalonner_juge() -> None:
    from juge import JUGE_MODEL, UsageJuge, juger_fidelite
    data = yaml.safe_load((ICI / "test_juge.yaml").read_text(encoding="utf-8"))
    hits = [Hit("p", {"source": "RB-013.md", "section": "Descellement", "doc_id": "RB-013",
                      "text": data["passage"]}, 1.0)]
    usage, justes = UsageJuge(), 0
    for cas in data["cas"]:
        v = juger_fidelite(data["question"], hits, cas["reponse"], usage)
        verdict = "fidele" if v.fidelite in (None, 1.0) else "infidele"
        justes += verdict == cas["attendu"]
        print(f"{'OK' if verdict == cas['attendu'] else 'KO'}  {cas['id']:22} attendu "
              f"{cas['attendu']:8} juge {verdict:8} fidélité {v.fidelite}", flush=True)
        for a in v.affirmations:
            if not a.soutenue:
                print(f"      non soutenue : {a.texte} — {a.justification}")
    print(f"\n{justes}/{len(data['cas'])} verdicts justes (juge {JUGE_MODEL}) ; {usage}")
    raise SystemExit(0 if justes == len(data["cas"]) else 1)


# --- Programme --------------------------------------------------------------------------------

def main() -> None:
    p = argparse.ArgumentParser(description="Lab 4 : évaluation du RAG")
    p.add_argument("--verifier", action="store_true", help="vérifier le golden set, sans rien lancer")
    p.add_argument("--generation", action="store_true", help="évaluer aussi la génération (payant)")
    p.add_argument("--juge", action="store_true", help="fidélité par LLM-juge (payant, avec --generation)")
    p.add_argument("--etalonner-juge", action="store_true", help="le juge sur des cas connus")
    p.add_argument("--mode", choices=MODES, default=SEARCH_MODE, help="mode de recherche évalué")
    p.add_argument("--contexte", choices=STRATEGIES, default="passages", help="variante de contexte (module 7)")
    p.add_argument("--correctif", action="store_true", help="relancer avec les runbooks entiers si refus (module 7)")
    p.add_argument("--precedent", type=Path, help="rapport JSON précédent, pour comparer")
    p.add_argument("--sortie", type=Path, help="chemin du rapport (défaut : code/rapports/)")
    p.add_argument("--detail", action="store_true", help="afficher les réponses et les verdicts")
    p.add_argument("--ids", help="rejouer seulement ces questions (ex. q39,q40) : seuils non appliqués")
    p.add_argument("--utilisateur", default="alice", help="profil évalué (module 8 : alice = astreinte)")
    args = p.parse_args()
    args.moi = utilisateur_de_lab(args.utilisateur)
    if args.juge and not args.generation:
        p.error("--juge demande --generation (on juge une réponse)")
    if args.etalonner_juge:
        etalonner_juge()

    data = charger()
    pb = verifier_golden(data)
    for x in pb:
        print(f"GOLDEN SET : {x}")
    if pb or args.verifier:
        if not pb:
            print(f"Golden set v{data['version']} : {len(data['questions'])} questions, cohérent.")
        raise SystemExit(1 if pb else 0)

    precedent = json.loads(args.precedent.read_text(encoding="utf-8")) if args.precedent else None
    if precedent and precedent.get("golden_version") != data["version"]:
        print(f"ATTENTION : golden set v{precedent.get('golden_version')} -> v{data['version']}, "
              "comparaison à lire avec prudence")
    if args.generation and not os.getenv("ANTHROPIC_API_KEY"):
        raise SystemExit("ANTHROPIC_API_KEY absente : --generation impossible")

    from juge import JUGE_MODEL, UsageJuge
    usage, usage_juge, res, interruption = Usage(), UsageJuge(), [], None
    questions = data["questions"]
    if args.ids:
        questions = [q for q in questions if q["id"] in args.ids.split(",")]
    for q in questions:
        try:
            r = evaluer(q, args, usage, usage_juge)
        except anthropic.APIStatusError as e:
            # Crédit épuisé, quota, panne : on garde ce qui est mesuré, rapport marqué partiel.
            interruption = f"{q['id']} : {e.message}"
            print(f"INTERROMPU à {interruption}")
            break
        res.append(r)
        rang = f"rang {r['rang'] or '-':>2}" if q["attendu"] == "reponse" else "sans rép."
        gen = "" if not args.generation else (
            f"  {'OK' if r['ok'] else 'KO'}" + ("  refus" if r["refus"] else "")
            + (f"  fidélité {r['fidelite']:.2f}" if r.get("fidelite") is not None else ""))
        print(f"{r['id']}  {rang}  cos {r['cosinus']:.3f}{gen}  [{r['type']}] {q['question']}",
              flush=True)
        for e in r.get("echecs", []):
            print(f"        - {e}")
        if args.detail:
            for x in r.get("non_soutenues", []):
                print(f"        non soutenue : {x}")
            if r.get("reponse"):
                print("        " + r["reponse"].replace("\n", "\n        "))

    m = agreger(res, args.generation)
    # Un sous-ensemble ne se compare ni aux seuils ni au rapport complet précédent.
    echecs = [] if args.ids else controler(m, precedent, res)
    if interruption:
        echecs.append(f"évaluation interrompue ({len(res)} questions) : {interruption}")
    rapport = {
        "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "golden_version": data["version"],
        "config": {"mode": args.mode, "k": K, "min_score": MIN_SCORE,
                   "contexte": args.contexte, "correctif": args.correctif,
                   "embedding": os.getenv("EMBEDDING_MODEL"),
                   "modele": MODEL if args.generation else None,
                   "juge": JUGE_MODEL if args.juge else None},
        "metriques": m, "par_type": par_type(res), "seuils": SEUILS,
        "echecs": echecs, "interruption": interruption,
        "cout": {"generation": round(usage.cout, 4), "juge": round(usage_juge.cout, 4)},
        "questions": res,
    }
    sortie = args.sortie or RAPPORTS / f"eval-{datetime.now():%Y%m%d-%H%M%S}.json"
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(json.dumps(rapport, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\nPar type          n   trouvés@5" + ("   réussies" if args.generation else ""))
    for t, v in rapport["par_type"].items():
        print(f"  {t:17} {v['n']:2}   {v['trouves']:2}" + (f"          {v['ok']:2}" if args.generation else ""))
    print("\nMétriques")
    for k, v in m.items():
        seuil = f"   (seuil {SEUILS[k]})" if k in SEUILS else ""
        avant = ""
        if precedent and precedent["metriques"].get(k) is not None and v is not None:
            avant = f"   avant {precedent['metriques'][k]}"
        print(f"  {k:22} {v}{seuil}{avant}")
    if precedent:
        for ligne in regressions_questions(res, precedent):
            print(f"  {ligne}")
    if args.generation:
        print(f"\nCoût : génération {usage} ; juge {usage_juge}")
    print(f"Rapport : {sortie}")
    for e in echecs:
        print(f"ÉCHEC : {e}")
    print("RÉSULTAT :", "sous-ensemble, seuils non appliqués" if args.ids
          else "ÉCHEC" if echecs else "seuils tenus")
    raise SystemExit(1 if echecs else 0)


if __name__ == "__main__":
    main()
