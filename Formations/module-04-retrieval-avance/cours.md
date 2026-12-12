# Cours 4 — Retrieval avancé : hybride, fusion, reranking

Durée : 3 h · Livrable : recherche hybride + reranker ([code/](code/)) · Pratique : Lab 3

## Objectifs de la leçon

À la fin de cette leçon, vous saurez :

- expliquer pourquoi la recherche dense seule rate les identifiants exacts ;
- combiner recherche dense et BM25, et fusionner leurs classements par RRF ;
- relire les candidats avec un reranker (cross-encoder) et en mesurer le coût ;
- comparer des variantes de recherche sur un golden set (recall@k) et changer de schéma sans tout recalculer.

Le gain de qualité le plus important d'un RAG se trouve souvent ici. Les modules 2 et 3
ont montré deux limites de la recherche dense seule :

- elle comprend le **sens**, mais confond ce qui se ressemble : `HZ-SEPA-404` et
  `HZ-SEPA-422` sont presque le même vecteur pour e5 ;
- elle classe des sections **voisines** sans savoir laquelle répond : la Résolution de
  RB-001 arrivait 6ᵉ sur 6, derrière les Références (module 2, exercice 3.2 bis).

Ce module ajoute une recherche **lexicale** (BM25), une **fusion** des deux classements
(RRF) et un **reranker** qui relit les meilleurs candidats.

| | Module 3 | Module 4 |
| --- | --- | --- |
| Vecteurs par point | 1 (dense e5) | 2, nommés : `dense` (e5) et `bm25` (creux) |
| Recherche | dense, top k | dense + BM25 (30 candidats chacun), fusion RRF, reranker |
| Code d'erreur exact (`HZ-EOD-512`) | retrouvé si le reste de la question aide | retrouvé par BM25 même sans contexte |
| Seuil de refus | cosinus du 1ᵉʳ passage | cosinus du meilleur candidat dense (inchangé) |
| Changer de schéma d'index | recalcul complet | vecteurs denses repris de l'ancienne collection |

## 1. Pourquoi le dense ne suffit pas

Un modèle d'embedding résume un passage en un point d'un espace à 1024 dimensions. Deux
textes **de même sens** tombent au même endroit, même sans mot commun : c'est sa force.
Mais un identifiant n'a pas de sens : `HZ-SEPA-404` et `HZ-SEPA-422` ne diffèrent que
par deux chiffres, que le tokenizer d'e5 découpe en morceaux génériques :

```
HZ-SEPA-404  ->  ▁  HZ  -  S  EPA  -40  4
HZ-SEPA-422  ->  ▁  HZ  -  S  EPA  -42  2
```

Cinq morceaux sur sept sont communs, et les deux qui diffèrent (`-40`/`-42`, `4`/`2`)
n'ont pas de sens propre. Leurs vecteurs sont très proches, et le passage qui contient
**exactement** le code n'a pas d'avantage décisif.

Ce que l'astreinte tape réellement : un code d'erreur copié d'un journal, un numéro de
ticket (`INC0041207`), un nom de job (`backup-nightly`), une CVE, un acronyme maison.
C'est exactement le terrain où la recherche dense est la plus faible.

## 2. La recherche lexicale : BM25

BM25 note un passage selon les **mots de la question qu'il contient** :

- un mot **rare** dans le corpus pèse lourd (IDF : `HZ-EOD-512` n'apparaît que dans
  RB-026) ; un mot fréquent (« erreur », « service ») presque rien ;
- répéter un mot aide, mais de moins en moins (saturation, paramètre `k1`) ;
- un passage long est légèrement pénalisé (paramètre `b`), sinon il gagnerait toujours.

Avant de compter, le texte est **normalisé** : minuscules, mots vides retirés (« le »,
« de », « que »), racinisation (« virements » → « vir »). La langue compte : on règle
le modèle BM25 en **français**.

### Dans Qdrant : un vecteur creux

BM25 se représente comme un **vecteur creux** (*sparse*) : un indice par racine de mot
présente, son poids en valeur ; tout le reste vaut zéro. Qdrant stocke ce vecteur à côté
du vecteur dense, dans le même point :

```python
client.create_collection(
    collection,
    vectors_config={"dense": models.VectorParams(size=1024, distance=models.Distance.COSINE)},
    sparse_vectors_config={"bm25": models.SparseVectorParams(modifier=models.Modifier.IDF)},
)
```

