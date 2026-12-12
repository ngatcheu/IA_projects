# Cours 9 — Industrialisation sur Kubernetes : API, bascule bleu-vert, observabilité

Durée : 3 h · Livrable : déploiement GitOps (`deploy/`) · Pratique : **Lab 10** (partie RAG)

## Objectifs de la leçon

À la fin de cette leçon, vous saurez :

- découper un RAG en composants déployables (API sans état, base vectorielle, ingestion, bascule) et choisir l'objet Kubernetes de chacun ;
- exposer le RAG derrière une API qui tire l'identité d'un jeton, se déclare prête au bon moment et se mesure (métriques, traces, identifiant de corrélation) ;
- changer de version d'index sans interruption : construire à côté, vérifier la couverture, évaluer, basculer l'alias, revenir en arrière ;
- décrire le déploiement dans Git (Kustomize, Flux) avec les protections d'exploitation : non-root, NetworkPolicies, secrets hors de Git.

Jusqu'ici, le RAG était un script qu'on lance à la main. En production, c'est un service :
plusieurs utilisateurs en même temps, des mises à jour sans coupure, un incident à
diagnostiquer à 3 h du matin. Ce module répond à trois questions, mesurées sans appel payant :

1. **Comment servir le RAG ?** Une API, des sondes, des métriques, des traces.
2. **Comment changer l'index sans risque ?** La bascule bleu-vert, et son retour arrière.
3. **Comment le décrire pour qu'il soit reproductible ?** Des manifests dans Git, appliqués par Flux.

| | Modules 1 à 8 | Module 9 |
| --- | --- | --- |
| Accès | `ask.py` en ligne de commande | API HTTP, jeton dans l'en-tête `Authorization` |
| Index | reconstruit en place | nouvelle version à côté, évaluée, puis alias déplacé |
| Exploitation | lire la sortie du script | sondes, métriques Prometheus, traces OpenTelemetry |
| Déploiement | `docker compose run` | manifests Kubernetes dans Git, Flux |

## 1. Les composants, et l'objet Kubernetes de chacun

| Composant | Rôle | Objet | Pourquoi cet objet |
| --- | --- | --- | --- |
| API RAG (`api.py`) | identité, recherche, prompt, citations | Deployment + Service + HPA + PDB | sans état : n'importe quel pod peut répondre, on en ajoute ou on en retire |
| Qdrant | vecteurs, payloads, droits | StatefulSet + volume persistant | l'état est sur disque : identité et volume stables |
| Ingestion (`ingest.py`) | synchroniser l'index avec les runbooks | CronJob | une tâche qui se termine, chaque nuit ; incrémentale, donc rejouable |
| Bascule (`bascule.py`) | nouvelle version d'index | Job ponctuel | une action, pas un état : on ne la réapplique pas en boucle |
| Configuration | mode de recherche, seuils, modèle | ConfigMap (dans Git) | relue après un incident « qualité en baisse après un déploiement » |
| Secrets | `JETON_SECRET`, `ANTHROPIC_API_KEY` | Secret (hors de Git) | un secret commité est un secret publié |

Une seule image sert à tout : l'API, l'ingestion et la bascule ne diffèrent que par la
commande. La même version du code calcule donc les vecteurs à l'ingestion et ceux des
questions. Deux images construites séparément pourraient embarquer deux modèles
différents, et la recherche se dégraderait sans aucune erreur.

## 2. L'API

### 2.1 L'identité vient du jeton

```text
POST /recherche   Authorization: Bearer <jeton>   {"question": "...", "k": 5, "contexte": "voisins"}
```

L'API vérifie le jeton signé (module 8) et en tire les groupes. Sans jeton valide, elle
répond 401. Un compte sans groupe reçoit 403. Le corps de la requête ne contient aucun
champ d'identité : un client ne peut pas se déclarer membre des RH. Le filtre de droits
reste dans la requête Qdrant, comme au module 8.

Les entrées sont bornées (`question` de 3 à 2 000 caractères, `k ≤ 10`, `contexte` parmi
4 valeurs). Toute autre valeur reçoit 422. Le contexte reste borné, et avec lui le coût et
la latence.

