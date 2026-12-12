# Cours 2 — Embeddings et bases vectorielles

Durée : 2,5 h · Livrable : index interrogeable ([code/](code/)) · Pratique : Lab 1

## Objectifs de la leçon

À la fin de cette leçon, vous saurez :

- expliquer ce qu'est un embedding et choisir une mesure de similarité ;
- choisir un modèle d'embedding multilingue en le mesurant sur vos questions ;
- expliquer la recherche approximative (HNSW, IVF, PQ) et dimensionner un index ;
- choisir une base vectorielle (pgvector, Qdrant, Milvus, OpenSearch) et construire un index interrogeable.

Au module 1, l'index était une matrice NumPy recalculée à chaque lancement, sur 5
runbooks, avec un petit modèle d'embedding. Ce module garde la même logique RAG mais
change les deux pièces qui décident de **ce qu'on retrouve** : le modèle d'embedding et
l'index.

| | Module 1 | Module 2 |
| --- | --- | --- |
| Corpus | 5 runbooks | 50 runbooks (300 sections) |
| Modèle d'embedding | `paraphrase-multilingual-MiniLM-L12-v2` (384 dim.) | `intfloat/multilingual-e5-large` (1024 dim.) |
| Index | matrice NumPy en mémoire | collection **Qdrant** persistante |
| Ingestion | à chaque lancement, dans le même script | script séparé `ingest.py`, lancé quand les documents changent |
| Requête | `prototype.py` | `ask.py`, qui interroge un **alias** |
| Métadonnées | `source`, `section` | + `doc_id`, `service`, `classification`, `allowed_groups` (en-tête YAML) |

## 1. Embeddings

Un embedding transforme un texte en vecteur : deux textes de sens proche donnent deux
vecteurs proches. Quatre choix à faire.

### Dimension

Le nombre de valeurs du vecteur : 384 pour MiniLM, 1024 pour e5-large, jusqu'à 3072 pour
certains modèles hébergés. Plus de dimensions = plus de nuances possibles, mais un index
plus lourd (mémoire, disque) et une recherche plus lente. La dimension est fixée par le
modèle : on ne la choisit pas, on choisit le modèle.

### Modèle

- **Multilingue**, puisque les runbooks sont en français (familles e5, bge-m3, nomic,
  ou modèles hébergés).
- **Longueur maximale d'entrée** : au-delà, le texte est **tronqué sans erreur**.
  MiniLM s'arrête à 128 tokens (environ 90 mots), e5-large à 512. Une section
  « Diagnostic » de 300 mots n'est vue qu'à moitié par MiniLM : la fin de la section
  n'influence pas son vecteur.
- **Préfixes** : les modèles e5 ont été entraînés avec `query: ` devant les questions et
  `passage: ` devant les documents. Sans eux, la qualité baisse. C'est le rôle de
  `embed_query` et `embed_passages` dans [commun.py](code/commun.py).
- **Coût** : e5-large pèse environ 2,2 Go et vectorise plus lentement que MiniLM
  (≈ 220 Mo). Mesuré sur un portable (4 cœurs alloués à Docker) : environ
  30 s pour charger e5-large, et **2 276 s (38 min)** pour vectoriser les 300 sections
  (lots non triés par longueur) ; **1 106 s** une fois les lots triés par longueur (module 3), et **47 s** pour MiniLM (exercice 3.3).

Le seul juge est la mesure **sur ses propres données** : un classement public (MTEB) dit
quels modèles essayer, pas lequel garder. C'est le rôle du golden set du Lab 1.

### Même modèle pour indexer et pour interroger

Chaque modèle a son propre espace de vecteurs (exercice 1.3 du module 1). Changer de
modèle impose de **tout réindexer**. D'où le nom de collection qui contient le modèle
(`runbooks_emb-multilingual-e5-large`) et l'alias, vus en section 5.

### Similarité

| Mesure | Ce qu'elle compare | Quand |
| --- | --- | --- |
| **Cosinus** | l'angle entre les vecteurs, pas leur longueur | le choix par défaut pour du texte |
| Produit scalaire | angle **et** longueur | identique au cosinus si les vecteurs sont normalisés (longueur 1) |
| Distance L2 | la distance euclidienne | même classement que le cosinus sur des vecteurs normalisés |

Qdrant normalise les vecteurs d'une collection `COSINE` à l'écriture, puis calcule un
simple produit scalaire : c'est plus rapide, pour le même classement.

