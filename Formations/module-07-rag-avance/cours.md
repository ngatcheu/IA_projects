# Cours 7 — RAG avancé : choisir une variante sur mesure

Durée : 2 h · Livrable : choix argumenté d'une variante (ADR) · Pratique : exercice

## Objectifs de la leçon

À la fin de cette leçon, vous saurez :

- identifier, à partir d'une évaluation, le maillon qui échoue (recherche, contexte, génération) ;
- situer les variantes avancées (contextual retrieval, GraphRAG, agentic RAG, Self-RAG / CRAG, multimodal, MCP) et le problème que chacune résout ;
- comparer des variantes par une mesure gratuite avant de payer ;
- choisir la correction la moins chère et la justifier dans un ADR.

Contextual retrieval, GraphRAG, Agentic RAG, Self-RAG, CRAG… Chaque variante répond à
une limite **précise** du RAG de base, et chacune a un prix : appels à l'ingestion,
latence, variabilité, exploitation. On l'adopte quand la mesure du module 6 montre cette
limite, pas parce qu'elle est à la mode.

| | Module 6 | Module 7 |
| --- | --- | --- |
| Question | le système est-il bon ? | que corriger, et avec quoi ? |
| Outil | `eval.py` | `eval.py --contexte`, `--correctif`, `lab7.py` |
| Résultat | rapport de métriques | une variante choisie, mesurée, écrite dans un ADR |

## 1. Partir de la mesure

Le rapport de référence du module 6 dit où est l'échec :

| Maillon | Mesure | Verdict |
| --- | --- | --- |
| Recherche (runbook) | recall@5 1,0 ; MRR 0,956 | rien à corriger sur ce golden set |
| Contexte (section) | q25 : RB-040 trouvé, mais sa section Résolution absente | **le seul échec réel** |
| Génération | 38/40, refus 10/10, fidélité 1,0 | le modèle lit bien ce qu'on lui donne |

Le problème dominant n'est ni la recherche ni le modèle : c'est le **découpage du
contexte**. Une étape (« Diagnostic ») a été trouvée, sa suite (« Résolution ») non. Toute
variante qui améliore la recherche (GraphRAG, contextual retrieval, reranker plus fort)
corrigerait un problème que nous n'avons pas mesuré.

## 2. Les variantes, et ce qu'elles corrigent

| Variante | Principe | Problème résolu | Coût | Chez nous ? |
| --- | --- | --- | --- | --- |
| Contexte élargi (voisins, parent) | donner au modèle les sections voisines, ou le document entier | passage trouvé, suite absente | contexte plus long | **oui : q25** |
| Self-RAG / CRAG | le système juge son contexte et relance la recherche s'il est insuffisant | recherche de mauvaise qualité | appels en plus, sur les cas douteux | variante corrective, à mesurer |
| Contextual retrieval | préfixer chaque passage d'un contexte généré à partir de son document, avant indexation | passages ambigus hors de leur document | un appel LLM par passage, réindexation | déjà en version gratuite (titre du runbook) |
| GraphRAG | entités, relations, résumés de communautés | questions globales, multi-sauts | ingestion très coûteuse, graphe à maintenir | non : questions locales |
| Agentic RAG | un agent décide quand et où chercher, itère | plusieurs sources, questions complexes | latence, coût, variabilité | non : une source (partie B) |
| Multimodal | indexer images, schémas, tableaux | documents riches en visuels | modèles et stockage plus lourds | non : runbooks en Markdown |
| MCP | protocole standard pour exposer sources et outils | intégrations hétérogènes | surface d'attaque (module 8) | non : partie B (module 12) |

Ordre à suivre, **du moins cher au plus cher** : parsing et découpage, recherche hybride,
reranking, contexte élargi, correction ciblée, contextual retrieval, puis seulement
agentic ou graphe. Les trois premiers sont faits (modules 3 et 4).

## 3. Mesurer les contextes sans payer