Mesuré par l'API : pour « quelle est la prime d'astreinte ? », alice (infra) reçoit des
runbooks, bruno (RH) reçoit RH-001 et RH-002, eve reçoit 403 et une requête sans jeton
reçoit 401.

**Fail closed** : sans `JETON_SECRET`, l'API refuse de démarrer. Avec le secret de lab par
défaut, n'importe qui pourrait forger un jeton.

### 2.2 Vivant, prêt : deux sondes différentes

| Sonde | Route | Question posée | Si elle échoue |
| --- | --- | --- | --- |
| liveness | `/sante` | le processus répond-il ? | Kubernetes **redémarre** le pod |
| readiness | `/pret` | puis-je recevoir du trafic ? (modèles chauds, index servi non vide) | le pod est **retiré du Service**, sans redémarrage |
| startup | `/sante` | a-t-il fini de démarrer ? | laisse 5 min avant la liveness |

Qdrant indisponible doit faire échouer `/pret`, pas `/sante`. Redémarrer l'API ne répare
pas Qdrant, et des redémarrages en boucle aggraveraient l'incident.

**Mesure : charger les modèles ne suffit pas.** La première version chargeait e5-large au
démarrage puis se déclarait prête. Pourtant, la première recherche prenait **13,6 s**,
contre 0,9 s pour la suivante : ONNX Runtime prépare ses calculs à la première inférence.
Le démarrage fait maintenant une inférence d'échauffement avant `/pret`. Le pod met 34 s à
devenir prêt, puis répond aussitôt vite.

### 2.3 Latence mesurée

`charge.py` envoie les 50 questions du golden set à `/recherche` (gratuit), comme un client :

```text
50 requêtes réussies, 0 en erreur (alice)
latence p50 1403 ms · p95 2450 ms · max 3149 ms
```

Sur CPU, l'essentiel de ce temps est l'encodage de la question par e5-large. Le p95 se
surveille, pas la moyenne : c'est la latence que subit l'ingénieur d'astreinte une fois sur
vingt.

## 3. Observabilité : retrouver une réponse à partir d'une plainte

« L'assistant m'a donné une mauvaise procédure à 3 h 12. » Pour diagnostiquer, il faut
retrouver **quels passages** il a lus, en **combien de temps**, et **avec quel index**.

### 3.1 L'identifiant de corrélation

Chaque réponse porte un en-tête `X-Request-ID`. L'API le reprend de la requête ou le crée.
On le retrouve à trois endroits : la réponse JSON, le journal et la trace.

```json
{"rid": "demo-bruno", "route": "/recherche", "statut": 200, "duree_ms": 926, "utilisateur": "bruno"}
```

Le journal contient qui, quoi et combien de temps, **jamais le texte de la question**,
qui peut contenir des données personnelles. Un `X-Request-ID` qui ne respecte pas
`[A-Za-z0-9._-]{1,64}` est remplacé. Recopié tel quel, il pourrait injecter de fausses
lignes dans le journal (par exemple `x", "utilisateur": "admin`).

### 3.2 Une trace, un span par étape

Si `OTEL_EXPORTER_OTLP_ENDPOINT` est renseigné, les traces partent en OTLP **HTTP**
(port 4318). Mesuré avec un collecteur, pour une question :

```text
POST /recherche            request.id = inc-demo-002
 ├─ recherche   1,02 s     rag.mode = hybride, rag.confiance = 0,88
 └─ contexte    0,38 s     rag.strategie = voisins, rag.passages = [6 identifiants]
```

Le span `contexte` montre que les voisins (ADR 0002) coûtent **27 %** de la latence.
Cette information était invisible tant que la mesure portait seulement sur le temps
total. Les identifiants des passages servis permettent de rejouer exactement ce que le
modèle a lu.

### 3.3 Les métriques

`/metrics` (Prometheus) expose `rag_requetes_total` (route, statut) et `rag_latence_secondes`
(route, étape). Le module ajoute trois métriques de **dérive** :

- `rag_confiance_recherche` : si le meilleur cosinus baisse, les questions sortent du corpus ou l'index s'est dégradé ;
- `rag_refus_total{cause}` : hausse des « je n'ai pas l'information », par le filtre (`hors_sujet`) ou par le modèle ;
- `rag_alertes_sortie_total` : réponses signalées par le contrôle de sortie (module 8).