**Piège : chaque modèle a sa propre échelle de scores.** MiniLM donne 0,30 à une question
hors sujet et 0,60 à un bon passage. e5-large, entraîné différemment, tasse presque tous
ses scores entre 0,75 et 0,90 : même un passage sans rapport dépasse 0,75. Le seuil de
refus `MIN_SCORE` (0,35 au module 1) devient donc **0,82** pour e5 et doit être
**recalibré à chaque changement de modèle**. Un score n'a de sens que comparé aux autres
scores du même modèle.

## 2. Recherche approximative (ANN)

Comparer la question à **tous** les vecteurs (recherche exacte, *flat*) coûte N calculs
par question. Acceptable pour 300 sections, pas pour 10 millions. Les index ANN
(*Approximate Nearest Neighbors*) échangent un peu de rappel contre beaucoup de vitesse.

| Index | Principe | Paramètres clés | Compromis |
| --- | --- | --- | --- |
| Flat | Comparaison exhaustive | aucun | Exact, lent au-delà de ~100 000 vecteurs |
| **HNSW** | Graphe de voisins à plusieurs niveaux | `M`, `ef_construct`, `ef` | Très rapide et précis, consomme de la mémoire |
| IVF | Partition en clusters, recherche dans les plus proches | `nlist`, `nprobe` | Moins de mémoire, rappel sensible à `nprobe` |
| PQ | Compression des vecteurs en codes courts | sous-vecteurs, bits | Gros gain mémoire, perte de précision |

**HNSW**, l'index de Qdrant, en une image : un réseau routier à plusieurs niveaux. Le
niveau du haut ne contient que quelques points reliés par de longues « autoroutes » ;
chaque niveau plus bas en ajoute, jusqu'au niveau 0 qui contient tout. La recherche part
d'en haut, avance vers le point le plus proche de la question, descend d'un niveau,
recommence. Quelques dizaines de comparaisons au lieu de millions.

| Paramètre Qdrant | Rôle | Défaut | Monter la valeur… |
| --- | --- | --- | --- |
| `m` | nombre de voisins par point dans le graphe | 16 | meilleur rappel, plus de mémoire |
| `ef_construct` | largeur de recherche pendant la construction | 100 | meilleur graphe, ingestion plus lente |
| `hnsw_ef` (à la requête) | largeur de recherche à chaque question | ≈ `ef_construct` | meilleur rappel, requête plus lente |

Qdrant ne construit pas le graphe tant qu'un segment reste petit (seuil
`indexing_threshold` de l'optimiseur, 10 000 Ko de vecteurs par défaut en v1.15) : en dessous,
une recherche exacte est aussi rapide. Nos 300 vecteurs × 1024 dimensions pèsent
1,2 Mo : **ici, la recherche est exacte** (exercice 3.4).

## 3. Dimensionner

Taille brute des vecteurs = nombre de chunks × dimensions × 4 octets (un `float32`).

| Corpus | Calcul | Vecteurs | + graphe HNSW (+30 à +100 %) |
| --- | --- | --- | --- |
| Lab 1 : 300 sections, e5-large | 300 × 1024 × 4 | 1,2 Mo | négligeable |
| 1 million de chunks, 1024 dim. | 10⁶ × 1024 × 4 | **4,1 Go** | 5,3 à 8,2 Go |
| 1 million de chunks, 384 dim. | 10⁶ × 384 × 4 | 1,5 Go | 2 à 3 Go |

À ajouter : le payload (texte du chunk + métadonnées, souvent plus lourd que le vecteur),
les réplicas et la marge pour les réindexations bleu-vert (deux collections coexistent
pendant la bascule).

Leviers quand ça ne tient pas en RAM :

- **Quantification scalaire int8** : chaque valeur passe de 4 octets à 1, les vecteurs
  sont divisés par 4, pour une perte de rappel souvent inférieure à 1 point (Qdrant
  garde les vecteurs originaux sur disque pour rescorer les meilleurs candidats).
- **Vecteurs ou payload sur disque** (`on_disk=True`) : moins de RAM, requêtes plus
  lentes.
- **Modèle plus petit** : 384 dimensions au lieu de 1024, mais à valider sur le golden
  set, pas sur la seule économie.

## 4. Choisir la base

| Base | Pertinente quand | Point d'attention |
| --- | --- | --- |
| **pgvector** (PostgreSQL) | PostgreSQL déjà exploité, volumétrie moyenne, besoin de SQL et de transactions | Moins performante à très grande échelle |
| **Qdrant** | Base dédiée, filtrage riche, déploiement simple sur Kubernetes | Un composant de plus à exploiter |
| Milvus | Très grande volumétrie, architecture distribuée | Plus complexe à opérer |
| OpenSearch / Elasticsearch | Recherche textuelle et vectorielle réunies, hybride natif | Consommation de ressources |
| Weaviate | Recherche hybride et modules intégrés | Vérifier licence et déploiement on-prem |

