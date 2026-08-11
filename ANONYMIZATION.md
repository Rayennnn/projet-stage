# Adaptateur d'Anonymisation — Documentation Technique

> **Conformité PII / RGPD** — Module `app.adapters.anonymization`

---

## Vue d'ensemble

L'adaptateur d'anonymisation est un composant transversal du moteur d'ingestion `dlt_hub_generic`. Il est appliqué **avant** l'écriture en destination afin de garantir que les données à caractère personnel (PII) ne soient jamais stockées en clair dans les datasets cibles.

Il est configuré dans la section `source.hints.anonymization` du modèle `PipelineConfig` et s'intègre de manière transparente dans la `GenericPipeline`, sans modifier les connecteurs sources.

---

## Stratégies supportées

### 1. `hash_fields` — Hachage cryptographique

**Usage recommandé** : identifiants métier à croiser (e-mails, numéros de téléphone, identifiants utilisateurs).

```yaml
hints:
  anonymization:
    strategy: hash_fields
    fields:
      - email
      - phone_number
    salt: "mon_sel_secret_optionnel"
```

**Implémentation** :

- Algorithme : **SHA-256** avec sel (HMAC-SHA256).
- Le sel peut être fourni directement dans la configuration ou via la variable d'environnement `ANONYMIZATION_SALT`.
- La priorité est : `config.salt` > `env.ANONYMIZATION_SALT` > `""` (pas de sel, non recommandé en production).
- Le résultat est un digest hexadécimal de 64 caractères, non réversible.

**Exemple** :

| Valeur originale   | Valeur hachée (extrait)                      |
|--------------------|----------------------------------------------|
| `alice@example.com`| `a3f5c2...d8b1` (64 caractères hex)          |
| `+33612345678`     | `7d9e1a...c4f2`                              |

---

### 2. `mask_fields` — Masquage fort

**Usage recommandé** : données à conserver structurellement mais devant être illisibles (ex. : mots de passe legacy, numéros de carte).

```yaml
hints:
  anonymization:
    strategy: mask_fields
    fields:
      - password_hash
      - card_number
```

**Implémentation** :

- Remplace la valeur du champ par la chaîne littérale `***`.
- S'applique quel que soit le type de la valeur d'origine (string, int, bool, etc.).
- La valeur résultante est toujours une `str`, ce qui peut nécessiter une adaptation du schéma cible.

---

### 3. `drop_fields` — Suppression physique

**Usage recommandé** : données inutiles à la destination et devant être complètement exclues (ex. : données biométriques brutes, champs sensibles hors périmètre métier).

```yaml
hints:
  anonymization:
    strategy: drop_fields
    fields:
      - biometric_raw
      - ssn
```

**Implémentation** :

- Le champ est **supprimé physiquement** de l'enregistrement JSON avant toute sérialisation ou écriture.
- La colonne correspondante ne sera **pas créée** dans la table de destination si elle était absente d'enregistrements précédents.
- Cette stratégie offre la protection la plus forte en termes de minimisation des données (principe RGPD).

---

## Gestion du sel

Le sel cryptographique renforce l'irréversibilité des hachages et empêche les attaques par dictionnaire.

| Source de configuration   | Priorité | Format              |
|---------------------------|----------|---------------------|
| `config.salt`             | 1 (max)  | Chaîne UTF-8        |
| `ANONYMIZATION_SALT` (env)| 2        | Chaîne UTF-8        |
| Aucun                     | 3 (min)  | `""` (non sécurisé) |

> **⚠️ Avertissement** : L'utilisation d'un sel vide (`""`) est **fortement déconseillée en production**. Elle rend les hachages identiques entre pipelines et potentiellement réversibles par table arc-en-ciel.

---

## Limitations connues

| Limitation | Description | Contournement |
|---|---|---|
| **Non récursif** | La stratégie ne s'applique qu'au premier niveau de l'objet JSON. Les champs imbriqués dans des sous-objets ne sont **pas** traités. | Aplatir la structure avant ingestion via une transformation source, ou étendre `_anonymize_record`. |
| **Type coercion (`mask`)** | Le masquage convertit toujours la valeur en `str`, quel que soit le type original. | Adapter le schéma cible ou utiliser `drop_fields` si le type doit être préservé. |
| **Pas de rotation de sel** | Changer le sel invalide tous les hachages existants, rendant les jointures impossibles. | Versionner le sel et maintenir une table de mapping si la rotation est nécessaire. |
| **Audit non intégré** | Les transformations ne génèrent pas de log d'audit persistant par défaut. | Activer le logging Python sur le logger `anonymization` pour tracer les champs modifiés. |

---

## Exemple complet de configuration

```yaml
# pipelines.yml — extrait
pipelines:
  - name: clients_anonymises
    description: Ingestion des clients avec masquage RGPD
    source:
      type: rest_api
      options:
        base_url: "https://crm.internal/api"
        endpoint: "/customers"
      hints:
        write_disposition: merge
        primary_key: [id]
        anonymization:
          strategy: hash_fields
          fields:
            - email
            - phone
    destination:
      type: duckdb
      dataset_name: crm_anonymised
```

---

## Référence API interne

```python
from app.adapters.anonymization import AnonymizationAdapter

adapter = AnonymizationAdapter(
    strategy="hash_fields",
    fields=["email", "phone"],
    salt="mon_sel_secret"
)

record = {"id": 1, "email": "alice@example.com", "phone": "+33612345678", "name": "Alice"}
anonymized = adapter.transform(record)
# {"id": 1, "email": "a3f5c2...d8b1", "phone": "7d9e1a...c4f2", "name": "Alice"}
```