`modifier=IDF` : Qdrant calcule l'IDF sur toute la collection et le **tient à jour** à
chaque écriture. Le modèle `Qdrant/bm25` de fastembed ne fournit que la partie propre à
chaque passage (fréquences des mots, longueur) : un nouveau runbook ne force pas à
recalculer les autres.

| | Dense (e5-large) | BM25 |
| --- | --- | --- |
| Comprend | le sens, les paraphrases, les langues | les mots exacts, les identifiants |
| Rate | codes, numéros, noms propres rares | synonymes (« redémarre en boucle » ≠ « CrashLoopBackOff ») |
| Coût d'indexation | ~3,7 s par passage sur notre CPU | 300 passages en 1 s |
| Taille | 1024 flottants par passage | quelques dizaines de couples (indice, poids) |

## 3. Fusionner : Reciprocal Rank Fusion

On lance les deux recherches et on fusionne les classements. Les **scores** ne se
comparent pas (un cosinus vaut 0,85, un score BM25 vaut 12,3) ; les **rangs**, si :

```latex
score(d) = \sum_{i} \frac{1}{k + rang_i(d)}, \quad k = 60
```

```python
def rrf(rankings: list[list[Hit]], k: int = 60) -> list[Hit]:
    fused: dict[str, Hit] = {}
    for ranking in rankings:                      # un classement par méthode (dense, BM25)
        for rank, h in enumerate(ranking, start=1):
            f = fused.setdefault(h.id, Hit(h.id, h.payload, 0.0))
            f.score += 1.0 / (k + rank)
            f.ranks.update(h.ranks)
    return sorted(fused.values(), key=lambda h: h.score, reverse=True)
```

- Un passage **présent dans les deux listes** l'emporte presque toujours sur un passage
  premier d'une seule : 1/61 + 1/62 = 0,0325 contre 1/61 = 0,0164.
- `k` amortit l'écart entre les premiers rangs. Avec k = 60, être 1ᵉʳ ou 5ᵉ change peu
  (0,0164 contre 0,0154) : la fusion récompense l'**accord** des méthodes plus que la
  première place de l'une. Avec k petit, la tête de chaque liste domine.

Qdrant sait faire la même fusion côté serveur, en une seule requête (deux sous-requêtes
`prefetch`, puis `FusionQuery(RRF)`) : mode `serveur` de `retrieval.py`.

## 4. Reranking : relire les candidats

La recherche vectorielle compare deux vecteurs calculés **séparément** (*bi-encoder*) :
la question n'a jamais « vu » le passage. Un **cross-encoder** reçoit la question et le
passage **ensemble**, et sort un score de pertinence. Il est bien plus précis, mais il
faut un passage complet du modèle par candidat : impossible sur tout le corpus, possible
sur quelques dizaines.

Schéma habituel : récupérer 30 à 100 candidats, les réordonner, garder les 3 à 8
meilleurs. Sur notre CPU (VM WSL, 4 cœurs), le coût domine tout le reste :

| Reranker (fastembed) | Paramètres | Langues | Temps par paire mesuré |
| --- | --- | --- | --- |
| `BAAI/bge-reranker-v2-m3-int8` | 568 M (int8) | multilingue | ~6 s |
| `jinaai/jina-reranker-v2-base-multilingual` | 278 M | multilingue | ~3,5 s |
| `Xenova/ms-marco-MiniLM-L-6-v2` | 22 M | anglais | ~0,5 s |

La quantification int8 n'accélère que si le processeur a les instructions adaptées :
ici, le modèle int8 est le **plus lent**. Mesurer avant de choisir. Avec jina, 30
candidats coûtent ~110 s par question : on ne lui en donne que **10**
(`RERANK_CANDIDATES`), pris en tête de la fusion. Sur un serveur avec GPU, on en
donnerait 50 à 100.

Les scores d'un reranker sont des **logits** : non bornés, sans rapport avec un
cosinus. Le seuil `MIN_SCORE` calibré au module 2 reste appliqué au meilleur cosinus
dense, pas au score du reranker.

## 5. Autres leviers

