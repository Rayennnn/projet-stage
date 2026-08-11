# Rapport d'Architecture — Moteur d'Ingestion Piloté par Agents

**Projet** : `dlt_hub_generic`
**Auteur** : [Votre nom]
**Encadrant** : [Nom de l'encadrant]
**Établissement** : [Nom de l'établissement]
**Période de stage** : [Dates]

---

## 1. Contexte et Objectif

Ce projet porte sur la conception et l'implémentation d'un **moteur d'ingestion de données générique**, piloté par un agent LLM, permettant de créer des pipelines de données depuis une description en langage naturel.

L'enjeu principal était de produire un système **extensible sans modification du noyau applicatif** : ajouter une nouvelle source de données ou une nouvelle destination ne doit nécessiter l'écriture que d'un seul connecteur isolé, sans toucher au reste du code.

### Problématique

> Comment construire un moteur d'ingestion capable de s'adapter à des sources et des destinations hétérogènes tout en restant pilotable par un agent IA qui génère des configurations depuis des descriptions en langage naturel ?

---

## 2. Architecture Générale

### 2.1 Vue en couches

Le projet suit une **architecture en couches orientées vers l'intérieur** (inspirée de l'architecture hexagonale) :

```
┌─────────────────────────────────────────────────────────┐
│  Présentation (FastAPI + React/TypeScript)               │
│  Routes NL-Pipelines, CRUD Pipelines, Runs              │
├─────────────────────────────────────────────────────────┤
│  Application (Services)                                  │
│  NLPipelineService (LangGraph) · PipelineService        │
├─────────────────────────────────────────────────────────┤
│  Domaine                                                 │
│  PipelineConfig · NLPipelineState · Règles métier       │
├─────────────────────────────────────────────────────────┤
│  Infrastructure (Adaptateurs)                            │
│  Sources (SQL, REST, Filesystem) · Destinations (DuckDB) │
│  Anonymisation · Sérialisation YAML · Persistance SQLite │
└─────────────────────────────────────────────────────────┘
```

### 2.2 Modèle de configuration unique

Le noyau de l'architecture est le modèle **`PipelineConfig`**, une structure Pydantic qui sert de contrat entre toutes les couches :

- Le **frontend** l'affiche et la soumet.
- L'**agent LLM** la génère et la corrige.
- Le **moteur d'ingestion** l'exécute.
- La **base de données** la persiste en JSON.

Ce choix d'un modèle unique évite la multiplication de DTO et garantit que toute modification de la structure se propage immédiatement à toutes les couches via la validation Pydantic.

---

## 3. Choix Architecturaux Structurants

### 3.1 Asymétrie Source / Destination

Les sources et les destinations ne sont pas symétriques dans le système :

| Dimension               | Sources                     | Destinations             |
|-------------------------|-----------------------------|--------------------------|
| **Extension**           | Registry (`@register_source`) | Factory / Resolver     |
| **Découverte**          | Oui (liste des tables/assets) | Non applicable         |
| **Options dynamiques**  | Catalogue complet via API   | Options statiques fixées |
| **Quantité prévue**     | 3 initiales, extensibles    | 2 initiales (DuckDB, BQ) |

**Justification** : les sources sont le point d'extension principal du système. La nature "pull" des sources nécessite une découverte et une configuration riche. Les destinations sont peu nombreuses et relativement stables : une Factory simple suffit.

### 3.2 Extensibilité par Registry

```python
# Ajouter une nouvelle source = écrire une classe + un décorateur
@register_source("mongodb")
class MongoDBSource(BaseSource):
    ...
```

L'ajout d'un connecteur MongoDB, Kafka ou S3 ne nécessite **aucune modification** des routes, services ou du frontend. Le catalogue est découvert automatiquement au démarrage de l'application.

### 3.3 Séparation stricte des secrets

Les secrets (mots de passe, tokens API) sont :
1. Chiffrés en base de données via Fernet (AES-128-CBC).
2. Remplacés par un masque `***` dans toutes les réponses API (jamais renvoyés au frontend).
3. Réinjectés de manière transparente lors de l'exécution du pipeline.

Ce pattern garantit la conformité à l'exigence **NF8** (secrets non réaffichés) même lors des opérations de mise à jour.

---

## 4. Agent LangGraph et Validation Humaine (HIL)

### 4.1 Graphe d'états de l'agent

L'agent de génération de pipelines est implémenté avec **LangGraph** selon le graphe suivant :

```
[START]
   │
   ▼
[extract]         ← Appel LLM : description → JSON structuré
   │
   ▼
[validate]        ← Validation Pydantic + règles métier
   │
   ├── erreurs ──► [correct] ──► [validate] (boucle auto-correction, max 3 tours)
   │
   ▼
[human_approval]  ← Interruption : attente de l'opérateur humain
   │
   ├── reject ──► [END] (configuration rejetée)
   │
   ▼
[finalize]        ← Assemblage du YAML et de la réponse finale
   │
   ▼
[END]
```

### 4.2 Mécanisme d'interruption (Human-in-the-Loop)

Le nœud `human_approval` utilise la primitive `interrupt()` de LangGraph pour suspendre le graphe et retourner la main au backend. L'état est **persisté dans SQLite** via `SqliteSaver`, ce qui permet de reprendre l'exécution sur le même `thread_id` après validation humaine.

**Flux d'approbation complet** :

```
Frontend ──POST /chat──────────────► Backend
                                        │ run_until_complete() → {__interrupt__: [...]}
Backend ──approval_required: true ──► Frontend
Frontend (UI: carte d'approbation)
Frontend ──POST /approve (approve)──► Backend
                                        │ resume_approval(decision="approve")
Backend ──approved: true ────────────► Frontend
Frontend (boutons Tester/Enregistrer/Lancer actifs)
```

### 4.3 Auto-correction en boucle

Si la validation Pydantic échoue, le graphe renvoie les erreurs au LLM via le nœud `correct`. Ce cycle se répète jusqu'à 3 fois avant de rendre la main à l'utilisateur avec les champs manquants. Cela réduit significativement le nombre de tours de conversation nécessaires pour obtenir une configuration valide.

---

## 5. API et Contrats

### 5.1 Endpoints principaux

| Méthode | Endpoint                   | Description                                    |
|---------|----------------------------|------------------------------------------------|
| `GET`   | `/api/catalog`             | Catalogue des sources et destinations          |
| `POST`  | `/api/pipelines`           | Créer un pipeline                              |
| `PUT`   | `/api/pipelines/{id}`      | Mettre à jour un pipeline                      |
| `POST`  | `/api/nl-pipelines/generate` | Générer un pipeline depuis une description   |
| `POST`  | `/api/nl-pipelines/chat`   | Tour de chat conversationnel                   |
| `POST`  | `/api/nl-pipelines/approve` | Valider/rejeter la config (reprise HIL)       |
| `POST`  | `/api/pipelines/{id}/runs` | Déclencher un run d'ingestion                  |

### 5.2 Réponse d'état HIL

```json
{
  "config": { ... },
  "yaml": "...",
  "missing_fields": [],
  "approval_required": true,
  "approved": null
}
```

---

## 6. Tests et Qualité

La suite de tests couvre :

- **Tests unitaires** : adaptateurs, anonymisation, moteur de règles
- **Tests d'intégration API** : tous les endpoints CRUD, runs, YAML import/export
- **Tests HIL** : interruption du graphe LangGraph et reprise avec approbation
- **Couverture** : > 85 tests sur l'ensemble du backend

```bash
cd backend && ./.venv/Scripts/python.exe -m pytest -v
```

---

## 7. Pistes d'Amélioration Futures

### 7.1 Gestion externalisée des secrets (priorité haute)

La solution actuelle chiffre les secrets localement avec une clé stockée dans l'environnement. En production, il serait préférable d'intégrer un vault (HashiCorp Vault, AWS Secrets Manager, Azure Key Vault) pour :
- Rotation automatique des secrets.
- Audit complet des accès.
- Absence totale de secrets dans la base de données applicative.

### 7.2 Scalabilité des workers d'ingestion

Les runs d'ingestion s'exécutent actuellement dans des threads Python via `ThreadPoolExecutor`. Pour des volumes importants, une architecture de workers distribués (Celery + Redis, ou Temporal) permettrait :
- La parallélisation de N pipelines simultanément.
- La résilience aux pannes (retry automatique, checkpointing).
- Un monitoring granulaire des tâches.

### 7.3 Enrichissement du catalogue de sources

Le système est conçu pour accueillir de nouveaux connecteurs sans refactoring. Les sources prioritaires identifiées :
- **Apache Kafka** (streaming)
- **Amazon S3 / Azure Blob Storage** (fichiers cloud)
- **MongoDB** (NoSQL)
- **Salesforce / HubSpot** (CRM via API)

### 7.4 Interface de monitoring des runs

L'interface actuelle affiche l'état des runs mais ne fournit pas de vue temps réel des métriques d'ingestion (débit, lignes par seconde, progression). L'intégration de WebSockets ou Server-Sent Events permettrait une expérience de monitoring plus riche.

---

## 8. Conclusion

Le projet `dlt_hub_generic` démontre qu'il est possible de construire un moteur d'ingestion de données générique et extensible en combinant :
- Une **architecture hexagonale** pour l'isolation des connecteurs.
- Un **agent LLM avec auto-correction** pour réduire la friction de configuration.
- Un **cycle Human-in-the-Loop** via LangGraph pour garantir la validation humaine des configurations générées.
- Un **frontend conversationnel** React pour rendre l'outil accessible aux équipes non-techniques.

L'ensemble repose sur des fondations solides (FastAPI, Pydantic, dlt, LangGraph) qui permettront d'étendre le système sans remise en cause architecturale.
