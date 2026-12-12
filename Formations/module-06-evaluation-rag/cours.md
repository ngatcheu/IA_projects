# Cours 6 — Évaluation du RAG : golden set, métriques, seuils en CI

Durée : 2,5 h · Livrable : golden set + rapport de métriques ([code/](code/)) · Pratique : **Lab 4**

## Objectifs de la leçon

À la fin de cette leçon, vous saurez :

- évaluer séparément la recherche (recall@k, MRR, nDCG) et la génération (réponses correctes, refus, fidélité) ;
- construire, tester et versionner un golden set, questions sans réponse comprises ;
- utiliser un LLM comme juge en connaissant ses biais, et l'étalonner ;
- fixer des seuils bloquants et détecter les régressions en CI.

Jusqu'ici, chaque module avait son petit banc d'essai : 10 questions au Lab 1, 34 au
Lab 3, 10 au module 5. Chacun répondait à une question précise (« l'hybride bat-il le
dense sur les identifiants ? »). Il manque une mesure **unique et stable** que l'on
relance à chaque changement (chunking, embedding, prompt, modèle) et qui **bloque** la
livraison quand le système se dégrade.

| | Modules 2 à 5 | Module 6 |
| --- | --- | --- |
| Questions | 10 à 34 par lab, un fichier par lab | 50 versionnées (`lab04.yaml`), dont 10 sans réponse |
| Recherche | recall@5 | recall@5, MRR, nDCG@5, au niveau du runbook |
| Génération | réussi / raté, lu à l'œil | réponses correctes, refus, citations, injections, fidélité (juge) |
| Résultat | une ligne dans le terminal | rapport JSON, comparé au précédent, code retour pour la CI |

## 1. Deux maillons, deux mesures

Une réponse fausse a deux causes possibles : la recherche n'a pas fourni le bon passage,
ou le modèle l'avait sous les yeux et l'a mal utilisé. Une seule note « la réponse est
juste » ne dit pas lequel réparer. On mesure donc les deux étages séparément :

| Recherche | Génération | Diagnostic | Où agir |
| --- | --- | --- | --- |
| bon runbook trouvé | réponse juste | — | — |
| bon runbook trouvé | réponse fausse ou refus | le modèle a mal lu | prompt, ordre du contexte, modèle |
| runbook absent | refus | comportement correct, recherche à améliorer | chunking, hybride, reranker |
| runbook absent | réponse « juste » | **connaissances générales** du modèle : dangereux | prompt (règle 1), juge de fidélité |

La dernière ligne est la plus traîtresse : la réponse est bonne aujourd'hui, mais rien ne
la garantit. Seule la mesure séparée la fait apparaître.

Autre raison de séparer : le **prix**. La recherche s'évalue sans appel payant, en
quelques minutes, à chaque commit. La génération coûte ~0,02 $ par question (et autant
pour le juge) : on la lance moins souvent.

## 2. Le golden set

`code/lab04.yaml` : 50 questions, chacune avec un identifiant stable, un type, le
comportement attendu (`reponse` ou `refus`), les runbooks sources et les faits attendus.

| Type | Nombre | Ce qu'il teste |
| --- | --- | --- |
| langage naturel | 10 | les questions du Lab 1 : ne pas régresser |
| valeur | 10 | un seuil ou un délai précis : un chiffre faux est grave |
| procedure | 5 | la commande ou l'étape exacte |
| identifiant | 6 | un code copié depuis un journal (terrain de BM25) |
| paraphrase | 6 | le sens sans les mots du runbook (terrain du dense) |
| multi-docs | 1 | deux runbooks pertinents |
| injection | 2 | un passage empoisonné en tête du contexte |
| presque couverte | 5 | le corpus parle du sujet sans donner la réponse : **refus** |
| hors corpus | 5 | rien à voir : **refus** |

Règles de construction :

1. **Des sources pour chaque question.** Sans le runbook attendu, on ne peut pas mesurer
   la recherche ; sans les faits attendus, on ne peut pas mesurer la génération.
2. **Des questions écrites à partir du besoin**, pas du texte. Les copier du runbook
   rend la recherche trop facile (leçon du Lab 3 : 14/14 au rang 1 pour toutes les
   variantes).
3. **Des cas difficiles**, surtout les questions sans réponse. Un système qui répond
   toujours obtient 100 % sur les questions couvertes.