| Technique | Principe | Utile pour |
| --- | --- | --- |
| Réécriture | Le LLM reformule en requête autonome, en utilisant l'historique | Conversations (« et pour la version 2 ? ») |
| Multi-query | Plusieurs reformulations, résultats fusionnés (RRF encore) | Questions vagues |
| HyDE | On génère une réponse hypothétique et on cherche avec elle | Question courte, documents longs |
| Décomposition | La question est scindée en sous-questions | Questions composites |
| Routage | Choix de la source ou de l'index selon la question | Plusieurs corpus |
| Filtres | Périmètre, date, langue, droits (module 8) | Toujours, avant la recherche |
| MMR | Pénalise un candidat trop proche de ceux déjà retenus | Top k rempli de quasi-doublons |
| Seuil | En dessous, « je n'ai pas l'information » | Questions hors corpus |

Chaque transformation par LLM ajoute un appel (latence, coût) **avant** la recherche.
Commencer par l'hybride et le reranker, qui ne coûtent aucun appel au LLM.

**Règle pratique** : changer une seule variable à la fois et mesurer. Sans mesure, on ne
sait pas si une « amélioration » en est une : c'est le rôle de `lab3.py`.

## 6. Changer de schéma sans tout recalculer

Ajouter un vecteur nommé change le **schéma** de la collection : on en crée une nouvelle
(`runbooks_emb-multilingual-e5-large_hybride`) et on bascule l'alias, comme au module 2.
Mais le modèle dense est le même : recalculer ses 300 vecteurs coûterait 18 minutes pour
obtenir exactement les mêmes nombres.

`ingest.py` les reprend donc de l'ancienne collection, point par point, quand le hash du
document **et** le texte du passage sont identiques. Seuls les vecteurs BM25 sont
calculés (1 s). Mesuré : **17 s** pour toute la migration.

## À retenir

- Dense et lexical se complètent : le sens d'un côté, les mots exacts de l'autre. Les
  identifiants (codes, tickets, jobs) sont le cas d'école du lexical.
- RRF fusionne des **rangs**, pas des scores : simple, sans calibrage, robuste.
- Le reranker est le levier le plus précis et le plus cher : son coût se mesure, et
  fixe le nombre de candidats qu'on peut lui donner.
- Une amélioration se prouve sur un golden set, variante par variante.

## Exercices

Le code de départ est celui du module 3. Les corrigés du niveau 3 sont en place dans
`code/` (`retrieval.py`, `lab3.py`, `lab03.yaml`, et les changements de `commun.py`,
`ingest.py`, `cdc.py`, `ask.py`) : les exercices consistent à les lire, les lancer et
noter les résultats.

```bash
cd Formations/module-04-retrieval-avance
docker compose up -d qdrant
docker compose run --rm rag code/ingest.py
docker compose run --rm rag code/cdc.py code/events/tickets.jsonl
```

### Niveau 1 — Comprendre

**1.1** Pourquoi la recherche dense peine-t-elle sur `HZ-SEPA-422`, alors qu'elle
retrouve « redémarre en boucle » sans le mot « CrashLoopBackOff » ?

<details><summary>Voir le corrigé</summary>

Le modèle dense a appris des **sens** : « redémarre en boucle » et « CrashLoopBackOff »
apparaissent dans des contextes semblables dans ses données d'entraînement, il les
rapproche. Un code maison n'a aucun sens appris : le tokenizer le découpe en morceaux
génériques (`HZ`, `S`, `EPA`, `-42`, `2`), presque les mêmes que pour `HZ-SEPA-404`. Le
vecteur de la question dit « une erreur SEPA », pas « l'erreur 422 ». BM25, lui, voit
le mot exact `422` (rare : un seul runbook), et lui donne un poids élevé.
</details>

**1.2** QCM — Dans RRF, pourquoi fusionner des **rangs** plutôt que des scores ?

- **a)** les rangs sont plus rapides à calculer
- **b)** les scores des deux méthodes n'ont pas la même échelle
- **c)** Qdrant ne renvoie pas les scores
- **d)** les rangs évitent d'avoir à choisir k

<details><summary>Voir le corrigé</summary>

**b.** Un cosinus e5 vit entre 0,74 et 0,90 sur notre corpus ; un score BM25 vaut
quelques unités à quelques dizaines, selon la longueur de la question. Additionner les
deux donnerait tout le poids à BM25. Normaliser (min-max…) est possible, mais fragile :
l'échelle change d'une question à l'autre. Les rangs n'ont pas ce problème. d) est faux :
RRF a justement un paramètre k.
</details>

**1.3** Bi-encoder et cross-encoder : lequel peut-on appliquer aux 300 sections à
chaque question, et pourquoi ?

<details><summary>Voir le corrigé</summary>

