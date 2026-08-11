# Business Intent — Moteur générique d'ingestion de données (dlt)

**Statut :** v0.1 — document de cadrage, à valider avant démarrage du développement
**Date :** 30 juillet 2026
**Sources :** diagrammes `01_valeur_avant_apres`, `02_architecture_objet`, `03_flux_execution`

---

## 1. Contexte et problème

Aujourd'hui, chaque nouveau besoin d'ingestion donne lieu à **un script recodé « from scratch »**. Un pipeline Postgres, un pipeline API REST et un pipeline fichiers S3 contiennent chacun ~150 lignes qui font la même chose : gérer la connexion, découvrir le schéma, tenir l'incrémental, injecter les credentials, exécuter, logger, reprendre après échec.

Conséquences observées :

| Symptôme | Coût |
|---|---|
| Le code est copié puis modifié à la main | Divergences silencieuses entre pipelines |
| Un bug doit être corrigé dans N endroits | Maintenance × N, régressions |
| Chaque nouvelle source repart de zéro | Délai de mise à disposition élevé |
| Pas de contrat commun | Qualité et observabilité inégales |

**Formulation du problème :** le coût marginal d'un nouveau pipeline est quasi égal au coût du premier. Rien ne se capitalise.

---

## 2. Vision produit

> Écrire le moteur **une seule fois**, puis livrer chaque nouveau pipeline par **configuration déclarative**, sans code.

La cible : `1 moteur testé` + `1 bloc YAML` = `1 pipeline en production`. Le coût marginal passe de ~150 lignes à ~8 lignes de configuration.

**Proposition de valeur :** rapide · fiable · scalable — et surtout, *un bug = un seul endroit à corriger*.

---

## 3. Objectifs métier

| # | Objectif | Indicateur cible |
|---|---|---|
| O1 | Réduire le délai de livraison d'un nouveau pipeline | de plusieurs jours à **< 1 heure** |
| O2 | Supprimer la duplication de code d'ingestion | **0 ligne** de code par pipeline standard |
| O3 | Uniformiser la qualité (schéma, incrémental, reprise) | 100 % des pipelines sur le même contrat |
| O4 | Ouvrir la création de pipelines au-delà des devs | un analyste data autonome sur un cas simple |
| O5 | Rendre le moteur extensible sans le modifier | ajout d'un connecteur = 1 classe + 1 `register_source` |
| O6 | Rendre la cible interchangeable | changer de destination = 1 ligne de config, 0 modif de la source |
| O7 | Permettre la création de pipelines sans écrire de YAML | un pipeline créé de bout en bout depuis l'interface graphique |

### Non-objectifs
- Remplacer l'orchestrateur (Airflow / Dagster / cron) — le moteur s'y **branche**.
- Faire de la transformation métier lourde (rôle de dbt en aval).
- Faire de l'interface graphique un second moteur : elle **produit et lit la même configuration**, elle ne contient aucune logique d'ingestion propre.

---

## 4. Utilisateurs et cas d'usage

| Persona | Besoin | Interaction |
|---|---|---|
| **Data engineer** | Livrer vite, maintenir peu | YAML ou API Python ; étend le moteur avec de nouvelles `Source` |
| **Data analyst / analytics engineer** | Obtenir une table fraîche sans dépendre d'un dev | **interface graphique** : formulaire, test de connexion, création du pipeline |
| **Ops / plateforme** | Exécution fiable, logs homogènes, secrets maîtrisés | Planifie et supervise les runs ; **interface graphique** : suivi, historique, relance |

**Cas d'usage prioritaires (v1)**
1. Répliquer des tables d'une base **SQL** (Postgres, MySQL, SQLite) vers le warehouse, en incrémental.
2. Ingérer une **API REST** paginée et authentifiée.
3. Charger des **fichiers** (CSV / Parquet / JSONL) depuis S3, GCS, Azure ou le disque local.
4. **Rediriger un pipeline existant** vers une autre destination (DuckDB → BigQuery) sans retoucher la source.
5. **Créer et lancer un pipeline depuis l'interface graphique**, sans écrire une ligne de YAML.

---

## 5. Architecture cible