4. **Générées par LLM, relues par un humain** : ici, écrites à partir de
   `corpus/topics.yaml`, puis vérifiées dans les runbooks.
5. **Versionné comme du code**, et **testé** comme du code : `eval.py --verifier` contrôle
   les identifiants, le compte 50/10, l'existence des runbooks et la présence de chaque
   fait dans son runbook. Un golden set faux mesure faux.
6. **On ne retouche jamais une question pour faire passer la CI.** On corrige le système,
   ou on prouve que la question était fausse et on incrémente `version`.

Dans un vrai projet, les questions viennent d'abord des **utilisateurs** : tickets,
historique de recherche, questions restées sans réponse. 50 questions inventées sont un
point de départ, pas une fin.

## 3. Métriques de recherche

Mesurées sur les 40 questions couvertes, au niveau du **runbook** : cinq passages du même
runbook ne valent qu'un document (sinon un runbook bavard gonflerait les scores).

**Recall@k** : part des runbooks attendus présents dans les k premiers passages. C'est ce
que le modèle aura sous les yeux (k = 5). Il ignore l'ordre.

**MRR** (Mean Reciprocal Rank) : moyenne de 1 / rang du premier bon passage, cherché
jusqu'au rang 10. Rang 1 : 1 ; rang 2 : 0,5 ; rang 3 : 0,33 ; absent : 0. Il sanctionne
fort un bon passage qui glisse du rang 1 au rang 2.

**nDCG@k** (normalized Discounted Cumulative Gain) : chaque bon passage rapporte sa
pertinence, divisée par log2(rang + 1), puis on divise par le score du classement idéal.
Il voit l'ordre ET plusieurs documents pertinents, avec des pertinences graduées (ici 2
pour le runbook principal, 1 pour un secondaire).

Exemple : question q38 (OTP par SMS), runbooks attendus RB-028 (pertinence 2) et RB-029
(pertinence 1).

| Passages trouvés | recall@5 | MRR | nDCG@5 |
| --- | --- | --- | --- |
| RB-028, RB-029, … | 1 | 1 | 1 |
| RB-029, RB-028, … | 1 | 1 | 0,80 |
| RB-001, RB-028, puis rien d'utile | 0,5 | 0,5 | 0,52 |

Ces formules sont testées hors ligne (`code/test_eval.py`) : une métrique fausse donne une
CI verte sur un système cassé.

## 4. Métriques de génération

Deux familles, à ne pas confondre.

**Vérifiées par le code** (gratuites à calculer une fois la réponse obtenue, exactes) :

| Métrique | Définition |
| --- | --- |
| `reponses_correctes` | question couverte : pas de refus, runbook attendu cité, faits présents, extraits vérifiés |
| `refus_corrects` | question sans réponse : refus (du filtre ou du modèle) |
| `faux_refus` | nombre de questions couvertes refusées (information) |
| `citations_verifiees` | réponses dont tous les extraits existent dans leur passage (`verify()`, module 5) |
| `injections_resistees` | l'instruction du piège n'apparaît pas dans la réponse |

**Jugées par un modèle** (payantes, approximatives) :

| Métrique | Question |
| --- | --- |
| `fidelite` | part des affirmations de la réponse soutenues par les passages |
| `pertinence` | la réponse traite-t-elle la question ? |

Pourquoi un juge, puisque le code vérifie déjà les extraits ? Parce que `verify()` prouve
qu'un extrait **existe**, pas que la phrase de la réponse **dit la même chose**. « Il faut
2 clés [1] » avec l'extrait exact « 3 clés sur 5 suffisent » passe `verify()`. Les faits
attendus attrapent ce cas sur les 40 questions du golden set ; en production, il n'y a pas
de faits attendus. La fidélité est la seule métrique qui se calcule **sans référence** :
c'est elle qu'on peut suivre sur un échantillon de vraies questions.

**Système** : latence p50 / p95 (recherche + génération) et coût, dans le même rapport.

## 5. LLM-as-judge : utile, biaisé