Le **bi-encoder** (e5) : les vecteurs des passages sont calculés **une fois**, à
l'ingestion ; à la question, on ne calcule qu'un vecteur (celui de la question), puis
300 produits scalaires, instantanés. Le **cross-encoder** doit relire chaque paire
(question, passage) : 300 passages du modèle par question, soit ~17 min avec jina sur
notre CPU (3,5 s par paire). On le réserve à quelques candidats déjà filtrés.
</details>

**1.4** Pourquoi le seuil `MIN_SCORE` reste-t-il appliqué au cosinus dense, même en
mode `rerank` ?

<details><summary>Voir le corrigé</summary>

Parce qu'il a été **calibré** sur cette échelle (module 2, exercice 3.5 : hors corpus
≤ 0,82, couvert ≥ 0,86). Un score RRF dépend seulement des rangs : le 1ᵉʳ de la fusion a
toujours à peu près le même score, que la question soit couverte ou non. Un score de
reranker (logit) aurait besoin de son propre calibrage, sur les mêmes questions
couvertes et hors corpus : c'est l'exercice 3.6.
</details>

**1.5** Que fait `modifier=IDF` sur le vecteur creux `bm25`, et pourquoi Qdrant doit-il
le calculer lui-même ?

<details><summary>Voir le corrigé</summary>

L'IDF (rareté d'un mot dans **toute** la collection) ne peut pas être calculé passage
par passage : il dépend de tous les autres. Si le modèle l'intégrait dans les vecteurs
à l'ingestion, chaque ajout de runbook changerait l'IDF de tous les mots et imposerait
de recalculer tous les vecteurs. Avec `modifier=IDF`, le vecteur stocké ne contient que
la partie locale (fréquence, longueur), et Qdrant applique l'IDF courant au moment de
la requête : l'ingestion incrémentale du module 3 reste valable.
</details>

### Niveau 2 — Choisir

**2.1** Calculer à la main le score RRF (k = 60) de trois passages, pour un classement
dense et un classement BM25 :

| Passage | Rang dense | Rang BM25 |
| --- | --- | --- |
| A | 1 | absent |
| B | 4 | 2 |
| C | absent | 1 |

<details><summary>Voir le corrigé</summary>

- A : 1/61 = 0,01639
- B : 1/64 + 1/62 = 0,01563 + 0,01613 = **0,03175**
- C : 1/61 = 0,01639

Ordre : **B**, puis A et C à égalité. B n'est premier nulle part, mais les deux méthodes
le placent haut : c'est ce que RRF récompense. Avec k = 1 : A = 0,5, B = 0,2 + 0,333 =
0,533, C = 0,5 : B gagne encore, mais de peu ; la tête de chaque liste pèse beaucoup plus.
</details>

**2.2** Votre astreinte tape surtout des codes d'erreur copiés de journaux. Un collègue
propose de remplacer e5 par BM25 seul (« plus simple, plus rapide »). Que répondre ?

<details><summary>Voir le corrigé</summary>

BM25 seul gagnerait sur les codes, mais perdrait tout ce que le dense a apporté au
module 2 : « redémarre en boucle » ne contient aucun mot de la section Symptômes de
RB-001. Le Lab 3 le mesure : la colonne `bm25` du tableau, sur les questions en langage
naturel. L'hybride garde les deux forces pour le prix d'une requête de plus (BM25 coûte
presque rien). Le bon argument n'est pas une opinion : c'est le tableau recall@5.
</details>

**2.3** Le reranker coûte ~3,5 s par paire sur notre CPU. Vous avez un budget de
latence de 10 s par question pour la recherche. Que faites-vous ?

<details><summary>Voir le corrigé</summary>

Options, à mesurer chacune sur le golden set :

- **Moins de candidats** : 2 ou 3 au reranker (≈ 7–10 s). Mais un reranker qui ne voit
  que le top 3 de la fusion ne peut que réordonner ce top 3 : il ne repêche plus rien.
- **Un modèle plus petit** : MiniLM-L-6 (~0,5 s par paire, 20 candidats en 10 s), au
  prix de la langue (entraîné en anglais) : exercice 3.5.
- **Tronquer les passages** relus (le coût croît avec la longueur) : risque de couper la
  partie utile.
- **Du matériel adapté** : un GPU, ou un CPU avec instructions vectorielles récentes ;
  en production, le reranker est souvent un service dédié.

