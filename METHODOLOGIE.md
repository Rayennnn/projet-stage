# METHODOLOGIE.md — Standardisation & Déterminisme de Génération

Ce document définit les règles strictes, minimalistes et déterministes à appliquer lors de la génération ou la modification de tout pipeline dlt dans ce projet.

---

## 1. Principes Absolus de Génération

1. **Zéro Improvisation & Minimalisme Strict** : Ne jamais ajouter de configuration, option, paramètre de performance ou adapter non explicitement demandé dans le prompt utilisateur ou strictement obligatoire pour la validation.
2. **Pas d'Options Superflues par Défaut** :
   - file_glob : **STRICTEMENT INTERDIT** par défaut. Ne JAMAIS configurer file_glob automatiquement sauf si l'utilisateur demande explicitement un motif glob/wildcard dans son message.
   - bucket_url : Exiger le chemin complet ou l'URL du dossier/fichier. Si l'utilisateur ne fournit qu'un nom de fichier (ex: clients.csv) sans chemin d'accès, lui demander de préciser le bucket_url.
   - encoding : Ne spécifier que si l'utilisateur l'indique ou si l'auto-détection la requiert.
   - delimiter : Ne spécifier que s'il est mentionné ou s'il diffère du délimiteur par défaut ,.
   - incremental / cursor_path : Ne jamais générer en mode  ppend ou 
eplace sauf demande explicite.
   -  dapters ( nonymize, ilter) : **INTERDITS** sauf demande explicite du prompt.
3. **Structure Standard et Stable** :
   - Nom de pipeline : snake_case explicite (load_<table/source>_to_<destination>).
   - Nom de resource : dérivé uniquement du 	able_name ou de la source.
   - Routage des variables : connection_string toujours placée dans destination.options pour les bases relationnelles cibles (PostgreSQL, MySQL, SQL Server).

---

## 2. Matrice des Paramètres dlt par Source/Destination

### A. Source Filesystem (filesystem)
- **Obligatoires** : bucket_url, file_format, table_name
- **Optionnels (sur demande uniquement)** : delimiter, encoding, file_glob (uniquement si demandé explicitement avec un motif)
- **Interdits par défaut** :  ws_access_key_id /  ws_secret_access_key (sauf URLs S3)

### B. Source SQL (sql)
- **Obligatoires** : connection_string, 	able_names
- **Interdits** : Disjonction des paramètres host, port, database quand une connection_string complète est donnée.

### C. Source REST API (
est_api)
- **Obligatoires** : ase_url, endpoints
- **Optionnels (sur demande uniquement)** : paginator, page_size, credentials

### D. Destinations (duckdb, postgres, etc.)
- **DuckDB** : database_path (facultatif, défaut en mémoire/local)
- **PostgreSQL** : connection_string (obligatoire, avec format d'environnement ${PG_PASSWORD})

---

## 3. Stratégies d'Écriture par Défaut (write_disposition & load_strategy)

| Besoin Utilisateur | write_disposition | load_strategy | Requis |
| :--- | :--- | :--- | :--- |
| Insertion simple / journalisation | ppend | insert_only | Aucun |
| Remplacement complet / recharge | 
eplace | 	runcate_and_insert | Aucun |
| Mise à jour par identifiant | merge | delete_insert | primary_key |
| Historisation temporelle (SCD2) | merge | scd2 | primary_key |

---

## 4. Checklist Pré-Génération (À vérifier systématiquement)

- [ ] L'URL du fichier local commence-t-elle bien par ile:///C:/... (3 slashs sur Windows) ?
- [ ] La connection_string est-elle bien dans destination.options pour PostgreSQL ?
- [ ] Le champ ile_glob a-t-il bien été omis si le fichier est directement spécifié ?
- [ ] Aucun adaptateur (nonymize, etc.) non demandé n'a-t-il été ajouté ?
- [ ] Les secrets sont-ils bien représentés sous forme ${VARIABLE} sans valeur en clair ?