`code/variantes.py` construit quatre contextes à partir des **mêmes** passages trouvés ;
`code/lab7.py` mesure, sans appel au modèle, la part des faits attendus présents dans le
contexte. Si le fait n'est pas sous les yeux du modèle, aucun prompt ne le fera apparaître.

| Variante | Ce que lit le modèle | Faits présents | Questions complètes | Caractères | ~$ d'entrée par question |
| --- | --- | --- | --- | --- | --- |
| passages (référence) | 5 meilleurs passages | 0,971 | 34/35 | 4 316 | 0,0043 |
| k10 | 10 meilleurs passages | 1,000 | 35/35 | 8 742 | 0,0087 |
| voisins | chaque passage ± une section | 1,000 | 35/35 | 5 933 | 0,0059 |
| parent | 2 runbooks entiers | 1,000 | 35/35 | 6 340 | 0,0063 |

(35 questions couvertes ont des faits attendus ; les paraphrases n'en ont pas.)

Trois variantes corrigent q25. **k10** double le contexte pour le même gain. **voisins**
et **parent** coûtent un tiers à la moitié de plus. Parent n'est pas cher ici parce que
nos runbooks sont courts (~5 000 caractères) : sur des documents de 50 pages, il
exploserait le contexte, et voisins resterait borné.

Limite de cette mesure : « le fait est présent » ne dit pas que le modèle s'en servira,
ni qu'un contexte plus long ne le poussera pas à **répondre là où il devait refuser**. Les
questions « presque couvertes » sont précisément celles où un contexte plus riche contient
plus de quasi-réponses. Cela, seule la génération le mesure (section 5).

## 4. Contextual retrieval : la version gratuite est déjà là

Le principe : avant d'indexer un passage, un modèle lit le document entier et écrit une
phrase qui situe le passage (« Section Résolution du runbook de compromission d'un compte
de service : révocation, isolement… »). Le passage devient retrouvable par des mots qui
n'y figurent pas.

Notre découpage (module 1) préfixe déjà chaque passage du **titre de son runbook**
(`commun.py`, `f"{title} — {section}"`) : la version déterministe et gratuite du même
principe. Coût de la version complète, estimé sur notre corpus :

| Poste | Estimation |
| --- | --- |
| appels | 300, un par passage |
| entrée | 300 × (runbook ~1 200 tokens + passage ~200 + consigne ~100) ≈ 450 000 tokens ≈ 1,80 $ |
| sortie | 300 × ~80 tokens ≈ 24 000 tokens ≈ 0,48 $ |
| avec cache de prompt (le runbook est commun à ses 6 passages) | ≈ 1,3 $ |
| réindexation | 300 passages réencodés par e5 (~18 min sur ce poste), à refaire à chaque modification |

Ce n'est pas cher pour 50 runbooks. Mais cela corrige la **recherche**, et notre recherche
trouve déjà RB-040 au rang 2 : la dépense ne toucherait pas q25. À reconsidérer quand le
golden set montrera des passages trouvés trop loin, ou pas trouvés.

## 5. La variante corrective (esprit CRAG)

Self-RAG et CRAG ajoutent une étape de **jugement** : le contexte suffit-il ? Sinon, on
corrige (autre recherche, contexte plus large, recherche web dans CRAG). Notre version
minimale, `eval.py --correctif` : le modèle juge déjà, puisqu'il refuse quand le contexte
ne répond pas (règle 2 du prompt). Un refus alors que la recherche était confiante
déclenche **une** relance avec les runbooks entiers.

Avantage : on ne paie le contexte long que sur les refus (9 questions sur 50 dans la
référence). Risque : sur les 8 questions sans réponse qui atteignent le modèle, la
relance lui donne une seconde chance de répondre à tort. Le compromis se mesure, il ne
se devine pas.

Mesuré (claude-opus-5-5), sur les 9 questions refusées par la référence :

| Variante | q25 (faux refus) | 8 questions sans réponse | Coût |
| --- | --- | --- | --- |
| passages (référence) | refus | 8/8 refus | — |
| voisins | **corrigée** | 8/8 refus | 0,22 $ |
| parent (= ce que fait la relance corrective) | **corrigée** | 8/8 refus | 0,22 $ |

Les deux variantes corrigent q25 sans faire répondre une seule question sans réponse. La
variante corrective n'apporte donc rien de plus que voisins sur ce golden set, et elle
coûte un appel supplémentaire par refus : écartée.

Puis l'évaluation complète avec voisins : **q01 à q29 réussies (29/29)**, et arrêt à q30,
crédit API épuisé. q30 à q40 (identifiants, paraphrases, multi-docs, injections) n'ont pas
été rejouées : c'est écrit dans l'ADR comme un risque accepté, avec la commande pour le
lever. Une évaluation interrompue n'est pas une évaluation réussie : `eval.py` écrit
désormais un rapport partiel, marqué `interruption`, et renvoie 1.

## 6. Décider et écrire la décision

Une variante adoptée se documente dans un **ADR** (Architecture Decision Record) : le
contexte mesuré, les options écartées et pourquoi, la décision, ses conséquences et la
condition qui la remettrait en cause. Le nôtre : [adr/0002](../../adr/0002-contexte-elargi-rag.md).

## À retenir

- Mesurer d'abord : quel maillon échoue (recherche, contexte, génération) ?
- Corriger avec le moins cher qui règle **ce** problème ; nos 3 premiers échelons sont faits.
- Une mesure gratuite (faits présents dans le contexte) élimine des options avant de payer.
- Plus de contexte n'est pas gratuit : coût, et risque de répondre là où il fallait refuser.
- GraphRAG, agentic, multimodal : pour d'autres problèmes que les nôtres, pas « en mieux ».
- La décision s'écrit (ADR), avec la mesure qui la justifie et celle qui la remettrait en cause.

## Exercices

Préparation : voir « Lancer le module » dans le [README](README.md).

### Niveau 1 — Comprendre

**1.1** QCM — Le golden set montre recall@5 = 1,0 et un seul échec : la bonne section du
bon runbook manquait au contexte. Quelle variante essayer d'abord ?

- **a)** GraphRAG
- **b)** contextual retrieval
- **c)** contexte élargi (sections voisines)
- **d)** un reranker plus gros