Et se demander si le reranker est utile : si l'hybride atteint déjà le critère, son
coût n'est peut-être pas justifié.
</details>

**2.4** Multi-query et HyDE améliorent parfois le recall. Pourquoi ne pas les activer
par défaut ?

<details><summary>Voir le corrigé</summary>

Chacune ajoute **un appel au LLM avant la recherche** : latence (une à plusieurs
secondes), coût, et une nouvelle source d'erreur (une réponse hypothétique HyDE peut
inventer un code ou une commande, et la recherche ira chercher ce qui ressemble à
l'invention). À n'activer que si le golden set montre un gain sur un type de questions
précis (questions vagues pour multi-query, questions très courtes pour HyDE), et
seulement pour ce type, via un routage.
</details>

### Niveau 3 — Construire la recherche hybride

**3.1** Lancer le Lab 3 et remplir le tableau recall@5 des variantes. Le critère est-il
atteint ? Sur quelles questions le dense échoue-t-il, et pourquoi ?

```bash
docker compose run --rm rag code/lab3.py --detail --sans-rerank   # ~4 min
docker compose run --rm rag code/lab3.py --detail                 # + reranker : long sur CPU
```

<details><summary>Voir le corrigé</summary>

Mesuré (34 questions, k = 5, 30 candidats par méthode) :

| recall@5 | dense | BM25 | hybride | hybride + MiniLM-L-6 | hybride + jina-v2 |
| --- | --- | --- | --- | --- | --- |
| identifiant seul (12) | 9 | 12 | 11 | 12 | 12 |
| contexte trompeur (6) | 4 | 6 | 6 | 5 | 6 |
| langage naturel (10) | 10 | 10 | 10 | 10 | 10 |
| paraphrase (6) | 6 | 4 | 6 | 5 | 6 |
| **total (34)** | 29 | 32 | **33** | 32 | **34** |

**Critère atteint** : sur les 18 questions à identifiants, l'hybride en retrouve 17,
le dense 13.

Les échecs du dense ont deux causes :

- **un identifiant sans sens** : `INC0041207` et `notAfter` sont absents des 30
  premiers ; `kafka-horizon:9092` arrive 18ᵉ. Le vecteur de la question ne contient
  presque rien d'autre que des morceaux de tokens génériques ;
- **un contexte qui l'emporte sur le code** : « le batch de nuit renvoie HZ-INST-408 »
  met en tête RB-026 (batch de fin de journée) ; « HZ-TLS-021 côté Kafka » met en tête
  les runbooks Kafka. Le sens de la phrase écrase le code.

BM25 fait l'inverse : parfait sur les identifiants, il rate « paiements par carte
rejetés en masse » et « revenir à la version d'avant » (aucun mot commun avec RB-006 et
RB-019). L'hybride garde le meilleur des deux. Son seul échec : `kafka-horizon:9092`
(BM25 4ᵉ, dense absent → 7ᵉ après fusion).

**Attention au golden set** : une première version, où chaque code était accompagné de
son sujet (« HZ-EOD-512 dans les logs, que faire ? »), donnait 14/14 au rang 1 à toutes
les variantes. Un golden set qui ne départage pas les variantes ne prouve rien : il faut
des questions qui ressemblent à ce que tape l'astreinte.
</details>

**3.2** Lire `rrf()` dans `retrieval.py`, puis `--passages` sur une question où le dense
échoue. Que montrent les rangs affichés entre parenthèses ?

```bash
docker compose run --rm rag code/ask.py --mode hybride --recherche-seule "HZ-TLS-021 côté Kafka"
docker compose run --rm rag code/ask.py --mode dense --recherche-seule "HZ-TLS-021 côté Kafka"
```

<details><summary>Voir le corrigé</summary>

Mesuré :

```
dense    [1] 0.8315  RB-009 — Contexte     (dense 1)          Kafka
         [2] 0.8280  RB-009 — Diagnostic   (dense 2)          Kafka
         [3] 0.8251  RB-008 — Contexte     (dense 3)          Kafka
hybride  [1] 0.0304  RB-003 — Symptômes    (dense 10, bm25 2) TLS : la bonne réponse
         [2] 0.0301  RB-029 — Diagnostic   (dense 6, bm25 7)
         [3] 0.0289  RB-009 — Diagnostic   (dense 2, bm25 18)
```