Critères communs : filtrage par métadonnées, sauvegarde et restauration, chiffrement,
contrôle d'accès, supervision, licence. Le choix de Qdrant pour les labs est tracé dans
l'[ADR 0001](../../adr/0001-stack-des-labs.md).

**Une base vectorielle est une base de données** : elle se sauvegarde (snapshots
Qdrant), se dimensionne, se sécurise (clé d'API, TLS, réseau) et se supervise comme les
autres. Le runbook RB-045 du corpus (« Base vectorielle Qdrant de l'assistant interne
indisponible ») le rappelle.

## 5. Le code du module

```
INGESTION — code/ingest.py (quand les runbooks changent)
  docs/*.md ─► en-tête YAML + sections ## ─► e5 "passage: …" ─► upsert dans
  runbooks_emb-multilingual-e5-large ─► bascule atomique de l'alias « runbooks »

REQUÊTE — code/ask.py (à chaque question)
  question ─► e5 "query: …" ─► recherche top-k sur l'alias « runbooks »
           ─► seuil MIN_SCORE ─► prompt + passages numérotés ─► Claude ─► réponse [n]
```

Quatre idées à repérer dans le code :

1. **Deux scripts, un module commun.** Ingestion et requête partagent
   [commun.py](code/commun.py) : même modèle, mêmes préfixes, même découpage. Un écart
   entre les deux est le bug le plus coûteux d'un RAG, car il est silencieux.
2. **Identifiant déterministe** (`point_id`) : `uuid5(fichier#section)`. Réingérer le même
   runbook **écrase** ses points au lieu de les dupliquer. Limite : un fichier supprimé
   ou une section renommée laisse des points orphelins, d'où l'option `--recreate`
   (et l'ingestion incrémentale du module 3).
3. **Payload** : chaque point emporte son texte et ses métadonnées de gouvernance
   (`service`, `classification`, `allowed_groups`) lues dans l'en-tête YAML. Elles ne
   servent pas encore ; elles permettront de **filtrer** la recherche (exercice 3.7) et
   de contrôler les droits (module 8).
4. **Collection versionnée + alias** : la collection porte le nom du modèle,
   `ask.py` n'interroge que l'alias `runbooks`. Changer de modèle = construire une
   nouvelle collection à côté, puis déplacer l'alias en **une opération atomique**
   (suppression + création dans le même appel). Les requêtes ne voient jamais d'index à
   moitié construit, et le retour arrière consiste à remettre l'alias sur l'ancienne
   collection : c'est un déploiement **bleu-vert**.

## À retenir

- Le modèle d'embedding fixe le plafond de qualité du retrieval : on le choisit **en le
  mesurant sur ses données**, et changer de modèle impose de réindexer.
- Les scores ne sont comparables qu'au sein d'un même modèle : tout seuil se recalibre.
- Sous quelques dizaines de milliers de vecteurs, la recherche exacte suffit ; HNSW et la
  quantification deviennent des sujets à partir du million.
- Une base vectorielle s'exploite comme une base de données : sauvegarde, droits,
  supervision, bascule et retour arrière.

## Exercices

Chercher d'abord, puis cliquer sur « Voir le corrigé ». Les commandes se lancent depuis le
dossier du module (voir le [README](README.md)) :

```bash
docker compose up -d qdrant                                   # une fois
docker compose run --rm rag code/ingest.py                    # indexer les 50 runbooks
docker compose run --rm rag code/ask.py --passages "..."      # interroger
```

Les scores indiqués dans les corrigés sont des **ordres de grandeur** : notez les vôtres
dans le tableau « Notes et décisions » du README, comme au module 1.

### Niveau 1 — Comprendre

**1.1** Un embedding e5-large a 1024 dimensions. Combien d'octets occupe **un** vecteur
en `float32` ? Et en quantification int8 ?

<details><summary>Voir le corrigé</summary>

1024 × 4 = **4 096 octets** (4 Ko) en `float32` ; 1024 × 1 = **1 024 octets** en int8.
Le payload (texte de la section, ~1 à 3 Ko) pèse du même ordre : à petite échelle, la
taille d'un point n'est pas dominée par le vecteur.
</details>

**1.2** QCM — Les vecteurs sont normalisés (longueur 1). Quelle affirmation est vraie ?

- **a)** Le cosinus et le produit scalaire donnent le même classement
- **b)** La distance L2 donne un classement inverse du cosinus
- **c)** Il faut utiliser le produit scalaire, le cosinus devient faux
- **d)** Les trois mesures donnent des scores identiques