Trois piliers : **héritage**, **registry**, **composition**. Au-dessus, une couche d'accès : YAML, API Python, ou interface graphique.

```
   ┌──────────────┬────────────────┬──────────────┐
   │  Interface   │ pipelines.yml  │  API Python  │   couche d'accès
   │  graphique   │                │              │
   └──────────────┴───────┬────────┴──────────────┘
                          │  même modèle de configuration
                  ┌───────▼────────┐
                  │ GenericPipeline│                 composition
                  └───┬────────┬───┘
                      │        │
        SOURCE_REGISTRY        résolveur de destination
              │                       │
         BaseSource            factories dlt natives
      (hiérarchie de classes)   (config → factory, sans classe)
```

> **Sources et destinations ne sont pas symétriques.** C'est délibéré et c'est expliqué en 5.2. Les traiter en miroir ajouterait une abstraction sans contrepartie.

### 5.1 Héritage — un contrat commun, côté source

**`BaseSource`** (abstrait) définit `build()` et porte les *hints* transverses : stratégie **merge**, **incrémental**, **clés primaires**.

- `SQLSource` — Postgres · MySQL · SQLite (enveloppe `sql_database()`)
- `RestAPISource` — toute API REST (enveloppe `rest_api_source()`)
- `FilesystemSource` — S3 · GCS · Azure · local, formats csv / parquet / jsonl

L'abstraction se justifie parce que dlt expose ces trois capacités via des helpers **hétérogènes**, chacun avec sa signature et ses conventions. `BaseSource` les ramène à un contrat unique.

### 5.2 Destinations — configurables, mais sans hiérarchie de classes

La destination est **entièrement pilotée par la configuration** (`type` + credentials + options), au même titre que la source. En revanche, elle **n'est pas** implémentée comme un miroir de `BaseSource`, pour quatre raisons :

| | Source | Destination |
|---|---|---|
| **Logique à écrire** | réelle : pagination, authentification, curseur incrémental, découverte de schéma | quasi nulle : un nom, des credentials, quelques options |
| **Ce que dlt fournit** | des helpers hétérogènes → l'unification apporte de la valeur | une abstraction **déjà homogène** (destination factories, résolvables par simple chaîne) |
| **Où vivent les *hints*** | ici : merge, incrémental, clés primaires | pas ici |
| **Rôle dans l'exécution** | objet construit puis consommé par le run | **paramètre** de `dlt.pipeline()`, une seule par pipeline |

**Conception retenue :** un **résolveur de destination** — une fonction de correspondance `config → factory dlt`, adossée aux factories natives (`duckdb`, `bigquery`, `snowflake`, `postgres`, `filesystem`…). Il valide les options déclarées, injecte les credentials, et laisse dlt faire le reste. Pas de classe par destination tant qu'aucune n'en réclame.

**Extension :** ajouter une cible non couverte relève d'abord de dlt (destination personnalisée / *sink*), pas du moteur. Le moteur se contente de l'exposer en configuration. On introduira une classe **le jour où** une destination exigera un comportement propre — pas par souci de symétrie.

### 5.3 Composition — l'exécution
`GenericPipeline` **compose** une source (résolue par le registry) et une destination (résolue par le résolveur), et expose `.run()`. Instanciation depuis `from_dict()` ou `load_pipelines("pipelines.yml")`.

Conséquence directe et intacte : changer `destination.type` de `duckdb` à `bigquery` suffit à rediriger un pipeline. La source ne bouge pas. **L'interchangeabilité de la cible ne dépendait pas de la symétrie** — elle vient du fait que la destination est une donnée de configuration.

### 5.4 Flux d'exécution

```
1. Config          pipelines.yml (ou interface graphique / API) : source{type,…} + destination{type,…}
2. Résolution      registry → classe Source   ·   résolveur → factory destination dlt
3. Construction    Source.build() + hints    ·   destination configurée (dataset, staging…)
4. DltSource       objet dlt natif, prêt à charger (resources)
5. GenericPipeline.run()  →  Extract → Normalize → Load   (cœur dlt)
6. Destination     DuckDB · BigQuery · Snowflake · Postgres · Filesystem…
```