Un taux de 401 / 403 qui monte d'un coup est aussi un signal de sécurité.

## 4. Changer d'index sans risque : la bascule bleu-vert

Embedding, découpage et index forment un tout. Changer l'un, c'est construire un nouvel
index. On ne le reconstruit pas en place : pendant 18 minutes, la moitié des runbooks
manquerait.

```text
             alias « runbooks »
                    │
       ┌────────────┴────────────┐
       ▼ (bleu, servie)          ▼ (vert, candidate)
 ..._hybride   326 points    ..._hybride_v2
```

### 4.1 Les étapes

1. **Construire à côté** : `INDEX_VERSION=v2 ingest.py --sans-alias`. Les vecteurs denses
   sont repris de la collection servie quand le contenu n'a pas changé : mesuré, la v2 est
   construite en **18 s** (322 vecteurs repris) au lieu de 18 min.
2. **Reprendre les autres sources** : `ingest.py` ne connaît que les runbooks. Les tickets
   du CDC sont recopiés de la collection servie, vecteurs compris (même modèle).
3. **Vérifier la couverture** : aucun document servi ne doit manquer dans la candidate.
4. **Évaluer** : le golden set (recherche seule, gratuit) sur la candidate (`RAG_INDEX=<v2>`),
   avec les seuils du module 6 et la référence du module 8.
5. **Basculer** : l'alias est déplacé en une seule opération atomique. Aucune requête ne
   voit un alias absent. L'API suit l'alias **sans redémarrer** (mesuré : `/pret` passe de
   la v1 à la v2).
6. **Garder la v1** : le retour arrière est un simple déplacement d'alias.

```bash
python code/bascule.py runbooks_emb-multilingual-e5-large_hybride_v2
python code/bascule.py --retour     # mesuré : 0,14 s
```

### 4.2 Ce que le golden set ne voit pas

Première mesure : la v2, construite par `ingest.py` seul, avait 322 points contre 326. Les
4 tickets du CDC manquaient, dont le ticket piégé du module 8. Pourtant, elle tenait
**tous** les seuils, avec des métriques identiques à la v1. Le golden set ne pose aucune
question sur ces tickets.

Une évaluation ne mesure que ce qu'elle interroge. D'où l'étape 3 : `bascule.py` compare
les couples `(source_system, doc_id)` des deux collections. Il refuse de basculer si un
document servi disparaît, sauf retrait voulu (`--accepter-retraits`). Mesuré : un runbook
supprimé de la v2 (RB-027) bloque la bascule, et l'alias ne bouge pas.

Un échec bloque toujours. Lors d'un essai, un chemin mal converti par Git Bash a fait
planter l'évaluation : l'alias est resté sur la v1. Une bascule ne se fait que sur un
succès explicite.

### 4.3 Sauvegarde = restauration testée

`snapshot.py exporter` produit un snapshot Qdrant (points, vecteurs, payloads, index de
payload). `snapshot.py importer` le restaure ailleurs. C'est la manière d'amorcer l'index
d'un nouveau cluster sans revectoriser, et c'est le test de la sauvegarde : une sauvegarde
jamais restaurée n'est pas une sauvegarde.

## 5. Le déploiement dans Git

### 5.1 Kustomize : une base, des overlays

```text
deploy/base/            ce qui est vrai partout
deploy/overlays/lab/    1 réplica, image locale (la RAM d'un laptop : e5-large ≈ 2 Go par pod)
deploy/jobs/            actions ponctuelles (bascule), hors de la synchronisation continue
deploy/flux/            le cluster tire deploy/overlays/lab depuis Git
```

Avec Flux, **Git fait foi**. Un `kubectl edit` à la main est annulé au cycle suivant, et
tout changement passe par un commit relu. Le retour arrière d'un déploiement est donc un
`git revert`. Le retour arrière d'un **index** reste `bascule.py --retour` : l'index est
une donnée, pas un manifest.

### 5.2 Les protections

