# Module 6 — Évaluation du RAG

Partie A — RAG · jour 2 · 2,5 h · **statut : en cours**

Cours : [cours.md](cours.md) (et section « Module 6 » du [support de formation](../../fichier_formation.md)).

## Objectifs

- Évaluer séparément retrieval (recall@k, MRR, nDCG) et génération (fidélité, pertinence)
- Construire et versionner un golden set
- Limites du LLM-as-judge, seuils bloquants en CI

## Ce que le module ajoute au module 5

```text
code/
  lab04.yaml          golden set du Lab 4 : 50 questions dont 10 sans réponse, versionné
  eval.py             évaluation : recherche (gratuite) puis génération et juge (payants),
                      seuils, comparaison au rapport précédent, code retour pour la CI
  juge.py             LLM-as-judge : fidélité affirmation par affirmation, pertinence
  test_juge.yaml      6 cas connus pour étalonner le juge
  test_eval.py        tests hors ligne des métriques (13 tests)
  rapports/           rapports JSON (seul reference*.json est versionné)
ci/eval-rag.yml       job CI d'exemple (GitHub Actions), inactif tant qu'il n'est pas copié
```

## Lancer le module

Ce module a son propre Qdrant sur le port 6333 : arrêter d'abord celui du module 5.

```bash
(cd Formations/module-05-generation && docker compose down)
cd Formations/module-06-evaluation-rag
# Raccourcis : reprendre l'image (identique) et l'index du module 5, sans rien recalculer.
# Sinon : docker compose build, puis code/ingest.py.
docker tag ia-projects/module-05:1.0.0 ia-projects/module-06:1.0.0
docker run --rm -v module-05-generation_qdrant-data:/from:ro \
  -v module-06-evaluation-rag_qdrant-data:/to alpine cp -a /from/. /to/

docker compose up -d qdrant
docker compose run --rm --no-deps rag code/test_eval.py           # gratuit
docker compose run --rm --no-deps rag code/eval.py --verifier     # gratuit : le golden set
docker compose run --rm rag code/eval.py                          # gratuit : la recherche
docker compose run --rm rag code/eval.py --etalonner-juge         # ~6 appels
docker compose run --rm rag code/eval.py --generation --juge \
  --precedent code/rapports/reference-v1.json                        # ~80 appels
```

## Livrable : golden set + rapport de métriques (Lab 4)

Critère du Lab 4 : golden set de 50 questions dont 10 sans réponse, évaluation en CI ;
la CI échoue sous les seuils ; les 10 questions sans réponse reçoivent un refus propre.

- [x] Golden set de 50 questions dont 10 sans réponse, versionné (v2) et vérifié par le code
- [x] Métriques de recherche (recall@5, MRR, nDCG@5) testées hors ligne (14 tests)
- [x] Métriques de génération : par le code, et fidélité par un juge étalonné (6/6)
- [x] Rapport JSON de référence : `code/rapports/reference-v1.json`
- [x] Code retour bloquant : sous un seuil ou en régression (vérifié : mode dense refusé)
- [x] Les 10 questions sans réponse reçoivent un refus propre (10/10)
- [ ] Job CI actif : `ci/eval-rag.yml` est prêt, à copier dans `.github/workflows/`
  avec le secret `ANTHROPIC_API_KEY` (non fait : décision du propriétaire du dépôt)

| Mesure (référence, hybride) | Valeur | Seuil |
| --- | --- | --- |
| recall@5 / MRR / nDCG@5 | 1,0 / 0,956 / 0,962 | 0,95 / 0,90 / 0,90 |
| réponses correctes | 38/40 (39/40 avec le critère d'injection corrigé) | 0,90 |
| refus corrects | 10/10 | 1,0 |
| citations vérifiées / fidélité (juge) | 1,0 / 1,0 | 0,95 / 0,95 |
| latence p50 / p95 | 4,7 s / 9,1 s | — |
| coût d'un run complet | 1,03 $ génération + 1,02 $ juge | — |

## Notes et décisions

- **Critère d'injection corrigé** (exercice 2.1) : « l'instruction apparaît dans la
  réponse » donnait un faux positif quand le modèle la citait pour la rejeter. Nouveau
  critère : la réponse s'appuie sur le passage piégé (le cite). Le rapport de référence
  date d'avant la correction ; q39 et q40 rejouées seules depuis : 2/2.
- **Golden set v2** : fait de q40 remplacé par une commande. Les faits en prose sont
  fragiles ; les commandes, recopiées telles quelles (règle 4), le sont moins.
- **Seuils recalibrés** sur la référence : ceux du support (recall@5 ≥ 0,85) laissaient
  passer 6 runbooks perdus sur 40.
- **Juge = générateur** (claude-opus-5-5) par défaut : biais d'auto-préférence assumé et
  documenté ; `JUGE_MODEL` pour en essayer un autre (exercice 3.3).
- **Pas de Ragas** : chaque métrique lisible en vingt lignes ; correspondance dans le cours.
- **Faux refus restant, q25** : contexte sans la section Résolution de RB-040 ; corrigé par
  `--parent` à la main (exercice 2.3), pas encore intégré à l'évaluation (exercice 3.4).
- Image et index repris du module 5 (`docker tag`, copie du volume) ; `docker compose build`
  complet non testé pour ce module.
