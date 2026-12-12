# Cours 3 — Ingestion : parsing, chunking, pipelines

Durée : 2,5 h · Livrable : pipeline d'ingestion incrémental ([code/](code/)) · Pratique : Lab 2

## Objectifs de la leçon

À la fin de cette leçon, vous saurez :

- parser des documents (PDF, tableaux, HTML) en conservant leur structure ;
- choisir une stratégie de découpage (taille fixe, structure, parent-document) ;
- conserver les métadonnées utiles (source, section, droits, version) ;
- construire une ingestion incrémentale : empreintes, CDC, déduplication, masquage des données personnelles.

L'ingestion est l'étape qui pèse le plus sur la qualité finale. Un tableau mal extrait,
un chunk coupé au milieu d'une procédure, un runbook retiré mais toujours indexé : aucun
reranker ni aucun prompt ne rattrape ces erreurs plus loin.

Le module 2 recalcule tout à chaque ingestion et ne sait pas retirer un document. Ce
module en fait un **pipeline** : il ne traite que ce qui change, supprime ce qui
disparaît, masque les données personnelles et accepte une seconde source (des tickets,
arrivant sous forme d'événements).

| | Module 2 | Module 3 |
| --- | --- | --- |
| Relancer l'ingestion sans changement | revectorise les 300 sections | ne calcule rien (le modèle n'est même pas chargé) |
| Runbook modifié | réécrit (même identifiant) | seul ce runbook est revectorisé |
| Runbook supprimé | reste dans l'index | ses points sont supprimés |
| Section supprimée d'un runbook | reste dans l'index | supprimée |
| Doublon (même contenu, autre nom) | indexé deux fois | détecté, ignoré |
| Données personnelles | indexées telles quelles | masquées avant les embeddings |
| Sources | fichiers Markdown | + flux d'événements de tickets (CDC simulé) |

## 1. Parsing

Le parsing extrait le texte **et sa structure** (titres, listes, tableaux) d'un format de
fichier, en laissant tomber la mise en page.

| Format | Difficulté | Approche |
| --- | --- | --- |
| Markdown, texte | aucune | lecture directe (nos runbooks) |
| PDF texte | ordre de lecture, colonnes, en-têtes et pieds de page répétés | extraction avec reconstruction de la structure |
| PDF scanné | pas de texte du tout, seulement une image | **OCR**, puis contrôle qualité (taux de mots inconnus) |
| Tableaux | aplatis, ils deviennent une suite de nombres sans en-têtes | garder du Markdown ou du HTML structuré |
| HTML (Confluence) | menus, pieds de page, fils d'Ariane, bannières | extraire la zone de contenu, jeter le reste |
| Tickets, e-mails | signatures, citations des messages précédents | nettoyage spécifique à la source |

Outils courants : **Docling** et **Unstructured** (PDF, DOCX, HTML, avec tableaux),
**Apache Tika** (très nombreux formats, texte brut), un OCR comme Tesseract pour les
scans.

Pourquoi les tableaux comptent : une ligne « `hsm-par1 | 8 % | P2` » n'a de sens qu'avec
l'en-tête « `Équipement | Seuil | Priorité` ». Aplati, le tableau devient « hsm-par1 8 %
P2 », que ni l'embedding ni le modèle ne savent relier à la question « à partir de quel
taux ouvre-t-on un P2 ? ».

## 2. Chunking

Le chunk est l'unité que l'on retrouve et que l'on donne au modèle. Trop petit, il perd
son sens (« Relancer le job. » : quel job ?) ; trop gros, il dilue le vecteur et apporte
du bruit dans le prompt.

| Stratégie | Principe | Quand l'utiliser |
| --- | --- | --- |
| Taille fixe + chevauchement | 200 à 1 000 tokens, 10 à 20 % de recouvrement | Point de départ, textes sans structure |
| **Par structure** | Découpe selon les titres et paragraphes | Documentation, procédures, contrats (nos runbooks) |
| Sémantique | Coupe quand le sujet change (distance entre phrases consécutives) | Textes longs sans titres, transcriptions |
| **Parent-document** | On indexe de petits chunks, on donne au modèle la section ou le document parent | Précision de la recherche **et** contexte complet |
| Contextuel | On préfixe chaque chunk d'une phrase qui le situe dans son document | Chunks ambigus hors contexte |

### Notre corpus, mesuré

Le découpage du module 2 coupe chaque runbook à ses titres `##` : 300 sections, de 231 à
1 755 caractères (médiane 588).

| Section | Taille moyenne | Taille max |
| --- | --- | --- |
| Diagnostic | 1 314 car. | 1 755 car. |
| Résolution | 1 327 car. | 1 711 car. |
| Contexte | 687 car. | 1 007 car. |
| Escalade | 544 car. | 798 car. |
| Symptômes | 406 car. | 500 car. |
| Références | 324 car. | 392 car. |

Mesurées avec le tokenizer d'e5 (exercice 3.1), titre du runbook compris : médiane
180 tokens, maximum **609**. **13 sections Diagnostic et Résolution dépassent les 512
tokens d'e5-large** et sont tronquées sans erreur ; MiniLM (128 tokens) en tronque 236
sur 300. Le découpage par structure convient à ce corpus, à condition de recouper les
sections trop longues.

Deux défauts constatés aux modules 1 et 2 viennent du chunking, pas du modèle :

- **Une procédure éclatée** : « que faire pour HZ-SEPA-404 ? » retrouve Symptômes,
  Contexte et Escalade, mais pas Résolution, qui ne mentionne pas le code. Le
  **parent-document** répond à ce problème : on retrouve par section, mais on donne au
  modèle le runbook entier (exercice 3.4).
- **Le titre collé devant chaque section** rapproche toutes les sections d'un runbook
  (scores serrés). C'est une forme simple de chunking **contextuel** : utile pour
  qu'une section « Escalade » reste compréhensible seule, au prix d'une moins bonne
  discrimination entre sections d'un même document.

## 3. Métadonnées à conserver

Chaque chunk emporte : source, titre et section, position dans le document, date de
version, langue, **classification** et **liste des groupes autorisés** (indispensables au
module 8). La classification d'un document se propage à **tous** ses chunks.