| Protection | Où | Contre quoi |
| --- | --- | --- |
| Pod Security « restricted » | Namespace | conteneur root, escalade de privilèges |
| `readOnlyRootFilesystem`, `drop: [ALL]`, non-root | chaque conteneur | un attaquant qui écrit un binaire dans l'image |
| NetworkPolicy : refus par défaut | Namespace | mouvements latéraux |
| Qdrant joignable seulement par l'API et les jobs | NetworkPolicy | **contourner le filtre de droits** en interrogeant Qdrant directement |
| `automountServiceAccountToken: false` | pods | un pod compromis qui pilote l'API Kubernetes |
| Secret hors de Git, `optional: true` pour la clé du LLM | Deployment | fuite de secret ; sans clé, `/question` répond 503 et `/recherche` fonctionne |
| PDB `minAvailable: 1`, `maxUnavailable: 0` | API | maintenance ou mise à jour qui coupe le service |

La NetworkPolicy sur Qdrant est le pendant réseau du module 8. Le filtre de droits vit
dans l'API : un pod qui parle directement à Qdrant voit tout, comme la section 1 de
`lab8.py` l'a montré. Le cluster doit donc rendre ce chemin impossible.

Mesuré en local, dans les conditions du cluster (non-root, système de fichiers en lecture
seule, capabilities retirées) : l'API et Qdrant démarrent. Qdrant a besoin de
`QDRANT_INIT_FILE_PATH=/tmp/...` pour écrire son témoin de démarrage ailleurs que dans
`/qdrant`. Les manifests sont validés par kubeconform contre les schémas de Kubernetes
1.33 : 16 objets, plus 2 objets Flux.

### 5.3 Mesuré sur un cluster kind

Déploiement réel : un cluster kind sur un laptop (Docker, 4 CPU), Flux qui tire le commit
depuis GitHub, l'image chargée sans registry.

| Étape | Mesure |
| --- | --- |
| Index amorcé par snapshot | 294 Mo, 326 points, import en 95 s, sans revectoriser |
| `/pret` avant l'import | 503 : le pod reste hors du Service, sans redémarrer |
| `/pret` après l'import | 1/1 en quelques secondes |
| Latence `/recherche`, 20 questions | p50 1,6 s · p95 2,3 s · 0 erreur (local : 1,4 s · 2,5 s) |
| Pod non autorisé → Qdrant | délai dépassé : la NetworkPolicy tient |
| Bascule par Job | 4 min 38 s, seuils tenus, 4 tickets CDC repris |
| Retour arrière | 0,12 s pour l'alias, 14,6 s commande comprise ; l'API sert la v1 sans redémarrer |
| Mise à jour progressive | nouveau pod prêt en 3 min 05 s, l'ancien arrêté ensuite : pas de coupure |

Trois incidents réels, plus instructifs que les mesures :

- **`ImagePullBackOff`** : l'image n'avait pas été chargée dans le nœud. Sans registry, le
  kubelet cherche l'image sur Docker Hub, où elle n'existe pas. Qdrant démarrait, l'API non.
- **Pod tué par la sonde de démarrage** (code 137, pas `OOMKilled`) : l'échauffement a
  dépassé 300 s pendant que le nœud importait l'image de 4 Go. Les démarrages suivants ont
  pris 113 à 152 s, contre 34 s en local. L'overlay lab accorde maintenant 10 min. Un délai
  se règle sur le pire cas mesuré sur la machine cible.
- **Nœud saturé** : deux clusters dans 7,7 Go de mémoire. Une recherche a pris 311 s, le
  kube-apiserver et les contrôleurs Flux ont redémarré. Juste après le redémarrage de la
  machine virtuelle : p50 4,0 s ; trois minutes plus tard, 1,6 s. Mesurer sur un nœud
  reposé, et noter la charge à côté de la mesure.

## 6. Incidents types

| Symptôme | Où regarder | Action |
| --- | --- | --- |
| Réponses obsolètes | statut du CronJob, `ingest.py` (ajoutés / modifiés) | relancer l'ingestion, contrôler les suppressions |
| Qualité en baisse après un déploiement | `bascule.py` (dernière bascule), ConfigMap dans Git | `bascule.py --retour`, ou `git revert` de la configuration |
| Latence élevée | trace : quel span grossit ? | `recherche` : CPU, réplicas ; `contexte` : stratégie, k |
| Pod jamais prêt | `/pret` : modèles en chargement ? index vide ? Qdrant injoignable ? | ne pas augmenter la liveness : corriger la dépendance |
| Pod redémarre au démarrage, code 137 sans `OOMKilled` | `describe pod` : sonde de démarrage dépassée | allonger la startupProbe d'après le pire démarrage mesuré |
| `ImagePullBackOff` sur un cluster sans registry | `crictl images` dans le nœud | charger l'image (`kind load`), le pod repart seul |
| Un utilisateur voit un document interdit | trace : `rag.passages` servis, `request.id` | couper l'accès, corriger le filtre, test de non-régression (module 8) |