`Normalize` prend en charge le schéma, les types et l'aplatissement des structures imbriquées — capacité native de dlt qu'il serait coûteux de réécrire.

### 5.5 Interface graphique — une vue sur le même modèle

L'interface graphique n'introduit **aucune logique d'ingestion**. Elle est un client du moteur :

| Fonction | Principe |
|---|---|
| **Catalogue** | Liste les types disponibles : sources via le registry, destinations via le résolveur |
| **Formulaires dynamiques** | Chaque source et chaque destination **déclare son schéma d'options** ; l'interface le rend automatiquement. Ajouter un connecteur ne demande aucun développement front. |
| **Test de connexion** | Valide les credentials avant enregistrement |
| **Création / édition** | Produit exactement la même configuration que le YAML — les deux formats restent interchangeables |
| **Exécution et suivi** | Lance un run, affiche statut, volumes, durée, logs, historique, relance |

**Contrainte d'architecture :** le YAML et l'interface graphique sont deux façades sur un **modèle de configuration unique et validé**. Un pipeline créé dans l'interface graphique est exportable en YAML, et inversement. C'est ce qui garantit qu'on ne recrée pas deux produits divergents.

---

## 6. Exigences

### Fonctionnelles
- **F1** — Déclarer N pipelines dans un unique `pipelines.yml` (`type`, `credentials`, options).
- **F2** — Sélection dynamique du connecteur via le registry, à partir du champ `type`.
- **F3** — Support des trois sources de la v1 (SQL, REST, Filesystem).
- **F4** — Chargement incrémental et écriture en `merge` / `append` / `replace`, paramétrables par pipeline.
- **F5** — Destinations **entièrement configurables** : `destination.type` + credentials + options, résolus vers la factory dlt correspondante. Changer de cible ne modifie pas la source.
- **F6** — API programmatique (`from_dict()`) en complément du YAML, pour l'orchestrateur.
- **F7** — Point d'extension public documenté : `register_source()`. Côté destination, l'extension passe par les mécanismes dlt (destination personnalisée), simplement exposée en configuration.
- **F8** — Chaque source et chaque destination **déclare le schéma de ses options** (champs, types, obligatoires, secrets), exploitable pour la validation *et* pour générer les formulaires.
- **F9** — **interface graphique** : cataloguer les types, créer / éditer un pipeline par formulaire, tester la connexion, lancer un run, consulter statut et historique.
- **F10** — **Équivalence des façades** : import / export YAML ↔ interface graphique sans perte ; un pipeline reste modifiable par l'un ou l'autre.

### Non fonctionnelles
- **NF1 — Secrets** : jamais en clair dans le YAML ; résolution via variables d'environnement / gestionnaire de secrets.
- **NF2 — Idempotence** : un run rejoué ne duplique pas les données.
- **NF3 — Observabilité** : logs et métriques homogènes (volumes, durée, statut) pour tous les pipelines.
- **NF4 — Reprise sur erreur** : comportement uniforme, hérité du moteur et non réimplémenté.
- **NF5 — Testabilité** : le moteur est couvert par des tests ; un pipeline YAML n'a pas à l'être.
- **NF6 — Validation de config** : erreur explicite au chargement, pas au milieu d'un run. La même validation sert au YAML et à l'interface graphique.
- **NF7 — Coût front nul par connecteur** : ajouter une `Source` ou une `Destination` ne doit demander **aucun développement d'interface** (formulaires dérivés du schéma déclaré — F8).
- **NF8 — Secrets dans l'interface graphique** : saisis mais jamais réaffichés ni exportés en clair ; stockés via le même mécanisme que NF1.
- **NF9 — Contrôle d'accès** : l'interface graphique déclenche des exécutions et manipule des credentials — authentification requise, et distinction lecture / édition / exécution.

---

## 7. Indicateurs de succès