Pour le pipeline lui-même, on ajoute la **traçabilité du calcul** :

| Champ | Rôle |
| --- | --- |
| `content_hash` | empreinte du document : savoir s'il a changé depuis la dernière ingestion |
| `chunker_version` | version du découpage : la changer force la réindexation de tout |
| `embedding_model` | modèle qui a calculé le vecteur : détecter un mélange d'espaces |
| `source_system` | quel pipeline a écrit le point (runbooks, servicenow…) |
| `position` | rang de la section dans son document : reconstituer le parent dans l'ordre |

## 4. Ingestion incrémentale

```
1. lister les documents sources        ─► doc_id -> hash du contenu
2. lire l'état de l'index (scroll)     ─► doc_id -> hash indexé + ids des points
3. comparer
     hash identique          ─► inchangé : rien à faire
     hash différent / absent ─► à (ré)écrire
     dans l'index seulement  ─► supprimé à la source : à retirer
4. vectoriser et écrire les seuls documents à (ré)écrire
5. supprimer les points en trop : documents retirés, sections disparues
```

Trois propriétés à obtenir :

- **Incrémentale** : un document inchangé ne coûte rien. Avec e5-large sur CPU, c'est la
  différence entre quelques secondes et plusieurs minutes.
- **Complète** : un document supprimé ou une section disparue quitte l'index. Un runbook
  retiré parce qu'il était faux ne doit plus être cité.
- **Idempotente** : relancer le job, même après une interruption, donne le même index.
  Identifiants déterministes, et suppressions calculées par différence.

Ordre des opérations : écrire les nouveaux points **puis** supprimer ceux qui restent de
l'ancienne version. Dans l'ordre inverse, le document disparaît de l'index le temps de
la vectorisation, et un plantage entre les deux le laisse absent.

Chaque pipeline ne gère **que ses propres points** (champ `source_system`). Sinon,
l'ingestion des runbooks, qui ne voit pas les tickets dans `docs/`, les supprimerait.

## 5. Pipelines d'entreprise

En entreprise, l'ingestion est un flux continu, pas un chargement unique.

**CDC (Change Data Capture).** On capte les changements d'une source par son journal
(Debezium vers Kafka) ou par une API delta, au lieu de tout recharger. Chaque événement
(création, modification, suppression) devient un upsert ou une suppression de chunks.
Trois difficultés :

- **L'ordre** : un événement peut arriver en retard. On compare une **version** (ou une
  date de modification) et on ignore ce qui est plus ancien que l'état connu.
- **Les rejeux** : après une panne, le consommateur relit des événements déjà traités.
  L'idempotence les rend sans effet.
- **Les suppressions** : si l'on oublie qu'un ticket a été supprimé, une vieille
  modification arrivée en retard le **ressuscite**. On garde donc une trace de la
  suppression (une *pierre tombale*, ou *tombstone*) avec sa version.

**Nettoyage** : retirer menus, signatures et texte répété, normaliser l'encodage,
détecter la langue.

**Déduplication** : exacte (hash du texte normalisé) et approchée (MinHash, ou similarité
d'embeddings au-dessus d'un seuil). On garde une version canonique. Sans
déduplication, trois copies d'une page Confluence occupent trois places du top-k.

**Données personnelles (PII)** : détection par règles (e-mail, IBAN, téléphone) et par
reconnaissance d'entités pour les noms (Microsoft Presidio), puis suppression ou
pseudonymisation **avant** le calcul des embeddings et l'écriture du payload. Ne jamais
journaliser le texte brut : on journalise le **nombre** de masquages.

**Versioning des embeddings** : modèle, dimension, version du découpage, stockés avec
chaque chunk (section 3).

**Dérive des données** : suivre la distribution des documents (longueur, langue, sujets,
centroïde des embeddings) et celle des questions. Mesures usuelles : PSI, test de
Kolmogorov-Smirnov, distance entre centroïdes, hausse du taux de questions sans réponse.
Une alerte déclenche une réévaluation sur le golden set.

## À retenir

- La qualité se joue à l'ingestion : un passage mal extrait ou mal découpé ne se
  rattrape pas plus loin.
- Un pipeline d'ingestion est **incrémental, complet et idempotent** : il ne recalcule
  que ce qui change, retire ce qui disparaît, et peut être relancé sans risque.
- Dans un flux d'événements, une version par document règle l'ordre et les rejeux ; une
  pierre tombale empêche les suppressions d'être annulées.
- Les données personnelles se masquent **avant** l'embedding : ce qui est indexé finit
  dans les prompts, les journaux et les réponses.

## Exercices

Le code de départ est celui du module 2 (`ingest.py`, `ask.py`, `commun.py`), plus un
flux d'événements de tickets dans `code/events/tickets.jsonl`. Les exercices du
niveau 3 transforment ce code en pipeline incrémental.

Ce module a son propre Qdrant (volume `module-03-…_qdrant-data`) sur le même port 6333
que le module 2 : arrêter celui du module 2 avant (`docker compose down` dans son
dossier).

```bash
cd Formations/module-03-ingestion-parsing-chunking
docker compose up -d qdrant
docker compose build                       # rapide : couches partagées avec le module 2
docker compose run --rm rag code/ingest.py
```

### Niveau 1 — Comprendre

**1.1** Pourquoi calculer un hash **par document** plutôt que comparer la date de
modification du fichier ?

<details><summary>Voir le corrigé</summary>

La date change sans que le contenu change : un `git clone`, une copie, un
`touch`, une restauration de sauvegarde… et tout serait revectorisé pour rien.
Inversement, un outil peut modifier un fichier en conservant sa date. Le hash dépend
**uniquement du contenu** : identique si et seulement si le texte est identique.

Pourquoi par document et pas par chunk : la décision « réécrire ou non » se prend au
niveau du document, car un document modifié peut gagner ou perdre des sections, et ses
chunks doivent rester cohérents entre eux (positions, nombre de sections). On met
aussi dans le hash les métadonnées (un changement de `allowed_groups` doit se propager
aux chunks) et la version du découpage.
</details>