## À retenir

- Une seule image, des rôles différents : le modèle des questions est le même que celui des passages.
- Sans état pour l'API, avec état pour Qdrant : Deployment d'un côté, StatefulSet de l'autre.
- Prêt ≠ vivant. Prêt veut dire « répond vite » : échauffer les modèles (13,6 s → 0,9 s).
- Un `X-Request-ID` relie la plainte, le journal et la trace. On journalise qui, quoi et combien de temps, jamais la question.
- Un index change par bascule d'alias : construire à côté, couverture, golden set, puis bascule. Le retour arrière prend 0,14 s.
- Le golden set ne voit que ce qu'il interroge : vérifier aussi la couverture.
- Git fait foi pour les manifests. Les secrets n'y sont jamais. Qdrant n'est joignable que par l'API.
- Les délais (sondes, clients) se règlent sur le pire cas mesuré sur la machine cible : 34 s en local, 152 s sur le cluster.

## Exercices

### Niveau 1 — Comprendre

**1.1** Pourquoi Qdrant injoignable doit-il faire échouer `/pret` et pas `/sante` ?

<details><summary>Corrigé</summary>

Si `/sante` échoue, Kubernetes redémarre le pod. Cela ne répare pas Qdrant et ajoute
20 s de rechargement des modèles à chaque fois. Si `/pret` échoue, le pod est seulement
retiré du Service, puis réintégré dès que Qdrant revient, sans rien recharger.
</details>

**1.2** La v2 sans les tickets du CDC tenait tous les seuils. Pourquoi ?

<details><summary>Corrigé</summary>

Aucune question du golden set n'a pour réponse attendue un ticket : les métriques sont
calculées sur les runbooks seuls. Une évaluation ne voit que ce qu'elle interroge. La
couverture (documents servis ⊆ documents candidats) est un contrôle distinct.
</details>

**1.3** Pourquoi le retour arrière d'un index n'est-il pas un `git revert` ?

<details><summary>Corrigé</summary>

L'index est une donnée produite par un calcul, pas un objet décrit dans Git. Revenir à
l'ancien manifest ne recrée pas l'ancienne collection. La bascule bleu-vert garde la v1
intacte, et l'alias permet d'y revenir instantanément.
</details>

### Niveau 2 — Choisir

**2.1** Le HPA est réglé sur le CPU. Avec un LLM local servi par vLLM sur GPU, sur quoi
mettre l'échelle ?

<details><summary>Corrigé</summary>

Sur la profondeur de la file d'attente ou le nombre de requêtes en cours, pas sur le CPU :
un pod GPU saturé peut avoir un CPU presque inactif. Il faut une métrique exposée par
vLLM (requêtes en attente), lue par un adaptateur de métriques ou par KEDA.
</details>

**2.2** Trace d'une requête lente : `recherche` 1,0 s, `contexte` 2,4 s. Que changer ?

<details><summary>Corrigé</summary>

Le temps part dans la construction du contexte, pas dans la recherche : ajouter des
réplicas n'y changera rien. Il faut regarder la stratégie (`voisins` fait une requête par
document) et `k`. On peut aussi regrouper les lectures en une requête filtrée sur
plusieurs `doc_id` (MatchAny).
</details>

### Niveau 3 — Construire

**3.1** Ajoutez à `bascule.py` un contrôle de **taille** : refuser si la candidate a plus de
10 % de points en moins que la collection servie, même si chaque document est présent.

**3.2** Déployez sur un cluster local (kind) : chargez l'image, créez le Secret, amorcez
l'index avec `snapshot.py`, puis mesurez le temps d'un retour arrière, depuis la détection
jusqu'à `/pret` sur la v1.