| KPI | Baseline | Cible |
|---|---|---|
| Lignes de code par nouveau pipeline | ~150 | ~8 (YAML) |
| Délai de mise en production d'une source | jours | < 1 h |
| Endroits à corriger pour un bug d'ingestion | N | 1 |
| Couverture de tests du moteur | — | > 80 % |
| Part des pipelines passant par le moteur | 0 % | > 90 % à 6 mois |
| Effort pour rediriger un pipeline vers une autre cible | réécriture | **1 ligne de config** |
| Développement front nécessaire par nouveau connecteur | — | **0** (formulaire dérivé du schéma) |
| Pipelines créés sans écrire de YAML (post-M3) | 0 | > 50 % des nouveaux |

---

## 8. Trajectoire proposée

| Jalon | Contenu | Résultat attendu |
|---|---|---|
| **M0 — Socle** | `BaseSource`, `SOURCE_REGISTRY`, résolveur de destination, `GenericPipeline`, schémas d'options (F8), chargement YAML | Un pipeline SQL → DuckDB tourne de bout en bout |
| **M1 — Couverture v1** | `RestAPISource`, `FilesystemSource`, destinations cloud, incrémental + merge | Les 3 sources et ≥ 2 destinations sont couvertes ; bascule de cible par config |
| **M2 — Production** | Secrets, logs/métriques, branchement orchestrateur | Premiers pipelines en production |
| **M3 — Interface graphique** | Catalogue, formulaires dérivés des schémas, test de connexion, run + historique, import/export YAML, auth | Un analyste crée et lance un pipeline sans YAML |
| **M4 — Adoption** | Documentation, exemples, migration des scripts existants | Les pipelines historiques sont retirés |

L'interface graphique arrive en **M3, après le socle** : elle se nourrit des schémas d'options (F8) livrés en M0. L'inverse — commencer par l'interface — obligerait à coder chaque formulaire à la main et ferait perdre NF7.

---

## 9. Risques et parades

| Risque | Impact | Parade |
|---|---|---|
| Le YAML devient plus complexe que le code qu'il remplace | Perte de la valeur | Conventions fortes, défauts sensés, config minimale |
| Un cas particulier ne rentre pas dans l'abstraction | Contournements hors moteur | `from_dict()` + hook d'extension ; accepter qu'un cas exotique reste du code |
| Dépendance forte à dlt | Adhérence technologique | dlt est encapsulé derrière `BaseSource` ; le contrat interne reste le nôtre |
| Le registry devient un fourre-tout | Dette | Un connecteur = une responsabilité, revue à l'ajout |
| Adoption faible (« mon script marche ») | Duplication persistante | Migration accompagnée, gains mesurés et publiés |
| L'interface graphique dérive et devient un second produit | Deux modèles divergents, double maintenance | Façade stricte : modèle de config unique, équivalence YAML ↔ interface graphique testée (F10) |
| Chaque connecteur exige du développement front | Le coût marginal remonte | Formulaires dérivés des schémas déclarés (F8 / NF7), jamais codés en dur |
| L'interface graphique expose credentials et exécutions | Risque de sécurité | Auth + rôles (NF9), secrets non réaffichés (NF8) |
| Sur-abstraction : recréer par symétrie ce que dlt fournit déjà | Complexité gratuite, code mort | Règle : on n'introduit une classe que quand un besoin concret l'exige (cf. 5.2) |
| Les options d'une destination varient fortement d'une cible à l'autre | Configuration qui fuit | Noyau commun validé (dataset, write disposition, staging) + bloc d'options spécifiques passé tel quel à dlt |

---

## 10. Décisions à trancher avant M0

1. **Destination de référence** en développement : DuckDB confirmé ?
2. **Destinations à livrer en M1** : lesquelles parmi BigQuery, Snowflake, Postgres, Filesystem ?
3. **Gestion des secrets** : variables d'environnement, Vault, ou secret manager cloud ?
4. **Orchestration** : Airflow, Dagster, ou cron dans un premier temps ?
5. **Périmètre exact de la v1** : les trois sources, ou démarrer sur SQL seul ?
6. **Persistance des pipelines** : le YAML reste-t-il la source de vérité (versionnée en Git), ou une base devient-elle le référentiel dès que l'interface graphique écrit ? *Décision structurante : elle conditionne F10 et le fonctionnement de M3.*
7. **Nature de l'interface graphique** : application web servie par une API du moteur, ou outil léger local ? Et qui l'utilise — équipe data seule, ou métier ?