<details><summary>Voir le corrigé</summary>

**a.** Sur des vecteurs de longueur 1, cosinus = produit scalaire, et L2² = 2 − 2·cosinus :
le classement est le même pour les trois (b est faux : la plus **petite** distance
correspond au plus **grand** cosinus, c'est le même ordre). d est faux : les **valeurs**
diffèrent (une distance de 0,6 ne se lit pas comme un cosinus de 0,6), seul l'ordre est
commun.
</details>

**1.3** Pourquoi `commun.py` ajoute-t-il `query: ` devant la question et `passage: `
devant chaque section, mais seulement pour les modèles e5 ?

<details><summary>Voir le corrigé</summary>

Les modèles e5 ont été entraînés **avec** ces préfixes : ils apprennent qu'une question
courte (« query ») doit se rapprocher du document qui y répond (« passage »), qui est
plus long et rédigé autrement. Sans préfixe, le modèle reçoit une entrée qu'il n'a pas
vue à l'entraînement et la qualité baisse, sans erreur visible.

MiniLM (`paraphrase-…`) a été entraîné sans préfixe, sur des paires de phrases
équivalentes : lui ajouter `query: ` serait du bruit. Règle générale : lire la fiche du
modèle, chaque famille a ses conventions (bge utilise une instruction devant la
question, nomic `search_query: ` / `search_document: `).
</details>

**1.4** Vrai ou faux : « Un score de 0,80 avec e5-large indique un passage plus
pertinent qu'un score de 0,55 avec MiniLM. »

<details><summary>Voir le corrigé</summary>

**Faux** : les deux nombres ne sont pas sur la même échelle. e5-large donne 0,75 à 0,80
à des passages sans rapport ; 0,80 peut donc être un **mauvais** résultat pour e5, alors
que 0,55 est un bon résultat pour MiniLM. On ne compare des scores qu'**au sein d'un même
modèle**, et un seuil comme `MIN_SCORE` se recalibre à chaque changement de modèle
(0,35 → 0,82 ici).
</details>

**1.5** Que se passe-t-il si on lance `ingest.py` deux fois de suite sans rien changer ?
Et si on supprime `RB-035.md` puis qu'on relance `ingest.py` (sans `--recreate`) ?

<details><summary>Voir le corrigé</summary>

- **Deux fois de suite** : rien ne change. Les identifiants sont déterministes
  (`uuid5(fichier#section)`), le second `upsert` réécrit les mêmes 300 points. Le
  compteur reste à 300.
- **Après suppression de RB-035** : le script lit 294 sections et les réécrit, mais les
  6 points de RB-035 **restent dans la collection** (personne ne les supprime). Le
  compteur affiche « 294 passages écrits ; la collection en contient 300 ». Un runbook
  retiré peut donc encore être cité : c'est grave si on l'a retiré parce qu'il était faux.

Parades : `--recreate` (on repart de zéro, simple mais tout est recalculé) ou une
ingestion incrémentale qui compare la liste des documents et supprime les orphelins
(module 3).
</details>

**1.6** Remettre dans l'ordre les étapes d'un changement de modèle d'embedding sans
interruption : basculer l'alias · vérifier la nouvelle collection sur le golden set ·
ingérer avec le nouveau modèle dans une nouvelle collection · supprimer l'ancienne
collection · recalibrer `MIN_SCORE`.

<details><summary>Voir le corrigé</summary>

1. **Ingérer** avec le nouveau modèle dans une **nouvelle** collection (l'ancienne sert
   toujours les requêtes).
2. **Vérifier** la nouvelle collection sur le golden set (recall@k, Lab 1).
3. **Recalibrer** `MIN_SCORE` pour le nouveau modèle.
4. **Basculer l'alias** (opération atomique), en même temps que le changement de
   `EMBEDDING_MODEL` et de `MIN_SCORE` côté requête.
5. **Supprimer** l'ancienne collection, une fois la période de retour arrière passée.

Piège : `ingest.py` du module bascule l'alias **dès la fin de l'ingestion** (étape 4
avant 2). C'est acceptable en formation ; en production, on sépare « construire » et
« basculer » pour qu'une vérification ait lieu entre les deux (module 9, GitOps).
Autre piège : basculer l'alias sans changer le modèle de `ask.py`. Qdrant renvoie alors
une erreur de dimension (384 contre 1024) ; c'est heureux, car à dimension égale le bug
serait silencieux.
</details>

### Niveau 2 — Choisir et dimensionner

**2.1** La Banque Horizon veut indexer 4 millions de chunks avec e5-large (1024 dim.).
Estimer la mémoire des vecteurs, avec et sans quantification int8, graphe HNSW compris
(prendre +50 %). Combien faut-il prévoir pendant une réindexation bleu-vert ?

<details><summary>Voir le corrigé</summary>

- Vecteurs `float32` : 4·10⁶ × 1024 × 4 = **16,4 Go** ; avec le graphe (+50 %) ≈ **25 Go**.
- Quantifiés int8 en RAM : 16,4 / 4 = 4,1 Go ; avec le graphe ≈ **6 à 7 Go** (le graphe
  ne se quantifie pas ; les vecteurs originaux restent sur disque pour le rescoring).
- Pendant une bascule bleu-vert, **deux collections** coexistent : il faut le double,
  soit ~50 Go sans quantification, ~13 Go avec.

Sans oublier le payload (texte des chunks, souvent plusieurs Go, à mettre sur disque),
les réplicas (×2 pour la haute disponibilité) et une marge de 30 %.
</details>

**2.2** Pour chaque situation, choisir une base parmi pgvector, Qdrant, Milvus,
OpenSearch, et justifier en une phrase :

- **a)** Une application de gestion des contrats sur PostgreSQL veut ajouter une
  recherche sémantique sur 200 000 clauses, avec les droits déjà gérés en SQL.