<details><summary>Voir le corrigé</summary>

**c.** Le runbook est trouvé (recall 1,0) : a), b) et d) améliorent la recherche, qui n'est
pas en cause. Le contexte élargi agit sur le maillon fautif, sans appel à l'ingestion. La
mesure gratuite le confirme : voisins 35/35 faits présents, pour +37 % de contexte.
</details>

**1.2** Pourquoi `k10` n'est-il pas un bon choix, alors qu'il corrige aussi q25 ?

<details><summary>Voir le corrigé</summary>

Il double le contexte (8 742 caractères contre 4 316) pour corriger une question, et le
gain vient par hasard : le 6ᵉ à 10ᵉ passage contient ici la section manquante, sans
garantie ailleurs. Les voisins visent la cause (la suite du passage trouvé) avec un coût
borné. Et 10 passages de 10 runbooks différents, c'est plus de quasi-réponses pour les
questions où il faut refuser.
</details>

**1.3** Pourquoi la mesure « faits présents dans le contexte » ne suffit-elle pas pour
décider ?

<details><summary>Voir le corrigé</summary>

Elle est nécessaire, pas suffisante. Elle ne dit pas si le modèle utilisera le fait, ni
s'il refusera encore les questions sans réponse avec un contexte plus riche. Elle sert à
éliminer gratuitement (un contexte sans le fait est perdu d'avance), puis la génération
départage les finalistes.
</details>

### Niveau 2 — Choisir (exercice du support)

Pour chaque besoin, choisir une approche et la justifier en deux phrases.

**2.1** (a) Un moteur de réponses sur 20 000 pages de documentation technique.

<details><summary>Voir le corrigé</summary>

**RAG hybride + reranker, avec contexte élargi (voisins), et contextual retrieval si la
mesure montre des passages ambigus.** Les questions sont locales (une procédure, un
paramètre) : un bon retrieval suffit, et la documentation technique est pleine
d'identifiants (BM25). Sur 20 000 pages, le contextual retrieval coûte un appel par
passage (avec cache de prompt, quelques dizaines à centaines de dollars) : on le paie si
le golden set montre des passages « orphelins » (« cliquez sur Valider » sans savoir de
quel écran), pas par principe.
</details>

**2.2** (b) Une analyse des grands thèmes de 5 ans de comptes rendus d'incident.

<details><summary>Voir le corrigé</summary>

**GraphRAG, ou plus simplement une synthèse hiérarchique (map-reduce).** La question est
globale : aucun top-k de passages ne contient « les grands thèmes », il faut lire tout le
corpus. GraphRAG (entités, relations, résumés de communautés) le fait et permet ensuite
des questions multi-sauts (« quels services reviennent avec les incidents réseau ? ») ;
le coût d'ingestion est élevé mais ponctuel, sur un corpus qui change lentement. Si
seuls les thèmes comptent, un résumé par trimestre puis une synthèse des résumés coûte
bien moins.
</details>

**2.3** (c) Un assistant qui interroge le wiki, le système de tickets et l'outil de
supervision.

<details><summary>Voir le corrigé</summary>

**Agentic RAG, avec les sources exposées en outils (MCP).** Trois sources de nature
différente (texte, enregistrements, métriques en temps réel) : l'agent choisit laquelle
interroger et enchaîne (« l'alerte en cours » → « le runbook » → « les tickets
similaires »). MCP standardise l'accès aux trois ; le prix est la latence, la variabilité
et une surface d'attaque à sécuriser (module 8 : moindre privilège, lecture seule). C'est
la partie B de la formation.
</details>

**2.4** Un collègue propose d'activer `--correctif` en production « puisqu'il ne coûte
que sur les refus ». Quelle mesure exigez-vous avant ?

<details><summary>Voir le corrigé</summary>

Les **refus corrects** avec la variante : 10/10 au module 6. Si la relance fait répondre
une seule question « presque couverte », le système invente là où il refusait, ce qui
est pire qu'un faux refus pendant un incident. Ensuite seulement le gain (faux refus
corrigés) et le coût (relances × contexte long).
</details>

