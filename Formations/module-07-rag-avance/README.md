# Module 7 — RAG avancé

Partie A — RAG · jour 3 · 2 h · **statut : terminé**

Cours : [cours.md](cours.md) (et section « Module 7 » du [support de formation](../../fichier_formation.md)).

## Objectifs

- Contextual retrieval, GraphRAG, Agentic RAG, Self-RAG / CRAG, multimodal, MCP
- Décider sur mesure : corriger le moins cher d'abord

## Ce que le module ajoute au module 6

```text
code/
  variantes.py   quatre contextes (passages, k10, voisins, parent) sur les mêmes passages
  lab7.py        mesure gratuite : faits attendus présents dans chaque contexte, taille, coût
  eval.py        + --contexte (variante) et --correctif (relance « parent » si refus)
```

## Lancer le module

Ce module a son propre Qdrant sur le port 6333 : arrêter d'abord celui du module 6.

```bash
(cd Formations/module-06-evaluation-rag && docker compose down)
cd Formations/module-07-rag-avance
# Raccourcis : reprendre l'image (identique) et l'index du module 6, sans rien recalculer.
docker tag ia-projects/module-06:1.0.0 ia-projects/module-07:1.0.0
docker run --rm -v module-06-evaluation-rag_qdrant-data:/from:ro \
  -v module-07-rag-avance_qdrant-data:/to alpine cp -a /from/. /to/

docker compose up -d qdrant
docker compose run --rm --no-deps rag code/test_eval.py            # gratuit
docker compose run --rm rag code/lab7.py --detail                  # gratuit : les contextes
docker compose run --rm rag code/eval.py --contexte voisins        # gratuit : recherche + faits
docker compose run --rm rag code/eval.py --generation --contexte voisins \
  --precedent code/rapports/reference-v1.json                      # ~40 appels (crédit API)
```

## Livrable : choix argumenté d'une variante

- [x] Échec dominant identifié à partir du rapport du module 6 (contexte, pas recherche)
- [x] Variantes comparées gratuitement (faits présents, taille, coût)
- [x] Variante finaliste mesurée en génération : q25 corrigée, 8/8 refus conservés, q01 à q29 réussies
- [ ] q30 à q40 non rejouées avec voisins (crédit API épuisé) : risque accepté dans l'ADR
- [x] ADR : [adr/0002](../../adr/0002-contexte-elargi-rag.md)
- [x] Exercice du support (a), (b), (c) : corrigés dans le cours (2.1 à 2.3)

## Notes et décisions

- Mesure gratuite (`lab7.py`) : seul q25 manque un fait avec 5 passages ; voisins, parent
  et k10 le récupèrent, pour +37 %, +47 % et +103 % de contexte.
- Contextual retrieval estimé (~1,3 $ avec cache + réindexation), non lancé : il corrige
  la recherche, qui n'est pas en cause.
- Image et index repris du module 6 (`docker tag`, copie du volume).
- Mesure payante (0,22 $ par variante) sur les 9 questions refusées au module 6 : voisins
  et parent corrigent q25 et gardent 8/8 refus. Variante corrective écartée (rien de plus
  que voisins, un appel de plus par refus).
- Évaluation complète avec voisins interrompue à q30 (crédit API épuisé) : 29/29 réussies.
  `eval.py` écrit désormais un rapport partiel en cas d'erreur de l'API et renvoie 1.
- **Décision (ADR 0002)** : `ask.py` lit le contexte voisins par défaut (`--contexte`,
  variable `CONTEXTE`). `eval.py` garde « passages » par défaut, pour rester comparable à
  `reference-v1.json` tant qu'un run complet avec voisins n'existe pas.
- Plus de crédit API pour la suite de la formation : les modules suivants privilégient
  les mesures gratuites (recherche, prompts affichés, tests hors ligne).