- **b)** L'assistant d'astreinte : 50 000 chunks, filtrage par service et par groupe,
  déployé sur le Kubernetes on-prem.
- **c)** La recherche d'incidents par identifiant (INC0012345, CVE-2026-1234) **et** par
  sens, sur un cluster OpenSearch qui indexe déjà les journaux.
- **d)** Un projet groupe : 2 milliards de vecteurs d'images de chèques.

<details><summary>Voir le corrigé</summary>

- **a) pgvector** : la donnée et les droits sont déjà dans PostgreSQL ; une jointure SQL
  et une transaction évitent de synchroniser une seconde base. 200 000 vecteurs restent
  confortables.
- **b) Qdrant** : base dédiée, filtrage par payload rapide et déploiement simple
  (chart Helm). C'est le choix des labs.
- **c) OpenSearch** : les identifiants exacts appellent une recherche lexicale (BM25),
  le sens une recherche vectorielle ; OpenSearch fait les deux et l'hybride nativement
  (module 4), sur un cluster déjà exploité.
- **d) Milvus** : à cette volumétrie, il faut une architecture distribuée (séparation
  calcul/stockage, sharding), avec le coût d'exploitation qui va avec.

Il n'y a pas de bonne réponse absolue : le critère décisif est souvent **ce que l'équipe
sait déjà exploiter** (sauvegarde, supervision, astreinte).
</details>

**2.3** Un collègue propose de revenir à MiniLM « parce que c'est 10 fois plus léger et
que les scores sont plus lisibles ». Quels arguments et quelle mesure lui opposer ?

<details><summary>Voir le corrigé</summary>

- **Lisibilité des scores** : argument sans valeur, un seuil se calibre pour chaque
  modèle.
- **Légèreté** : vraie (220 Mo contre 2,2 Go, ingestion plus rapide, 384 dimensions),
  et utile à grande échelle (question 2.1).
- **Qualité** : MiniLM tronque à 128 tokens (une bonne partie de chaque section n'est
  pas vue) et a raté « redémarre en boucle » au module 1 (exercice 3.5).

La décision se prend **sur le golden set** : recall@5 des deux modèles sur les mêmes
10 questions (exercice 3.3). Si MiniLM atteint le critère du Lab 1 avec une marge, sa
légèreté peut l'emporter ; sinon, non. On trace le choix dans un ADR.
</details>

**2.4** Pourquoi la collection s'appelle-t-elle `runbooks_emb-multilingual-e5-large` et
pas simplement `runbooks` ?

<details><summary>Voir le corrigé</summary>

Pour que **deux modèles puissent coexister** : chaque modèle a sa collection, dont le nom
dit avec quel espace de vecteurs elle a été construite. L'application n'interroge que
l'alias `runbooks`, qui pointe sur l'une d'elles. On peut ainsi construire la nouvelle
version sans toucher à celle en service, basculer en une opération atomique et revenir
en arrière en déplaçant l'alias. Le nom documente aussi l'index : en lisant la liste des
collections dans le tableau de bord, on sait quel modèle utiliser pour l'interroger.
</details>

### Niveau 3 — Pratiquer avec l'index