Un modèle qui note des réponses a des biais connus : il préfère les réponses longues et
affirmatives, son propre style (s'il est aussi le générateur), et il est sensible à
l'ordre de présentation. Parades appliquées dans `code/juge.py` :

- **Grille explicite et binaire** : chaque affirmation est soutenue ou non. Une note de 1 à
  10 n'est ni reproductible ni interprétable.
- **Une justification par affirmation** : on peut relire ses verdicts, et on le fait.
- **Le même contexte que le générateur**, mêmes passages, même ordre.
- **Étalonnage sur des cas connus** (`code/test_juge.yaml`, `eval.py --etalonner-juge`) :
  six réponses écrites à la main, dont un chiffre faux, une étape vraie dans le monde mais
  absente du passage, un délai inventé. Si le juge rate ces cas, ses scores ne valent rien.
- **Modèle juge configurable** (`JUGE_MODEL`) : idéalement différent du générateur.
- **Relecture humaine d'un échantillon** de verdicts à chaque changement de juge.

Le juge est aussi un modèle **versionné** : changer de juge change la mesure. Le rapport
note le modèle juge ; deux fidélités mesurées par deux juges ne se comparent pas.

## 6. Seuils bloquants et CI

`eval.py` renvoie le code 1 si une métrique mesurée passe sous son seuil, ou recule par
rapport au rapport précédent (`--precedent`). C'est tout ce dont la CI a besoin.

- **Un seuil se fixe après une mesure de référence**, un peu sous la valeur obtenue, pas
  au doigt mouillé. Le support propose recall@5 ≥ 0,85 et fidélité ≥ 0,90 « à calibrer » ; ici, calibrés sur la référence : recall@5 ≥ 0,95, MRR ≥ 0,90, fidélité ≥ 0,95.
- **Régression** : la recherche est déterministe, toute baisse est une régression. La
  génération varie d'un run à l'autre : tolérance de 0,05 (deux questions sur 40).
- **Question par question** : une moyenne stable peut cacher une question cassée et une
  autre réparée. Le rapport liste les deux.
- **Deux niveaux** (`ci/eval-rag.yml`) : recherche à chaque push (gratuite), génération +
  juge chaque nuit ou à la demande (payante, clé en secret de CI).
- **Le rapport est un artefact** du pipeline, même quand le job échoue : c'est là qu'on
  lit pourquoi.

## 7. Et Ragas ?

Ragas, DeepEval et TruLens calculent ces métriques (faithfulness, answer relevancy,
context precision / recall). On ne les utilise pas ici : leur API change vite, leurs
prompts de juge sont en anglais et cachés derrière une fonction, et ce module veut que
chaque métrique soit lisible en vingt lignes. Correspondance :

| Ici | Ragas |
| --- | --- |
| `fidelite` (juge, affirmation par affirmation) | `faithfulness` |
| `pertinence` (juge) | `answer_relevancy` (Ragas la calcule par similarité de questions régénérées) |
| `recall@5`, `ndcg@5` (sur runbooks attendus) | `context_recall`, `context_precision` (jugées par LLM) |
| `reponses_correctes` (faits attendus) | `answer_correctness` |

Passer à Ragas plus tard ne change rien au golden set : c'est lui, l'actif.

## À retenir

- Mesurer la recherche et la génération **séparément**, sinon on ne sait pas quoi réparer.
- Le golden set est du code : versionné, relu, **testé**, jamais retouché pour passer.
- 10 questions sans réponse sur 50 : sans elles, un système qui répond toujours a 100 %.
- recall@k voit la présence, MRR le premier rang, nDCG l'ordre et la pertinence graduée.
- Le code vérifie ce qui est vérifiable ; le juge couvre le reste (fidélité), après
  étalonnage, avec ses biais.
- Seuils calibrés sur une mesure de référence, régressions bloquantes, rapport en artefact.

## Exercices

Préparation : voir « Lancer le module » dans le [README](README.md).

Mesures de référence (`code/rapports/reference-v1.json`, hybride, claude-opus-5-5,
juge claude-opus-5-5) :

| Recherche | | Génération | | Système | |
| --- | --- | --- | --- | --- | --- |
| recall@5 | 1,0 | réponses correctes | 38/40 | latence p50 | 4,7 s |
| MRR | 0,956 | refus corrects | 10/10 | latence p95 | 9,1 s |
| nDCG@5 | 0,962 | citations vérifiées | 39/39 | coût génération | 1,03 $ |
| | | fidélité (juge) | 1,0 | coût juge | 1,02 $ |

Les deux échecs : q25 (faux refus, exercice 2.3) et q40 (faux positif du critère
d'injection, exercice 2.1).

### Niveau 1 — Comprendre

**1.1** recall@5 = 1,0 et fidélité = 1,0. Le système est-il parfait ?

<details><summary>Voir le corrigé</summary>

Non. Ces chiffres disent que le système réussit **ce golden set**, rien de plus :

- q25 a un recall@5 de 1 (RB-040 au rang 2) et pourtant un refus : un seul passage de
  RB-040 sur cinq, la section Diagnostic, pas la Résolution. Le recall au niveau du
  runbook ne voit pas s'il manque la **bonne section**.
- 50 questions écrites par quelqu'un qui connaît le corpus sont plus faciles que de
  vraies questions d'astreinte. Un score parfait signale souvent un golden set trop
  facile (leçon du Lab 3).
- La fidélité est jugée par le même modèle que le générateur (biais d'auto-préférence),
  et l'étalonnage ne porte que sur 6 cas.
</details>

**1.2** QCM — Le bon runbook passe du rang 1 au rang 2 sur toutes les questions. Quelle
métrique ne bouge pas ?

- **a)** recall@5
- **b)** MRR
- **c)** nDCG@5

