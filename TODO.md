# TODO.md — Actions & Choix de Configuration

Ce fichier consigne les choix par defaut, les placeholders utilises pour les tests et les actions necessaires pour la mise en production.

---

## 1. Secrets et Connexions de Destination

| Parametre | Valeur de Test / Placeholder | Action Requise |
| :--- | :--- | :--- |
| `POSTGRESQL_PASSWORD` | `${POSTGRESQL_PASSWORD}` / `0000` | Definir la variable dans le fichier `.env` ou l'environnement systeme avec le mot de passe reel du cluster Postgres cible. |
| `PG_CONNECTION_STRING` | `postgresql://postgres:0000@localhost:5432/postgres` | Verifier l'hote (`localhost`), le port (`5432`) et le nom de la base (`postgres`) selon votre configuration locale/distante. |
| `MSSQL_PASSWORD` | `${MSSQL_PASSWORD}` | A renseigner si ingestion depuis/vers Microsoft SQL Server. |
| `DB_PASSWORD` | `${DB_PASSWORD}` | Variable generique pour bases relationnelles. |
| `ANONYMIZATION_SALT` | `d2385aa4536ad243edc97606d818c18e4fd819c7eadba487281e6ccb3e9e8fba` | Cle secrete de salage pour le hachage SHA-256 (RGPD). A renouveler/securiser en production. |

---

## 2. Jeux de Donnees de Test

Pour les tests de robustesse et les simulations end-to-end, les fichiers de test suivants ont ete crees et restent disponibles dans `C:/data/` :
- `C:/data/simple.csv` (10 lignes UTF-8, delimiteur `;`)
- `C:/data/edge_cases.csv` (10 lignes avec valeurs nulles, formats de dates varies, caracteres accentues, delimiteur `;`)
- `C:/data/latin1.csv` (4 lignes encodees en CP1252 / Latin-1 avec caracteres accentues)
- `C:/data/merge_v1.csv` & `C:/data/merge_v2.csv` (jeux de donnees pour tests SCD2 et evolution dynamique de schema)

---

## 3. Dependances & Environnement

- **Moteur dlt** : Utilisation de `abort_packages()` (compatibilite dlt >= 1.30 avec fallback `drop_pending_packages()` pour les versions anterieures).
- **Pilotes SQL** : `psycopg2-binary>=2.9` et `sqlalchemy>=2.0` installes et operationnels dans l'environnement virtuel.