En mode dense, le top 3 est entièrement Kafka : la réponse serait fausse **et**
sourcée, le pire des cas. En mode hybride, RB-003 Symptômes, 10ᵉ pour le dense mais 2ᵉ
pour BM25 (il contient `HZ-TLS-021`), passe en tête : 1/70 + 1/62 = 0,0304. RB-009
Contexte, 1ᵉʳ du dense mais 22ᵉ de BM25, tombe 4ᵉ (1/61 + 1/82 = 0,0286). Un passage
classé correctement **par les deux** méthodes passe devant le premier d'une seule :
c'est l'accord des méthodes que RRF récompense.
</details>

**3.3** Comparer la fusion faite en Python (`--mode hybride`) et celle faite par Qdrant
(`--mode serveur`) sur trois questions. Les classements sont-ils identiques ? Lire les
scores : quel `k` Qdrant utilise-t-il ?

<details><summary>Voir le corrigé</summary>

Mesuré (Qdrant 1.15.4), scores du mode `serveur` :

| Question | Passage | Rangs (dense, BM25) | Score serveur |
| --- | --- | --- | --- |
| `INC0041207` | ticket INC0041207 | (absent, 1) | 0,5000 = 1/2 |
| `INC0041207` | RB-043 Contexte | (2, absent) | 0,3333 = 1/3 |
| `INC0041207` | RB-043 Références | (3, absent) | 0,2500 = 1/4 |
| Vault | RB-013 Escalade | (1, 3) | 0,7500 = 1/2 + 1/4 |

Qdrant calcule 1/(rang + 1) : c'est **k = 1** dans notre formule, pas 60. Dans cette
version, k n'est pas réglable. Conséquence sur « HZ-TLS-021 côté Kafka » : côté
serveur, RB-009 Contexte (1ᵉʳ du dense) prend la tête (0,54), devant RB-003 Résolution
et Symptômes ; avec k = 60, c'est RB-003 Symptômes. Avec k petit, la tête de **chaque**
liste pèse lourd ; avec k = 60, l'accord des deux listes l'emporte. Les deux mettent
RB-003 dans le top 3.