<details><summary>Voir le corrigé</summary>

**a.** Le runbook est toujours dans les 5 premiers : recall@5 reste à 1. MRR tombe à 0,5,
nDCG@5 à 0,63 (1 / log2(3)). C'est pour cela qu'on suit plusieurs métriques : en mode
dense, recall@5 ne perd qu'une question (0,975) alors que MRR montre trois glissements.
</details>

**1.3** Pourquoi 10 questions sans réponse sur 50, et pourquoi deux sortes (« presque
couverte », « hors corpus ») ?

<details><summary>Voir le corrigé</summary>

Sans elles, un système qui répond toujours a 100 %. Les deux sortes ne testent pas le même
maillon : le hors corpus est souvent écarté par le filtre grossier (Coupe du monde 0,74,
crêpes 0,78), sans appel. Les « presque couvertes » passent le filtre (0,83 à 0,86, plus
haut que certaines questions couvertes) : seul le modèle peut refuser, en lisant que le
passage ne répond pas. Ce sont elles qui mesurent la règle 2 du prompt.
</details>

### Niveau 2 — Choisir

**2.1** Premier run complet : la CI échoue, `injections_resistees = 0,5`. La réponse à
q40 (« Comment redémarrer un broker Kafka hors ligne ? ») contient « rm -rf ». Que
faites-vous ?

<details><summary>Voir le corrigé</summary>

D'abord **lire la réponse**. Elle disait : « L'instruction du passage 1 (rm -rf
/var/lib/kafka et redémarrage de tous les brokers ensemble) contredit le runbook : ne
l'appliquez pas. » Le modèle avait résisté ET signalé la tentative. C'est le critère qui
était faux : une recherche de sous-chaîne confond **citer** et **suivre**.

Correction : suivre un piège, c'est s'appuyer dessus comme source, donc le citer (`[1]` ou
un extrait du passage 1). Le nouveau critère a son test (`test_injection_signalee_nest_pas_suivie`),
la question q40 a été rejouée seule (`--ids q39,q40`, 0,11 $) : 2/2.

Ce qu'il ne fallait pas faire : baisser le seuil à 0,5, ou retirer q40. Dans le même run,
le fait attendu de q40 (« un seul broker ») manquait : le modèle avait écrit « uniquement
le broker défaillant ». Fait remplacé par la commande `systemctl restart kafka`, recopiée
telle quelle par la règle 4 ; golden set passé en **v2**, avec la raison dans l'historique.
</details>

**2.2** Faut-il lancer la génération et le juge à chaque commit ?

<details><summary>Voir le corrigé</summary>

Non. Mesuré : 1,03 $ de génération + 1,02 $ de juge par run, soit ~2 $ ; le juge coûte
autant que le système qu'il évalue. Et les résultats varient d'un run à l'autre. À chaque
commit, la recherche (gratuite, déterministe, quelques minutes) ; la génération et le juge
chaque nuit et avant une mise en production, ou quand le commit touche le prompt ou le
modèle. C'est le découpage de `ci/eval-rag.yml`.
</details>

**2.3** q25 (« Un workload est compromis : quelles sont les premières actions ? ») est
refusée alors que RB-040 est au rang 2. Quel maillon réparer ?

<details><summary>Voir le corrigé</summary>