**1.2** QCM — Un pipeline d'ingestion est **idempotent** si :

- **a)** il ne traite que les documents modifiés
- **b)** le relancer avec les mêmes sources produit le même index
- **c)** il supprime les documents retirés
- **d)** il ne plante jamais

<details><summary>Voir le corrigé</summary>

**b.** a) décrit l'ingestion **incrémentale**, c) une ingestion **complète** : trois
propriétés distinctes, toutes souhaitables. d) n'a rien à voir : c'est justement parce
qu'un job peut planter qu'on le veut idempotent, pour le relancer sans réfléchir.

Exemple : le module 2 est idempotent (identifiants déterministes) mais ni incrémental
(il revectorise tout) ni complet (il garde les runbooks supprimés).
</details>

**1.3** Pourquoi masquer les données personnelles **avant** le calcul des embeddings,
et pas seulement dans la réponse affichée ?

<details><summary>Voir le corrigé</summary>

Parce que tout ce qui est indexé circule ensuite :

- le **payload** stocke le texte : il est lisible par quiconque accède à Qdrant (tableau
  de bord, sauvegardes, snapshots) ;
- les passages retrouvés partent dans le **prompt**, donc chez le fournisseur du modèle,
  et dans les **journaux** et traces (module 16) ;
- le modèle peut **recopier** l'e-mail ou l'IBAN dans sa réponse ;
- même le **vecteur** seul n'est pas anodin : des attaques par inversion d'embedding
  reconstituent une partie du texte d'origine.

Masquer à la sortie ne protège que l'écran. Masquer à l'entrée protège toute la chaîne.
Le RGPD pousse dans le même sens : minimiser les données traitées.
</details>

**1.4** Vrai ou faux : « Pour mettre à jour un runbook modifié, il suffit de faire un
upsert de ses nouvelles sections. »

<details><summary>Voir le corrigé</summary>

**Faux** dès que le runbook perd une section ou en renomme une. Les nouvelles sections
écrasent les points de même identifiant, mais la section disparue garde son point, qui
continue d'être retrouvé et cité. Il faut **supprimer la différence** : les ids de
l'ancienne version moins les ids écrits. Seul cas où l'upsert suffit : même nombre de
sections, mêmes titres (les identifiants sont alors les mêmes).
</details>

**1.5** Un flux CDC livre, dans cet ordre : « ticket T, version 2, supprimé » puis
« ticket T, version 1, modifié » (événement en retard). Que faut-il faire du second, et
de quelle information a-t-on besoin pour le décider ?

<details><summary>Voir le corrigé</summary>

L'**ignorer** : sa version (1) est inférieure à la dernière version connue de T (2). Pour
le décider, il faut **se souvenir de la suppression** et de sa version. Si l'on se
contente de supprimer les points de T, il n'y a plus rien dans l'index pour dire que T
était en version 2 : l'événement en retard serait appliqué, et le ticket supprimé
reviendrait. C'est le rôle de la pierre tombale (exercice 3.6).
</details>

**1.6** Remettre dans l'ordre les étapes d'une ingestion incrémentale : supprimer les
points en trop · lire l'état de l'index · vectoriser les documents nouveaux ou
modifiés · calculer le hash des documents sources · comparer les hash · écrire les
nouveaux points.

<details><summary>Voir le corrigé</summary>

1. Calculer le hash des documents sources.
2. Lire l'état de l'index (doc_id, hash, ids des points).
3. Comparer les hash.
4. Vectoriser les documents nouveaux ou modifiés.
5. Écrire les nouveaux points.
6. Supprimer les points en trop.

1 et 2 sont interchangeables. 5 avant 6 : on écrit la nouvelle version **avant** de
retirer l'ancienne, pour que le document ne disparaisse jamais de l'index (section 4).
</details>

### Niveau 2 — Choisir

**2.1** Choisir une stratégie de chunking pour chaque source de la Banque Horizon, et
justifier en une phrase :

- **a)** Les runbooks Markdown (titres `##` réguliers).
- **b)** Des contrats PDF de 80 pages, articles numérotés, avec des renvois
  (« voir article 12 »).
- **c)** Les tickets ServiceNow : un titre, une description de 3 à 10 lignes, des
  commentaires.
- **d)** Les transcriptions des réunions de crise : 1 h de parole, sans titres.

<details><summary>Voir le corrigé</summary>

- **a) Par structure** (une section = un chunk), éventuellement avec parent-document :
  les titres découpent déjà le sens, et les sections tiennent dans 512 tokens.
- **b) Par structure** (un article = un chunk, recoupé avec chevauchement s'il est trop
  long), avec en métadonnées le numéro d'article pour suivre les renvois ; un
  chunking **contextuel** (« Contrat X, article 12, Résiliation ») aide les articles
  courts.
- **c) Un ticket = un chunk** : un ticket est court et forme un tout. Le découper
  séparerait le symptôme de la résolution.
- **d) Sémantique** ou taille fixe avec chevauchement : aucune structure exploitable, on
  coupe quand le sujet change, avec l'heure et les participants en métadonnées.

Dans tous les cas, on valide le choix par la mesure (recall@k sur le golden set), pas
par l'intuition.
</details>

**2.2** On revient à MiniLM (128 tokens maximum). Que se passe-t-il avec le découpage
actuel ? Que changer ?

<details><summary>Voir le corrigé</summary>

Les sections Diagnostic et Résolution (1 300 caractères en moyenne, soit 350 à 450
tokens) sont **tronquées** au tiers environ : la fin de la procédure, souvent la partie
utile (commandes, seuils d'escalade), n'entre pas dans le vecteur. La section est
retrouvée sur son début seulement.

Il faut un découpage **adapté à la fenêtre du modèle** : recouper les sections longues
en morceaux d'environ 100 tokens avec un chevauchement de 15 à 20 %, et donner au
modèle de génération la section entière (parent-document). Règle générale : la taille
maximale d'un chunk est fixée par le modèle d'embedding, pas par goût.
</details>

**2.3** L'export Confluence contient trois copies de la même page (« Procédure PRA »,
« Copie de Procédure PRA », « Procédure PRA (ancienne) »), dont la dernière diffère par
deux paragraphes. Quelle déduplication appliquer, et laquelle garder ?

