# Moteur générique d'ingestion

Un moteur écrit une fois, des pipelines livrés en configuration. Le coût
marginal d'un nouveau flux passe de ~150 lignes de Python à un bloc YAML — ou à
un formulaire.

Cadrage fonctionnel : [BUSINESS_INTENT.md](BUSINESS_INTENT.md).

---

## Démarrer

```bash
cd backend && python -m venv .venv && ./.venv/Scripts/python.exe -m pip install -e ".[dev]"
```

Lancer l'API :

```bash
cd backend && ./.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8123
```

Lancer la console, dans un second terminal :

```bash
npm run dev --prefix frontend
```

L'interface est sur http://localhost:5173, la documentation OpenAPI sur
http://localhost:8123/docs. Le proxy Vite redirige `/api` vers le backend : si
vous changez son port, ajustez `frontend/vite.config.ts`.

Tests :

```bash
cd backend && ./.venv/Scripts/python.exe -m pytest --cov=app
```

---

## Architecture

Quatre couches, dépendances orientées vers l'intérieur : l'API connaît les
services, les services connaissent le moteur et les repositories, le moteur ne
connaît ni HTTP ni base de données.

```
frontend/          React + TypeScript. Formulaires dérivés du catalogue.
backend/app/
  api/             Routers FastAPI, DTO, traduction des erreurs en HTTP.
  services/        Orchestration : valider, persister, exécuter.
  repositories/    Accès SQLAlchemy. Seule couche qui écrit du SQL.
  domain/          Entités persistées.
  engine/          Le moteur. Aucune dépendance à FastAPI.
    sources/       BaseSource + SQL / REST / Filesystem + SOURCE_REGISTRY
    destinations/  Résolveur config → factory dlt
    pipeline.py    GenericPipeline : compose et exécute
```

### Sources et destinations ne sont pas symétriques

C'est le choix structurant du projet, et il est délibéré.

Les **sources** ont une hiérarchie de classes (`BaseSource`) parce que dlt
expose ses capacités d'extraction via des helpers hétérogènes — `sql_database()`
prend des credentials et des tables, `rest_api_source()` un dictionnaire,
`filesystem()` renvoie une *resource* qu'il faut encore composer. Les unifier
apporte quelque chose.

Les **destinations** n'en ont pas. dlt fournit déjà une abstraction homogène
(`dlt.destinations.duckdb(...)`, `.bigquery(...)`) : toutes s'instancient avec
des credentials et quelques options. Une hiérarchie parallèle n'ajouterait
aucun comportement, seulement de l'indirection. On utilise donc un **résolveur**
— une fonction `config → factory dlt`.

Autres asymétries qui découlent de dlt : les *hints* (`write_disposition`,
`primary_key`, incrémental) sont des propriétés des resources, donc de la
source ; et la destination est un **paramètre** de `dlt.pipeline()`, une seule
par pipeline.

La cible reste malgré tout entièrement interchangeable — parce qu'elle est une
donnée de configuration, pas parce qu'elle serait un miroir de la source.

### Ajouter un connecteur

```python
@register_source
class KafkaSource(BaseSource):
    type_name = "kafka"
    label = "Kafka"

    @classmethod
    def option_schema(cls):
        return (OptionField(name="brokers", label="Brokers", required=True),)

    def _build(self, options):
        return ...  # une DltSource
```

Rien d'autre à modifier. Le type devient disponible en YAML, dans l'API, et
**ses champs apparaissent dans le formulaire** — parce que l'interface est
générée à partir de `option_schema()`, jamais codée en dur par connecteur.

### Une seule configuration, trois façades

YAML, API Python (`GenericPipeline.from_dict`) et interface graphique
produisent le même `PipelineConfig`. L'export YAML est la réciproque exacte de
l'import ; un test le vérifie. C'est ce qui empêche l'interface de devenir un
second produit divergent.

---

## Secrets

Un secret ne s'écrit pas dans la configuration. On y met une référence,
résolue au moment du run :

```yaml
connection_string: postgresql://user:${PG_PASSWORD}@host:5432/base
```

Les champs marqués `secret=True` ne ressortent jamais de l'API : ils sont
remplacés par un masque, et le service restaure la valeur stockée quand le
formulaire renvoie ce masque.

Le champ de saisie distingue explicitement les deux modes. En mode référence,
la console demande au serveur si la variable est définie — sans jamais en
recevoir la valeur — et prévient avant le run plutôt qu'après. En mode valeur
directe, elle annonce que le secret ressortira en clair à l'export.

La page « Fichier YAML » affiche en plus un audit du référentiel : secrets
littéraux (avertissement) et références vers des variables absentes (erreur).

> **Limite connue.** L'export YAML reste un dump fidèle — nécessaire pour que
> l'aller-retour import/export soit exact. Il ressort donc en clair ce qui a
> été stocké en clair ; l'audit le signale, il ne l'empêche pas. Le jour où le
> référentiel devra accueillir des credentials littéraux, il faudra brancher un
> gestionnaire de secrets (Vault, secret manager cloud) — seule la fonction
> `engine/secrets.py` changera.

## Découverte

Une source peut déclarer qu'elle sait s'explorer :

```python
supports_discovery = True
discovery_target = "table_names"   # l'option que les résultats remplissent
discovery_label = "Lister les tables"
```

La console affiche alors un bouton et des cases à cocher à la place de la
saisie libre. `discovery_target = None` rend la liste informative — c'est le
cas des fichiers, où elle sert à vérifier que le motif attrape bien ce qu'on
croit. Un connecteur qui ne déclare rien garde la saisie libre, sans code
frontend supplémentaire.

---

## État et suites

Livré : le socle (M0), les trois sources et cinq destinations (M1), la console
avec formulaires dynamiques, test de connexion, runs et historique (M3).
57 tests, 89 % de couverture sur le moteur et l'API.

Reste à décider avant la mise en production — voir la section 10 du document de
cadrage :

- **Persistance** : le YAML versionné en Git reste-t-il la source de vérité, ou
  la base devient-elle le référentiel dès que l'interface écrit ?
- **Authentification** : la console déclenche des exécutions et manipule des
  credentials. NF9 (auth + rôles) n'est pas implémentée.
- **Exécution** : les runs tournent dans le processus API. Pour plusieurs
  workers, `services/run_service.py` bascule vers une file — c'est le seul
  fichier concerné.
- **Migrations** : le schéma est créé par `create_all`. Alembic dès que le
  schéma devra évoluer sans perdre de données.