### Niveau 3 — Construire

**3.1** Lancez `lab7.py --detail`. Ajoutez une variante `voisins2` (± 2 sections) dans
`variantes.py` : que gagne-t-on ?

<details><summary>Voir le corrigé</summary>

Rien sur ce golden set : voisins atteint déjà 35/35. On paie le contexte en plus (à
mesurer avec la colonne caractères). Une variante qui n'améliore aucune question du
golden set ne s'adopte pas ; si on la croit utile, c'est qu'il manque une question au
golden set : l'écrire d'abord.
</details>

**3.2** Écrivez une question qui **casse** la variante voisins (le fait est à plus d'une
section du passage trouvé), ajoutez-la au golden set (v3) et mesurez.

<details><summary>Voir le corrigé</summary>

Démarche : choisir un runbook où la question s'appuie sur l'Escalade mais où la recherche
trouve le Contexte (début du document) ; vérifier avec `ask.py --recherche-seule` quelles
sections sortent ; ajouter la question, `eval.py --verifier`, puis `lab7.py`. Si voisins
la rate et parent la trouve, le choix de l'ADR doit être revu : c'est la condition de
remise en cause qu'il note.
</details>

**3.3** Rédigez l'ADR de votre propre projet pour l'un des besoins (a), (b) ou (c), sur le
modèle de `adr/0002` : contexte mesuré, options, décision, conséquences, condition de
remise en cause.