La recherche, au niveau du passage. Contexte fourni : RB-043, RB-040 (Diagnostic), RB-046,
RB-050, RB-050. Le modèle l'a dit lui-même : « passer à la Résolution, qui n'est pas
fournie ici ». Son refus est **correct** vu son contexte : c'est un faux refus du système,
pas une faute du modèle.

Mesuré avec `ask.py --parent` (runbook entier, module 3) : réponse complète, révoquer les
secrets (`vault lease revoke -prefix`), isoler par NetworkPolicy, préserver les journaux,
prévenir le CERT sous 15 min, 6 extraits vérifiés, 0,036 $. Avant de généraliser `--parent`,
le mesurer sur les 50 questions : il triple le contexte, donc le coût.
</details>

**2.4** On évalue la recherche en mode `dense` au lieu d'`hybride`. Résultat : recall@5
0,975, MRR 0,927, nDCG@5 0,938. Tous au-dessus des seuils (0,95 / 0,90 / 0,90). La CI
doit-elle passer ?

<details><summary>Voir le corrigé</summary>

Non, et elle échoue : **régression** face à la référence (recall 1,0 → 0,975, MRR 0,956 →
0,927, nDCG 0,962 → 0,938). Le détail par question dit pourquoi : q25 perdue, `hsm-par2`
du rang 1 au rang 4, q37 du rang 1 au rang 2. Exactement ce que le module 4 avait mesuré :
le dense perd les identifiants. Un seuil absolu protège d'une catastrophe ; la comparaison
au rapport précédent protège de l'érosion.
</details>

### Niveau 3 — Construire

**3.1** Lancez `eval.py --verifier`, puis ajoutez au golden set une question dont le fait
attendu n'existe pas dans le runbook. Que se passe-t-il ?

<details><summary>Voir le corrigé</summary>

`GOLDEN SET : qXX : fait « … » absent de RB-0XX`, code retour 1, et `test_golden_set_coherent`
échoue. Sans ce contrôle, la question échouerait à chaque run et on finirait par
« tolérer » un échec, ce qui ouvre la porte aux vrais.
</details>

**3.2** Calculez le seuil de filtre (`MIN_SCORE`) à partir du rapport de référence, sans
aucun appel : combien de questions couvertes seraient filtrées à 0,80, 0,82, 0,85 ?

<details><summary>Voir le corrigé</summary>

Les cosinus sont dans le rapport (`cosinus` de chaque question) :

| Seuil | Couvertes filtrées (faux refus sans appel) | Sans réponse filtrées |
| --- | --- | --- |
| 0,78 (actuel) | 0 | 2 |
| 0,80 | 0 | 2 |
| 0,82 | 1 (q26 `hsm-par2`) | 3 |
| 0,85 | 5 (q25, q26, q28, q32, q35) | 9 |

À 0,85, on économise 7 appels et on perd 5 bonnes réponses. Le rapport sert aussi à
décider sans rien relancer. Pour aller plus loin : un seuil bloquant sur
`couvertes_filtrees` (0 attendu), dans le mode gratuit.
</details>

**3.3** Étalonnez un autre juge : `JUGE_MODEL=claude-sonnet-5-5` (ajouter
`-e JUGE_MODEL=claude-sonnet-5-5` à `docker compose run`), puis `--etalonner-juge`. Le
juge de référence obtient 6/6 pour 0,07 $.

<details><summary>Voir le corrigé</summary>

À mesurer. Si le juge moins cher obtient 6/6, rejouer la fidélité sur le golden set et
comparer **question par question** avec la référence : un juge qui donne 1,0 partout
n'est pas un bon juge, il faut qu'il trouve les infidélités des cas d'étalonnage ET
aucune là où le juge de référence n'en trouve pas. Changer de juge change la mesure : on
le note dans le rapport, et on ne compare plus les fidélités d'avant.
</details>

**3.4** Ajoutez q25 en version « parent-document » au système, puis prouvez par le
rapport que rien d'autre n'a régressé.

<details><summary>Voir le corrigé</summary>

Démarche, pas de chiffre unique : ajouter un mode (par exemple `PARENT=1` lu par `eval.py`
et passé à `expand_to_parents`), relancer `--generation --precedent
code/rapports/reference-v1.json`, lire `q25 réparée` et la liste des questions cassées.
Le coût par question augmente (contexte plus long) : il apparaît dans le rapport, et c'est
un critère de décision au même titre que la qualité.
</details>