<details><summary>Voir le corrigé</summary>

- Les deux premières, identiques au texte près : **déduplication exacte** (hash du texte
  normalisé : casse, espaces). On en garde une.
- La troisième diffère de deux paragraphes : le hash exact ne la voit pas. Il faut une
  **déduplication approchée** (MinHash / Jaccard sur des n-grammes, ou cosinus entre
  embeddings au-dessus de 0,95 par exemple).

Laquelle garder : la plus récente et la plus officielle (espace d'origine, date de
modification, statut « obsolète » dans le titre ou les métadonnées). Ici, « (ancienne) »
signale une page à **exclure**, pas seulement à dédupliquer : elle contient peut-être une
procédure périmée. On note les doublons dans les métadonnées (`duplicate_of`) pour
pouvoir expliquer pourquoi une page n'est pas retrouvée.
</details>

**2.4** Le taux de « Je n'ai pas cette information » passe de 5 % à 18 % en un mois,
sans changement de code. Quelles hypothèses de dérive examiner, et comment ?

<details><summary>Voir le corrigé</summary>

- **Dérive des questions** : un nouveau sujet (une nouvelle application, une migration)
  que les runbooks ne couvrent pas. On regroupe les questions refusées par thème ; si
  elles parlent toutes du même système, il manque des documents.
- **Dérive des documents** : une ingestion a cassé (parsing d'un nouveau format, PDF
  scannés sans OCR), des documents ont été retirés, ou un changement de modèle n'a pas
  été suivi d'un recalibrage du seuil. On compare le nombre de points, la longueur
  moyenne des chunks et la distance entre les centroïdes des embeddings avant et après.
- **Effet du seuil** : `MIN_SCORE` est-il toujours adapté ? On rejoue le golden set : si
  son score baisse aussi, c'est l'index ; s'il est stable, ce sont les questions qui ont
  changé.

L'alerte déclenche toujours la même action : rejouer le golden set (module 6).
</details>

### Niveau 3 — Construire le pipeline

**3.1** Mesurer la taille des sections **en tokens** e5, pour vérifier qu'aucune n'est
tronquée. Écrire `code/stats.py`, qui affiche le nombre minimal, médian et maximal de
tokens et liste les sections au-delà de 512.

<details><summary>Voir le corrigé</summary>

```python
"""Taille des sections en tokens du modèle d'embedding (troncature au-delà du maximum)."""

import statistics

from commun import embedder, load_passages

MAX_TOKENS = 512  # e5-large ; 128 pour MiniLM


def main() -> None:
    tokenizer = embedder().model.tokenizer   # le tokenizer exact du modèle
    tokenizer.no_truncation()   # fastembed le règle pour tronquer à 512 : on ne verrait rien
    tokenizer.no_padding()
    passages = load_passages()
    sizes = [(len(tokenizer.encode(f"passage: {p.text}").ids), p) for p in passages]
    counts = [n for n, _ in sizes]
    print(f"{len(counts)} sections : min {min(counts)}, médiane "
          f"{statistics.median(counts):.0f}, max {max(counts)} tokens")
    for n, p in sorted(sizes, key=lambda s: s[0], reverse=True)[:5]:
        print(f"  {n:>4}  {p.source} — {p.section}")
    over = [p for n, p in sizes if n > MAX_TOKENS]
    print(f"{len(over)} section(s) au-delà de {MAX_TOKENS} tokens (tronquées)")


if __name__ == "__main__":
    main()
```

On compte avec **le tokenizer du modèle**, pas avec une règle « 1 token ≈ 4
caractères » : chaque modèle découpe différemment, et le français, les commandes
(`kubectl rollout undo`) et les identifiants coûtent plus de tokens que l'anglais
courant. On compte aussi le préfixe `passage: ` : il fait partie de ce que lit le modèle.