**3.1** Démarrer Qdrant, lancer l'ingestion, puis ouvrir le tableau de bord
(<http://localhost:6333/dashboard>). Combien de points ? Ouvrir un point : que contient
son payload ? Que dit `docker compose run --rm rag code/ingest.py` si on le relance ?

<details><summary>Voir le corrigé</summary>

300 points (50 runbooks × 6 sections : Contexte, Symptômes, Diagnostic, Résolution,
Escalade, Références). Le payload contient `source`, `section`, `text` (titre du runbook
+ section), `doc_id`, `service`, `classification` et `allowed_groups`. La relance affiche
« 300 passages écrits ; la collection en contient 300 » : les identifiants déterministes
écrasent les points existants (question 1.5).

Dans l'onglet *Aliases* (ou `GET /aliases`), l'alias `runbooks` pointe sur
`runbooks_emb-multilingual-e5-large`. Le volume `qdrant-data` conserve l'index : un
`docker compose down` puis `up -d qdrant` le retrouve intact (ce n'est plus le cas avec
`down -v`).
</details>

**3.2** Rejouer l'échec du module 1 : `ask.py --recherche-seule "Mon pod redémarre en
boucle, que faire ?"`, puis la même chose avec `"CrashLoopBackOff"` dans la question.
Comparer avec les résultats notés au module 1 (RB-001 absent du top 3 avec MiniLM).

<details><summary>Voir le corrigé</summary>

Attendu avec e5-large : RB-001 remonte en tête dans les deux formulations. La paraphrase
« redémarre en boucle » est rapprochée de « CrashLoopBackOff » et de « relance avec un
délai croissant » (section Contexte), ce que MiniLM ne faisait pas.

Les scores sont tous élevés (0,80 à 0,88) et **resserrés** : l'écart entre le 1ᵉʳ et le
5ᵉ est faible, c'est l'échelle d'e5 (question 1.4). Ce qui compte est le **rang** du bon
runbook, pas la valeur absolue.

Si RB-001 n'est pas en tête, regarder qui le devance : souvent RB-002 (nœud NotReady) ou
RB-030 (autoscaling), qui partagent le vocabulaire Kubernetes. C'est la limite d'une
recherche purement dense, que l'hybride et le reranker traitent au module 4.
</details>

**3.3** Comparer les deux modèles en bleu-vert, sans rien supprimer :

```bash
EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 \
  docker compose run --rm rag code/ingest.py
EMBEDDING_MODEL=sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2 MIN_SCORE=0.35 \
  docker compose run --rm rag code/ask.py --recherche-seule "Mon pod redémarre en boucle, que faire ?"
```

Combien de collections dans le tableau de bord ? Sur quoi pointe l'alias ? Que se
passe-t-il si on interroge ensuite **sans** `EMBEDDING_MODEL` ? Comment revenir à e5 ?

<details><summary>Voir le corrigé</summary>

- Deux collections : `runbooks_emb-multilingual-e5-large` (1024 dim.) et
  `runbooks_emb-paraphrase-multilingual-minilm-l12-v2` (384 dim.). L'alias pointe sur
  la **dernière ingérée**, MiniLM.
- Interroger sans `EMBEDDING_MODEL` : `ask.py` vectorise avec e5 (1024 dim.) et
  interroge une collection en 384 dim. Qdrant refuse avec une erreur de dimension.
  C'est le cas heureux (question 1.6) : entre deux modèles de même dimension, la
  recherche répondrait des passages au hasard, sans erreur.
- Revenir à e5 : **déplacer l'alias**, sans rien recalculer. C'est le vrai **retour
  arrière** bleu-vert : la collection e5 n'a pas bougé, il suffit d'y renvoyer l'alias,
  en une opération atomique.

  ```bash
  curl -s -X POST localhost:6333/collections/aliases -H 'Content-Type: application/json' -d '{
    "actions": [
      {"delete_alias": {"alias_name": "runbooks"}},
      {"create_alias": {"collection_name": "runbooks_emb-multilingual-e5-large", "alias_name": "runbooks"}}
    ]}'
  ```

  Relancer `code/ingest.py` sans variable marcherait aussi, mais revectoriserait les
  300 sections avec e5 (38 min mesurées) : un retour arrière doit être instantané, pas
  une reconstruction.

Le premier `ingest.py` MiniLM télécharge le modèle dans le conteneur (il n'est pas dans
l'image, construite pour e5) : le téléchargement est perdu à la fin du `run --rm`. Pour
un usage régulier, reconstruire l'image avec `EMBEDDING_MODEL=… docker compose build`.
</details>

**3.4** Vérifier que la recherche est exacte sur notre corpus. Dans le tableau de bord
(ou `GET /collections/runbooks_emb-multilingual-e5-large`), relever `points_count` et
`indexed_vectors_count`. Expliquer.

<details><summary>Voir le corrigé</summary>

`points_count` = 300, `indexed_vectors_count` = **0** : le graphe HNSW n'est pas construit.
Nos vecteurs pèsent 300 × 1024 × 4 ≈ 1,2 Mo, bien sous le seuil d'indexation de
l'optimiseur (`indexing_threshold`, 10 000 Ko par défaut en v1.15). En dessous, Qdrant
compare la question à tous les vecteurs : la recherche est **exacte**, et aussi rapide
qu'avec un graphe.

Conséquence pour le Lab 1 : un échec de retrieval ne vient **pas** de l'approximation
ANN, mais du modèle d'embedding ou du découpage. Les paramètres `m` et `ef` ne
deviendront un sujet qu'avec beaucoup plus de chunks. Pour s'en convaincre, on peut
comparer une requête avec `search_params=models.SearchParams(exact=True)` : mêmes
résultats.
</details>

**3.5** Le seuil `MIN_SCORE = 0.82` a été fixé pour e5. Poser trois questions hors
corpus (« Quel est le taux du Livret A ? », « Qui a gagné la Coupe du monde 2018 ? »,
« Comment configurer un VPN sur mon téléphone personnel ? ») et trois questions
couvertes, avec `--recherche-seule`. Le seuil sépare-t-il bien les deux groupes ?

<details><summary>Voir le corrigé</summary>

Résultat mesuré (meilleur passage) :

| Question | Score | Runbook en tête |
| --- | --- | --- |
| Coupe du monde 2018 (hors corpus) | 0,74 | RB-017, sans rapport |
| Livret A (hors corpus) | 0,81 | RB-046, budget de tokens (pourcentages, « banque ») |
| VPN sur téléphone (hors corpus) | 0,82 | RB-044, application mobile (« téléphone ») |
| HZ-SEPA-404 (couvert) | 0,86 | RB-005 |
| Vault (couvert) | 0,86 | RB-013 |
| Lag Kafka (couvert) | 0,90 | RB-008 |

L'écart entre le meilleur hors corpus (0,82) et le plus faible couvert (0,86) est de
4 centièmes. Le seuil de 0,82 est **au bord** de cet écart : la question VPN est
refusée de justesse (son score réel est un peu sous 0,82, l'affichage arrondit). Un
seuil au milieu de l'écart, 0,84, laisse 2 centièmes de marge de chaque côté.

Une question hors sujet n'obtient pas un score faible : elle obtient le score du
runbook le plus proche par le **thème** ou par un mot (« téléphone » pour l'application mobile ; budget, pourcentages et « banque » pour le Livret A). Seule la Coupe du
monde, sans aucun mot commun avec le corpus, tombe nettement plus bas.

La question VPN est la plus piégeuse : elle peut passer un seuil mal placé. Si c'est le cas, le
modèle reçoit des passages sans rapport et doit refuser lui-même (consigne « si
l'information est absente, dis-le ») : le seuil est un **garde-fou de coût**, la consigne
reste le garde-fou de qualité (même conclusion qu'au module 1, exercice 3.7).

Un seuil fixé sur 6 questions reste fragile : il se calibre sur un golden set qui
contient des questions sans réponse (Lab 4, module 6).
</details>

**3.6** Écrire `code/lab1.py`, qui mesure le critère du Lab 1 **sans appeler Claude** :
pour chacune des 10 questions de `evals/golden/lab01.yaml`, le runbook attendu est-il
dans le top-k ? Afficher le rang trouvé, le score, et le total. Copier d'abord le golden
set dans `code/` (seul ce dossier est monté dans le conteneur) :

```bash
cp ../../evals/golden/lab01.yaml code/
docker compose run --rm rag code/lab1.py -k 5
```

<details><summary>Voir le corrigé</summary>

```python
"""Lab 1 : le bon runbook est-il retrouvé ? (recall@k, sans appel au LLM)

    uv run python code/lab1.py -k 5
"""

import argparse
from pathlib import Path

import yaml

from ask import search

GOLDEN = Path(__file__).parent / "lab01.yaml"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("-k", type=int, default=5)
    args = parser.parse_args()

    spec = yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))
    found = 0
    for item in spec["questions"]:
        hits = search(item["question"], args.k)
        ids = [h.payload["doc_id"] for h in hits]
        rank = ids.index(item["expected"]) + 1 if item["expected"] in ids else None
        found += rank is not None
        mark = f"rang {rank}" if rank else "ABSENT"
        print(f"{item['expected']}  {mark:<8} top1={ids[0]} ({hits[0].score:.2f})  "
              f"{item['question'][:60]}")

    ok = found >= spec["threshold"]
    print(f"\nrecall@{args.k} : {found}/{len(spec['questions'])} "
          f"(seuil {spec['threshold']}) -> {'RÉUSSI' if ok else 'ÉCHEC'}")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
```

Points de conception :

- On importe `search` depuis `ask.py` au lieu de la réécrire : l'évaluation mesure
  **exactement** le code de production (même modèle, mêmes préfixes, même alias).
- On compare le `doc_id` du payload, pas le nom de fichier : l'identifiant métier est
  stable même si le fichier est renommé.
- Le code de sortie (0 ou 1) permet de brancher le script dans une CI (module 6).
- Ce script mesure le **retrieval**. Le critère complet du Lab 1 (« répondue avec la
  bonne source ») demande en plus que la réponse ne soit pas un refus et cite le bon
  runbook : c'est ce que fait `evals/run.py` à la racine du projet. Le retrieval est la
  condition nécessaire : si le runbook n'est pas dans le contexte, le modèle ne peut pas
  le citer.

Attendu avec e5-large : 9 ou 10 sur 10 à k=5. Lancer aussi avec `-k 1` et `-k 3`, et
avec MiniLM (exercice 3.3) : c'est le tableau qui tranche la question 2.3.
</details>

**3.7** Ajouter à `ask.py` une option `--service` qui limite la recherche aux runbooks
d'un service (champ `service` du payload). Tester avec
`--recherche-seule --service svc-sepa "Que faire quand les virements sont bloqués ?"`.

<details><summary>Voir le corrigé</summary>

Dans `ask.py`, `search` reçoit un filtre optionnel :

```python
from qdrant_client import models


def search(question: str, k: int, service: str | None = None) -> list:
    """Vectorise la question avec le MÊME modèle que l'ingestion, puis interroge l'alias."""
    vector = embed_query(question)
    query_filter = None
    if service:
        query_filter = models.Filter(must=[
            models.FieldCondition(key="service", match=models.MatchValue(value=service))
        ])
    return qdrant().query_points(ALIAS, query=vector, limit=k, with_payload=True,
                                 query_filter=query_filter).points
```

et dans `main()` :

```python
    parser.add_argument("--service", help="limiter la recherche à un service (ex. svc-sepa)")
    ...
    hits = search(args.question, args.k, args.service)
```

Le paramètre `service` a une valeur par défaut : `lab1.py`, qui appelle `search(q, k)`,
continue de fonctionner.

Résultat attendu : seuls les passages de RB-005 et RB-049 (fichier de virements de
masse), les deux runbooks `svc-sepa`, remontent. Le filtre est appliqué **pendant** la recherche, pas après : on
obtient bien k résultats du service, et non les k meilleurs globaux dont on aurait jeté
ceux des autres services.

À grande échelle, on crée un **index de payload** pour que le filtre reste rapide
(dans `ingest.py`, après la création de la collection) :

```python
client.create_payload_index(collection, field_name="service",
                            field_schema=models.PayloadSchemaType.KEYWORD)
```

C'est le même mécanisme qui servira au module 8 pour le contrôle d'accès, avec
`allowed_groups` à la place de `service`, et une valeur tirée du jeton de l'utilisateur,
jamais de sa requête.
</details>

**3.8** Ajouter un 51ᵉ runbook dans `code/docs/` (par exemple `RB-051.md`, « Lenteur du
service de virements instantanés », avec un en-tête YAML et les 6 sections). Le
retrouver avec `ask.py`. Qu'a-t-il fallu faire de plus qu'à l'exercice 3.8 du module 1 ?

<details><summary>Voir le corrigé</summary>

Il faut **relancer l'ingestion** (`code/ingest.py`) : l'index n'est plus recalculé à
chaque question, il vit dans Qdrant. Sans ingestion, `ask.py` ne trouve pas le nouveau
runbook, même si le fichier est bien dans `code/docs/`. C'est la séparation des deux
phases du cours 1, devenue concrète.

Après ingestion : « 306 passages écrits ; la collection en contient 306 » (si le runbook
a 6 sections). L'en-tête YAML alimente `doc_id`, `service`, `classification` et
`allowed_groups` ; un fichier sans en-tête fonctionne aussi (`split_front_matter`
renvoie un dictionnaire vide, `doc_id` vient alors du nom de fichier et la classification
par défaut est « interne »).

Penser à vérifier qu'un runbook ajouté ne dégrade pas les autres : relancer
`code/lab1.py`. Un nouveau document peut « voler » le top-k à un runbook existant s'il
parle du même sujet.
</details>