Autre différence : les égalités. Pour `INC0041207`, le ticket (1ᵉʳ de BM25) et RB-040
(1ᵉʳ du dense) ont le même score. Notre `rrf()` garde l'ordre d'insertion (dense
d'abord) et met RB-040 devant ; Qdrant met le ticket devant. Une égalité tranchée au
hasard de l'implémentation change le rang 1.

Choix : la fusion côté serveur économise un aller-retour et le transfert de 60
candidats ; la fusion en Python laisse le choix de k, des poids par méthode et affiche
les rangs (précieux pour comprendre un échec). Pour un cours, Python ; en production,
le serveur, une fois les paramètres validés sur le golden set.
</details>

**3.4** Faire varier k dans `rrf()` (1, 10, 60, 200) et relancer
`lab3.py --sans-rerank`. Le recall@5 change-t-il ?

<details><summary>Voir le corrigé</summary>

Mesuré (34 questions, sans reranker) :

| k | recall@1 | recall@5 |
| --- | --- | --- |
| 1 (comme Qdrant 1.15) | 26 | 33 |
| 10 | **28** | 33 |
| 60 | 27 | 33 |
| 200 | 27 | 33 |

Le recall@5 ne bouge pas : les bons runbooks sont presque toujours dans les premiers
rangs d'au moins une liste. Seul le rang 1 change, de 2 questions sur 34 au plus. À k
petit, la première place de chaque liste domine ; à k grand, seule la présence dans
les deux listes compte. k = 10 gagne d'une question : trop peu pour changer la valeur
par défaut, k = 60 (article d'origine, Cormack et al., 2009), robuste sans réglage. On
ne la change que si un golden set plus grand le justifie.
</details>

**3.5** Comparer deux rerankers : jina-v2 multilingue (défaut) et ms-marco-MiniLM-L-6
(anglais, 20 fois plus petit). Mesurer le temps et le recall@5.

```bash
docker compose run --rm -e RERANK_MODEL=Xenova/ms-marco-MiniLM-L-6-v2 rag code/lab3.py --detail
docker compose run --rm rag code/lab3.py --detail
```

<details><summary>Voir le corrigé</summary>

MiniLM-L-6 : **5,4 s par question** (10 candidats), total 32/34, **moins bien que
l'hybride seul** (33/34). Il repêche `kafka-horizon:9092` (7ᵉ → 4ᵉ), mais il chasse
du top 5 deux bonnes réponses :

- « HZ-DB-028 sur svc-sepa » : 1ᵉʳ après fusion, absent après reranking. Le modèle,
  entraîné sur des questions en anglais, s'accroche au mot « sepa » et préfère les
  sections SEPA au code exact ;
- « Les paiements par carte sont rejetés en masse » : 4ᵉ → absent.

jina-v2 multilingue : **34/34**, 33 s par question (6 fois plus lent). Il garde au
rang 1 tout ce que la fusion avait trouvé, « HZ-DB-028 sur svc-sepa » compris, et il
remonte ce que la fusion classait mal :

| Question | Après fusion | Après jina |
| --- | --- | --- |
| `INC0041207` | 2 | **1** |
| `notAfter` | 2 | **1** |
| `kafka-horizon:9092` | 7 (hors top 5) | **4** |
| Le batch de nuit renvoie HZ-INST-408 | 2 | **1** |
| Les paiements par carte sont rejetés en masse | 4 | **1** |
| Comment revenir à la version d'avant d'une appli ? | 2 | **1** |

Leçon : un reranker n'est **pas** une amélioration garantie. Hors de sa langue,
MiniLM dégrade le classement ; jina, multilingue, le corrige. Le choix se paie en
latence : 33 s par question sur notre CPU, inacceptable pour une astreinte telle
quelle. En production : GPU ou service dédié, ou bien l'hybride seul (33/34 ici) si
le budget de latence l'impose.

Note de mesure : sur cette machine (mémoire Windows saturée), e5 et jina chargés dans le
même processus faisaient passer une question à plus de 5 minutes. Les candidats ont été
extraits dans un premier processus (e5), puis réordonnés dans un second (jina seul).
</details>

**3.6** Le seuil. Lancer `ask.py --mode hybride --passages` sur `INC0041207`,
`notAfter`, `hsm-par2` et sur la question hors corpus « Quel est le taux du Livret A ? ».
Que dit le meilleur cosinus dense ? Le nombre de résultats BM25 permettrait-il de
distinguer les questions couvertes de la question hors corpus ?

<details><summary>Voir le corrigé</summary>

Mesuré :

| Question | Meilleur cosinus dense | Résultats BM25 (sur 30) | 1ᵉʳ de l'hybride |
| --- | --- | --- | --- |
| `INC0041207` | 0,807 | 1 | RB-040 (le ticket est 2ᵉ, à égalité) |
| `notAfter` | 0,808 | 2 | RB-002 (RB-003 est 2ᵉ) |
| `hsm-par2` | 0,809 | 17 | **RB-006**, la bonne réponse |
| Quel est le taux du Livret A ? (hors corpus) | 0,807 | 30 | RB-021 |

Les trois questions couvertes sont **sous le seuil 0,82** : `ask.py` répond « Je n'ai
pas cette information », alors que l'hybride a trouvé le bon document (1ᵉʳ ou 2ᵉ). Le
seuil, calibré au module 2 pour la recherche dense, devient un contresens avec
l'hybride : le cosinus d'un identifiant seul (0,807) est le même que celui d'une
question hors corpus (0,807).

Le nombre de résultats BM25 ne suffit pas non plus : la question hors corpus en
obtient 30 (« taux » est un mot courant), plus que `hsm-par2`. Un identifiant
**inconnu** ne renverrait rien, mais une question hors corpus en langage courant
renvoie toujours quelque chose.

Ce qui reste :

- un seuil sur le score du **reranker**, qui lit la question et le passage : le seul
  signal qui juge la pertinence, et non la ressemblance. À calibrer avec jina (son
  échelle est propre au modèle) ;
- ne jamais seuiller le score RRF : il ne dépend que des rangs, le premier a toujours
  à peu près le même score.

Le module 6 (évaluation) construit le jeu de questions hors corpus nécessaire à ce
calibrage.
</details>

**3.7** Non-régression : relancer `lab1.py` en mode `hybride`. Le critère du Lab 1
tient-il toujours ?

```bash
docker compose run --rm rag code/lab1.py -k 1 --mode hybride
```

<details><summary>Voir le corrigé</summary>

Oui : les 10 questions du Lab 1 sont aussi dans le golden set du Lab 3 (type
« langage naturel »), toutes au rang 1 en dense, BM25 et hybride. Toute modification
de la recherche doit repasser les golden sets des labs précédents : une amélioration
sur les identifiants qui casserait les questions en langage naturel serait une
régression.
</details>