**Piège** : fastembed configure son tokenizer pour **tronquer** à 512 tokens (c'est ce
qui se passe à l'embedding). Sans `no_truncation()`, aucune section ne dépasse jamais
512, et le script conclut à tort que tout va bien. `embedder().model.tokenizer` est un
attribut interne de fastembed : pratique en formation, mais il peut changer d'une
version à l'autre.

Résultat mesuré (fastembed, `multilingual-e5-large`) :

```
300 sections : min 77, médiane 180, max 609 tokens
   609  RB-010.md — Diagnostic
   582  RB-040.md — Résolution
   561  RB-037.md — Diagnostic
   557  RB-045.md — Résolution
   552  RB-003.md — Résolution
13 section(s) au-delà de 512 tokens (tronquées)
```

| Section | Moyenne | Max | Au-delà de 128 (MiniLM) |
| --- | --- | --- | --- |
| Diagnostic | 426 | 609 | 50 / 50 |
| Résolution | 407 | 582 | 50 / 50 |
| Contexte | 202 | 271 | 50 / 50 |
| Escalade | 168 | 255 | 50 / 50 |
| Symptômes | 130 | 158 | 30 / 50 |
| Références | 111 | 144 | 6 / 50 |

Ce qu'on en tire :

- **13 sections sont tronquées par e5-large**, toutes des Diagnostic ou des Résolution :
  leurs dernières étapes (souvent la validation ou l'escalade) ne comptent pas dans le
  vecteur. Une question qui porte sur cette fin de procédure peut rater sa section.
- **MiniLM tronque 236 sections sur 300** : il ne voit que le début de presque toutes,
  ce qui éclaire après coup les échecs du module 1.
- Environ **2,9 caractères par token** (1 755 caractères pour 609 tokens) : la règle
  « 1 token ≈ 4 caractères », valable pour l'anglais, sous-estime d'un tiers.

Remède : recouper les sections de plus de ~450 tokens, de préférence entre deux étapes
numérotées plutôt qu'au milieu d'une phrase, avec un peu de chevauchement, et changer
`CHUNKER_VERSION` pour forcer la réindexation (exercice 3.2). Le parent-document
(exercice 3.4) rend ce découpage indolore pour la génération : le modèle reçoit quand
même la section entière.
</details>

**3.2** Rendre `ingest.py` **incrémental et complet** : ne vectoriser que les runbooks
nouveaux ou modifiés, supprimer les points des runbooks retirés et des sections
disparues, et afficher un bilan (ajoutés, modifiés, inchangés, supprimés).

<details><summary>Voir le corrigé</summary>

Le corrigé complet, qui inclut aussi le masquage (3.5) et la déduplication (3.7), est
plus bas, à l'exercice 3.7. Voici les quatre pièces propres à cet exercice.

**Hash d'un document**, sur ses sections, ses métadonnées et la version du découpage :

```python
CHUNKER_VERSION = "sections-h2-v1"   # à changer quand le découpage change
SOURCE_SYSTEM = "runbooks"           # ce pipeline ne gère que ses propres points


def content_hash(passages) -> str:
    h = hashlib.sha256(CHUNKER_VERSION.encode())
    h.update(json.dumps(passages[0].metadata, sort_keys=True, default=str).encode())
    for p in passages:
        h.update(p.text.encode())
    return h.hexdigest()
```

**État de l'index**, en parcourant la collection (`scroll`) sans les vecteurs, et
seulement les points de ce pipeline :

```python
def indexed_state(client, collection) -> dict[str, dict]:
    state = {}
    if not client.collection_exists(collection):
        return state
    mine = models.Filter(must=[models.FieldCondition(
        key="source_system", match=models.MatchValue(value=SOURCE_SYSTEM))])
    offset = None
    while True:
        points, offset = client.scroll(collection, scroll_filter=mine, limit=256,
                                       offset=offset, with_vectors=False,
                                       with_payload=["doc_id", "content_hash"])
        for pt in points:
            entry = state.setdefault(pt.payload["doc_id"],
                                     {"hash": pt.payload.get("content_hash"), "ids": set()})
            entry["ids"].add(str(pt.id))
        if offset is None:
            return state
```

**Comparaison** : chaque runbook est inchangé (même hash), à écrire (hash différent ou
absent), ou retiré (dans l'index seulement).

**Écrire puis supprimer la différence** : après l'upsert, les ids de l'ancienne
version qui n'ont pas été réécrits sont des sections disparues.

```python
written = {str(pt.id) for pt in points}
for doc_id in to_write:
    stale_ids |= state.get(doc_id, {}).get("ids", set()) - written
for doc_id in removed:
    stale_ids |= state[doc_id]["ids"]
client.delete(collection, points_selector=models.PointIdsList(points=list(stale_ids)))
```

Le payload gagne `content_hash`, `chunker_version`, `embedding_model`, `source_system`
et `position` (rang de la section, utile à l'exercice 3.4).

Point clé : si rien n'a changé, la liste à vectoriser est vide et `embed_passages`
n'est **jamais appelé**, donc le modèle n'est même pas chargé. Sur une machine où
e5-large met plusieurs minutes à se charger, la relance passe de plusieurs minutes à
quelques secondes.
</details>

**3.3** Vérifier les critères du Lab 2 sur les runbooks, en notant le bilan affiché à
chaque étape :

1. lancer `ingest.py` deux fois de suite ;
2. modifier une phrase de `RB-013.md`, relancer ;
3. déplacer `RB-035.md` hors de `docs/`, relancer ;
4. supprimer la section `## Références` de `RB-001.md`, relancer.

Remettre ensuite les fichiers en place (recopier `code/docs/` depuis le
module 2) et relancer : que dit le bilan ?

<details><summary>Voir le corrigé</summary>

Bilans attendus avec le corrigé de l'exercice 3.7 :

| Étape | Bilan | Points dans la collection |
| --- | --- | --- |
| 1ʳᵉ ingestion | ajoutés 50 · points écrits 300 | 300 |
| 2ᵉ ingestion | inchangés 50 · points écrits 0 (modèle non chargé) | 300 |
| RB-013 modifié | modifiés 1 · inchangés 49 · points écrits 6 | 300 |
| RB-035 retiré | inchangés 49 · supprimés 1 · points retirés 6 | 294 |
| Références de RB-001 supprimée | modifiés 1 · points écrits 5 · points retirés 1 | 293 |
| Fichiers remis en place | ajoutés 1 (RB-035) · modifiés 2 (RB-001, RB-013) · points écrits 18 | 300 |

Les critères du Lab 2 sont atteints pour les runbooks : une page modifiée remplace
l'ancienne (étape 2), un document ou une section supprimés disparaissent (étapes 3 et 4), relancer ne crée aucun
doublon (étape 1). Le cas des tickets est traité à l'exercice 3.6.

Remarque sur l'étape 2 : modifier **une** phrase revectorise les 6 sections du runbook,
car le hash est calculé par document. Un hash par section éviterait 5 calculs sur 6, au
prix d'un code plus complexe ; à l'échelle de 50 runbooks, la simplicité l'emporte.
</details>

**3.4** Ajouter à `ask.py` une option `--parent` : la recherche se fait toujours par
section, mais le modèle reçoit **toutes** les sections des runbooks retrouvés (au plus
deux), dans l'ordre du document. Comparer avec et sans l'option sur « Que signifie le
code HZ-SEPA-404 et que faire ? » (k=3).

<details><summary>Voir le corrigé</summary>

```python
from qdrant_client import models


def expand_to_parents(hits: list, max_docs: int = 2) -> list:
    """Remplace les passages trouvés par toutes les sections de leurs runbooks
    (au plus max_docs, par ordre de meilleur score), dans l'ordre du document."""
    doc_ids = list(dict.fromkeys(h.payload["doc_id"] for h in hits))[:max_docs]
    parents = []
    for doc_id in doc_ids:
        records, _ = qdrant().scroll(
            ALIAS, limit=100, with_payload=True, with_vectors=False,
            scroll_filter=models.Filter(must=[models.FieldCondition(
                key="doc_id", match=models.MatchValue(value=doc_id))]))
        parents += sorted(records, key=lambda r: r.payload.get("position", 0))
    return parents
```

Dans `main()`, une option `--parent`, et **après** le contrôle du seuil (qui se fait sur
les scores des sections, les seuls qui existent) :

```python
    if args.parent:
        hits = expand_to_parents(hits)
        print(f"Contexte élargi : {len(hits)} sections de "
              f"{len({h.payload['doc_id'] for h in hits})} runbook(s)\n")
```

`build_prompt` n'a pas besoin de changer : les `Record` renvoyés par `scroll` ont un
`payload` comme les résultats de recherche. `dict.fromkeys` dédoublonne en gardant
l'ordre : le runbook le mieux classé passe en premier.

Résultat attendu : sans `--parent`, la section Résolution peut manquer (constat du
module 1) ; avec, le modèle reçoit les 6 sections de RB-005 et cite le job
`sepa-dispatch-retry`. Le prix : un prompt plus long (≈ 12 sections au lieu de 3), donc
plus de tokens payés et un risque de diluer l'attention du modèle. C'est le compromis
précision / contexte du tableau de la section 2.

Le tri par `position` suppose l'ingestion de l'exercice 3.2 : les points écrits par
le module 2 n'ont pas ce champ (relancer avec `--recreate` si besoin).
</details>

**3.5** Écrire `code/pii.py`, avec une fonction `mask_pii(text)` qui remplace les e-mails,
les IBAN et les numéros de téléphone français par `[EMAIL]`, `[IBAN]`, `[TEL]`, et
renvoie le nombre de remplacements par type. L'appeler dans `ingest.py` **avant** la
vectorisation. Tester avec un runbook `RB-051.md` contenant
`jean.dupont@horizon-banque.fr`, `06 12 34 56 78`, `+33 1 45 67 89 10` et
`FR76 3000 6000 0112 3456 7890 189`, sans casser le digest
`registry.horizon.local/app@sha256:abc` ni le seuil « 1 000 virements ».

<details><summary>Voir le corrigé</summary>

```python
"""Masquage des données personnelles AVANT le calcul des embeddings."""

import re

PATTERNS = {
    "EMAIL": re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[a-z]{2,}\b", re.IGNORECASE),
    # 2 lettres pays + 2 chiffres de contrôle + 11 à 30 caractères, par groupes de 4
    "IBAN": re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"),
    # 0X XX XX XX XX ou +33 X XX XX XX XX, séparateurs espace, point ou tiret
    "TEL": re.compile(r"(?<![\w+])(?:\+33 ?|0)[1-9](?:[ .-]?\d{2}){4}(?!\d)"),
}


def mask_pii(text: str) -> tuple[str, dict[str, int]]:
    counts = {}
    for label, pattern in PATTERNS.items():
        text, n = pattern.subn(f"[{label}]", text)
        if n:
            counts[label] = n
    return text, counts
```

Dans `ingest.py`, le texte masqué sert **à la fois** au vecteur et au payload ; le
bilan affiche les compteurs, jamais les valeurs :

```python
text, counts = mask_pii(p.text)       # avant embed_passages et avant le payload
```

Points de vigilance :

- **Le digest** `app@sha256:abc` ne correspond pas : l'e-mail exige un domaine avec un
  point et une extension alphabétique (`sha256:abc` n'en a pas).
- **Les nombres du métier** (« 1 000 virements », « 15h30 », un port 4318, un numéro
  `INC0041207`) ne doivent pas être pris pour des téléphones : d'où les ancres
  `(?<![\w+])` et `(?!\d)` et la structure stricte en paires de chiffres. À vérifier
  sur tout le corpus : relancer l'ingestion ne doit afficher **aucun** masquage pour les
  50 runbooks d'origine.
- **Les noms** (« Jean Dupont ») ne sont pas détectés : il faut une reconnaissance
  d'entités (Presidio, spaCy). Les expressions régulières couvrent les formats stables,
  pas les noms propres.
- **L'ordre** compte : l'IBAN est cherché avant le téléphone, sinon une suite de
  chiffres de l'IBAN pourrait être prise pour un numéro.

Contrôle : parcourir la collection et vérifier qu'aucun payload ne contient `@` (hors
digest) ni `FR76`. C'est le critère « aucun e-mail ni IBAN dans l'index » du Lab 2.
</details>

**3.6** Écrire `code/cdc.py`, qui applique le flux `code/events/tickets.jsonl` à l'index :
un ticket = un point, création et modification = upsert, suppression = suppression des
points du ticket. Le flux contient exprès un rejeu (#6), une version en retard (#7) et
une modification arrivée après la suppression du ticket (#8). Lancer le script deux
fois : que doit-il se passer ?

<details><summary>Voir le corrigé</summary>

```python
"""CDC simulé : applique un flux d'événements de tickets à l'index, dans l'ordre,
sans doublon et sans résurrection.

    uv run python code/cdc.py code/events/tickets.jsonl
"""

import argparse
import json
import uuid
from pathlib import Path

from qdrant_client import models

from commun import NAMESPACE, collection_name, embed_passages, qdrant
from pii import mask_pii

STATE_FILE = Path(__file__).parent / "state" / "cdc_versions.json"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("events", type=Path)
    args = parser.parse_args()

    client, collection = qdrant(), collection_name()
    versions = json.loads(STATE_FILE.read_text()) if STATE_FILE.exists() else {}
    events = [json.loads(line) for line in args.events.read_text(encoding="utf-8").splitlines()
              if line.strip()]

    for ev in sorted(events, key=lambda e: e["seq"]):
        tid, version = ev["ticket_id"], ev["version"]
        if version <= versions.get(tid, 0):
            print(f"#{ev['seq']} {ev['op']:<6} {tid} v{version} : ignoré "
                  f"(déjà en v{versions[tid]})")
            continue
        if ev["op"] == "delete":
            client.delete(collection, wait=True, points_selector=models.FilterSelector(
                filter=models.Filter(must=[models.FieldCondition(
                    key="doc_id", match=models.MatchValue(value=tid))])))
        else:
            text, counts = mask_pii(f"{tid} — {ev['title']}\n\n{ev['text']}")
            [vector] = embed_passages([text])
            client.upsert(collection, wait=True, points=[models.PointStruct(
                id=str(uuid.uuid5(NAMESPACE, tid)),   # un ticket = un point, toujours le même
                vector=vector,
                payload={"source": f"servicenow:{tid}", "section": ev["title"], "text": text,
                         "doc_id": tid, "source_system": "servicenow",
                         "version": version, "service": ev["service"],
                         "classification": "interne",
                         "allowed_groups": ev["allowed_groups"]},
            )])
        versions[tid] = version   # suppressions comprises : c'est la pierre tombale
        n = sum(counts.values()) if ev["op"] != "delete" else 0
        masked = f" ({n} PII masquée{'s' if n > 1 else ''})" if n else ""
        print(f"#{ev['seq']} {ev['op']:<6} {tid} v{version} : appliqué{masked}")

    STATE_FILE.parent.mkdir(exist_ok=True)
    STATE_FILE.write_text(json.dumps(versions, indent=2))
    print(f"La collection contient {client.count(collection).count} points")


if __name__ == "__main__":
    main()
```

Premier passage, attendu :

| Événement | Résultat | Pourquoi |
| --- | --- | --- |
| #1 INC0041207 v1 | appliqué (2 PII masquées) | e-mail et téléphone |
| #2 INC0041188 v1 | appliqué (1 PII masquée) | IBAN |
| #3 INC0041207 v2 | appliqué (2 PII masquées) | nouvelle version : le point est **écrasé** |
| #4 INC0041150 v1 | appliqué (1 PII masquée) | téléphone +33 |
| #5 INC0041150 v2 delete | appliqué | le point disparaît, la v2 est mémorisée |
| #6 INC0041188 v1 | ignoré (déjà en v1) | **rejeu** |
| #7 INC0041207 v1 | ignoré (déjà en v2) | **en retard** |
| #8 INC0041150 v1 | ignoré (déjà en v2) | **pas de résurrection** : la pierre tombale le bloque |

La collection compte 300 + 2 = 302 points (INC0041207 en v2, INC0041188). Le second
passage ignore les 8 événements : le script est idempotent.

Points de conception :

- La version, comparée **à la dernière version connue**, règle à la fois l'ordre et les
  rejeux. Sans la version mémorisée de la suppression, l'événement #8 ressusciterait
  un ticket supprimé.
- `source_system: servicenow` : l'ingestion des runbooks (exercice 3.2) ne lit que ses
  propres points, elle ne supprimera pas les tickets. Relancer `ingest.py` après
  `cdc.py` doit afficher « inchangés 50 » et garder 302 points.
- **Limite** : l'état des versions vit dans un fichier, l'index dans Qdrant. Si l'on
  recrée la collection (`--recreate`) sans effacer `code/state/`, les tickets ne
  reviennent jamais (toutes leurs versions semblent déjà appliquées). En production,
  l'état vit **avec** l'index, ou dans la même base que la position de lecture du flux
  (offset Kafka), et on le sauvegarde ensemble.
- Le numéro du ticket est mis au début du texte vectorisé : une question qui cite
  `INC0041207` a plus de chances de le retrouver (la recherche hybride du module 4 fera
  mieux).
</details>

**3.7** Déduplication exacte : copier `RB-013.md` en `RB-099.md` en changeant seulement
`id: RB-013` en `id: RB-099`. Modifier `ingest.py` pour détecter qu'un runbook a le même
contenu qu'un autre, l'ignorer et le signaler dans le bilan.

<details><summary>Voir le corrigé</summary>

Une empreinte du **texte seul, normalisé** (sans l'en-tête YAML, en minuscules, espaces
réduits), distincte du `content_hash` :

```python
def normalized_hash(passages) -> str:
    text = " ".join(p.text for p in passages).lower()
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()
```

Dans la comparaison, le premier document rencontré (ordre alphabétique) est la version
canonique, les suivants sont des doublons ; un doublon déjà indexé est retiré :

```python
for doc_id, passages in docs.items():
    norm = normalized_hash(passages)
    if norm in seen_texts:
        duplicates[doc_id] = seen_texts[norm]
        continue
    seen_texts[norm] = doc_id
    ...
removed = [d for d in state if d not in docs or d in duplicates]
```

Bilan attendu : « doublons ignorés 1 », puis « doublon : RB-099 a le même contenu que
RB-013 ». Le nombre de points ne change pas.

Pourquoi un second hash : `content_hash` inclut les métadonnées (l'`id` diffère), il ne
peut pas voir le doublon. Limites : une virgule de différence suffit à rater le doublon
(il faudrait MinHash ou une similarité d'embeddings, exercice 2.3), et « le premier par
ordre alphabétique » est une règle arbitraire. En production, on choisit la version
canonique sur la date ou la source officielle.

Corrigé complet de `ingest.py` (exercices 3.2, 3.5 et 3.7 réunis) :

```python
"""Phase d'INGESTION INCRÉMENTALE : seuls les runbooks ajoutés, modifiés ou supprimés
sont traités ; relancer le script sans changement ne recalcule rien.

    uv run python code/ingest.py              # synchronise l'index avec code/docs/
    uv run python code/ingest.py --recreate   # repart d'une collection vide
"""

import argparse
import hashlib
import json
import re
import time
from collections import defaultdict

from qdrant_client import models

from commun import (ALIAS, EMBEDDING_MODEL, collection_name, embed_passages, load_passages,
                    point_id, qdrant)
from pii import mask_pii

# À changer dès que le découpage change : tous les hash changent, tout est réindexé.
CHUNKER_VERSION = "sections-h2-v1"
# Ce pipeline ne gère que ses propres points (d'autres sources écrivent dans la collection).
SOURCE_SYSTEM = "runbooks"


def doc_id_of(p) -> str:
    return p.metadata.get("id", p.source.removesuffix(".md"))


def content_hash(passages) -> str:
    """Empreinte d'un document : son texte découpé, ses métadonnées et la version du
    découpage. Un seul caractère modifié change le hash."""
    h = hashlib.sha256(CHUNKER_VERSION.encode())
    h.update(json.dumps(passages[0].metadata, sort_keys=True, default=str).encode())
    for p in passages:
        h.update(p.text.encode())
    return h.hexdigest()


def normalized_hash(passages) -> str:
    """Empreinte du texte seul, normalisé (casse, espaces) : deux documents de même
    contenu ont la même, quels que soient leur nom et leur en-tête."""
    text = " ".join(p.text for p in passages).lower()
    return hashlib.sha256(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()


def indexed_state(client, collection) -> dict[str, dict]:
    """Ce que ce pipeline a déjà écrit dans l'index : doc_id -> {hash, ids des points}.
    Seuls les points de SOURCE_SYSTEM sont lus : les tickets du CDC ne sont pas à nous."""
    state: dict[str, dict] = {}
    if not client.collection_exists(collection):
        return state
    mine = models.Filter(must=[models.FieldCondition(
        key="source_system", match=models.MatchValue(value=SOURCE_SYSTEM))])
    offset = None
    while True:
        points, offset = client.scroll(collection, scroll_filter=mine, limit=256, offset=offset,
                                       with_payload=["doc_id", "content_hash"],
                                       with_vectors=False)
        for pt in points:
            entry = state.setdefault(pt.payload["doc_id"],
                                     {"hash": pt.payload.get("content_hash"), "ids": set()})
            entry["ids"].add(str(pt.id))
        if offset is None:
            return state


def main() -> None:
    parser = argparse.ArgumentParser(description="Ingestion incrémentale des runbooks")
    parser.add_argument("--recreate", action="store_true",
                        help="supprimer la collection avant de la reconstruire")
    args = parser.parse_args()

    client = qdrant()
    collection = collection_name()
    if args.recreate and client.collection_exists(collection):
        client.delete_collection(collection)
        print(f"Collection supprimée : {collection}")

    # 1. Les documents sources, regroupés par runbook
    docs = defaultdict(list)
    for p in load_passages():
        docs[doc_id_of(p)].append(p)

    # 2. Ce que contient l'index
    state = indexed_state(client, collection)

    # 3. Comparer : à écrire (ajouté ou modifié), inchangé, doublon
    to_write, unchanged, duplicates, seen_texts = {}, [], {}, {}
    for doc_id, passages in docs.items():
        norm = normalized_hash(passages)
        if norm in seen_texts:
            duplicates[doc_id] = seen_texts[norm]
            continue
        seen_texts[norm] = doc_id
        h = content_hash(passages)
        if state.get(doc_id, {}).get("hash") == h:
            unchanged.append(doc_id)
        else:
            to_write[doc_id] = (h, passages)
    removed = [d for d in state if d not in docs or d in duplicates]

    # 4. Masquer les données personnelles, puis vectoriser seulement ce qui change
    #    (si rien ne change, le modèle n'est même pas chargé)
    batch, pii_total = [], defaultdict(int)
    for doc_id, (h, passages) in to_write.items():
        for position, p in enumerate(passages):
            text, counts = mask_pii(p.text)
            for label, n in counts.items():
                pii_total[label] += n
            batch.append((doc_id, h, position, p, text))

    stale_ids = set()
    if batch:
        t0 = time.perf_counter()
        print(f"Vectorisation de {len(batch)} passages ({EMBEDDING_MODEL})…", flush=True)
        vectors = embed_passages([text for *_, text in batch])
        print(f"… en {time.perf_counter() - t0:.0f} s")
        if not client.collection_exists(collection):
            client.create_collection(collection, vectors_config=models.VectorParams(
                size=len(vectors[0]), distance=models.Distance.COSINE))
            print(f"Collection créée : {collection} ({len(vectors[0])} dimensions)")
        points = [
            models.PointStruct(
                id=point_id(p),
                vector=vec,
                payload={
                    "source": p.source,
                    "section": p.section,
                    "text": text,
                    "position": position,          # ordre des sections (parent-document)
                    "doc_id": doc_id,
                    "source_system": SOURCE_SYSTEM,
                    "service": p.metadata.get("service"),
                    "classification": p.metadata.get("classification", "interne"),
                    "allowed_groups": p.metadata.get("allowed_groups", []),
                    # Traçabilité : avec quoi ce point a été calculé
                    "content_hash": h,
                    "chunker_version": CHUNKER_VERSION,
                    "embedding_model": EMBEDDING_MODEL,
                },
            )
            for (doc_id, h, position, p, text), vec in zip(batch, vectors, strict=True)
        ]
        client.upsert(collection, points=points, wait=True)
        # Un document modifié peut avoir perdu des sections : supprimer celles qui restent
        written = {str(pt.id) for pt in points}
        for doc_id in to_write:
            stale_ids |= state.get(doc_id, {}).get("ids", set()) - written

    # 5. Supprimer les documents retirés (et les doublons) et les sections disparues
    for doc_id in removed:
        stale_ids |= state[doc_id]["ids"]
    if stale_ids:
        client.delete(collection, points_selector=models.PointIdsList(points=list(stale_ids)),
                      wait=True)

    added = [d for d in to_write if d not in state]
    print(f"ajoutés {len(added)} · modifiés {len(to_write) - len(added)} · "
          f"inchangés {len(unchanged)} · supprimés {len(removed)} · "
          f"doublons ignorés {len(duplicates)} · points écrits {len(batch)} · "
          f"points retirés {len(stale_ids)}")
    for dup, original in duplicates.items():
        print(f"  doublon : {dup} a le même contenu que {original}")
    if pii_total:
        print("  données personnelles masquées : "
              + ", ".join(f"{n} {label}" for label, n in sorted(pii_total.items())))
    if client.collection_exists(collection):
        print(f"La collection contient {client.count(collection).count} points")

        # 6. Alias : ne basculer que s'il ne pointe pas déjà sur cette collection
        aliases = {a.alias_name: a.collection_name for a in client.get_aliases().aliases}
        if aliases.get(ALIAS) != collection:
            ops = []
            if ALIAS in aliases:
                ops.append(models.DeleteAliasOperation(
                    delete_alias=models.DeleteAlias(alias_name=ALIAS)))
            ops.append(models.CreateAliasOperation(create_alias=models.CreateAlias(
                collection_name=collection, alias_name=ALIAS)))
            client.update_collection_aliases(change_aliases_operations=ops)
            print(f"Alias « {ALIAS} » -> {collection}")


if __name__ == "__main__":
    main()
```
</details>
