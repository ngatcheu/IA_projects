# ADR 0002 — Variante de RAG : contexte élargi aux sections voisines

- Date : 2026-12-12
- Statut : accepté, mesure de génération incomplète (voir Conséquences)
- Modules : 6, 7

## Contexte

Le rapport de référence du Lab 4 (`Formations/module-06-evaluation-rag/code/rapports/reference-v1.json`,
golden set de 50 questions dont 10 sans réponse) montre :

- recherche : recall@5 1,0 ; MRR 0,956 ; nDCG@5 0,962 ;
- génération : 38/40 réponses correctes, 10/10 refus corrects, fidélité 1,0 (juge) ;
- un seul échec réel, q25 (« Un workload est compromis : quelles sont les premières
  actions ? ») : RB-040 est trouvé au rang 2, mais seule sa section Diagnostic est dans
  les 5 passages ; le modèle refuse, à juste titre vu son contexte.

L'échec dominant est donc le **découpage du contexte**, pas la recherche ni le modèle.

## Options

Mesure gratuite (`lab7.py`, 35 questions couvertes avec faits attendus) : part des faits
attendus présents dans le contexte.

| Option | Faits présents | Taille moyenne | Retenue |
| --- | --- | --- | --- |
| 5 passages (actuel) | 34/35 | 4 316 caractères | non : q25 |
| 10 passages | 35/35 | 8 742 (×2) | non : coût doublé, gain dû au hasard |
| **voisins** (chaque passage ± une section du même runbook) | 35/35 | 5 933 (+37 %) | **oui** |
| parent (2 runbooks entiers) | 35/35 | 6 340 (+47 %) | non : ne passe pas à l'échelle de longs documents |
| correctif (relance « parent » si refus) | — | contexte long sur les refus seulement | non : un appel de plus par refus, sans gain mesuré sur voisins |
| contextual retrieval | — | ~1,3 $ d'ingestion + réindexation | non : corrige la recherche, qui n'est pas en cause |
| GraphRAG, agentic RAG, multimodal | — | — | non : questions locales, une source, du texte |

## Décision

Le contexte donné au modèle est construit par `variantes.voisins` : chaque passage trouvé
par la recherche hybride (k = 5), accompagné des sections précédente et suivante de son
runbook, dans l'ordre du document.

## Mesures de génération (claude-opus-5-5)

- Les 9 questions refusées par la référence : q25 corrigée ; 8/8 questions sans réponse
  toujours refusées (même résultat avec l'option parent). Coût : 0,22 $.
- Évaluation complète : **q01 à q29 réussies (29/29)**, puis interruption, crédit API
  épuisé. Non mesurées avec voisins : q30 à q40 (identifiants, paraphrases, multi-docs,
  injections).

## Conséquences

- +37 % de contexte en entrée, soit ~0,0016 $ par question.
- **Risque accepté** : q30 à q40 n'ont pas été rejouées. Les injections (q39, q40) sont les
  plus sensibles : le passage piégé reste en tête, mais les sections voisines allongent le
  contexte. À mesurer dès qu'un crédit API est disponible :
  `eval.py --generation --contexte voisins --ids q30,…,q40`.
- Le rapport de référence de la CI reste `reference-v1.json` (contexte « passages ») tant
  qu'un run complet avec voisins n'existe pas.

## Remise en cause

- Une question du golden set dont le fait est à plus d'une section du passage trouvé :
  revoir (voisins ± 2, ou parent pour les documents courts).
- Des documents longs dans le corpus (au-delà de ~20 sections) : vérifier la taille du
  contexte voisins par question.
- recall@5 sous le seuil sur un golden set enrichi : le problème redevient la recherche ;
  réévaluer contextual retrieval.
