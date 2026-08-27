"""Interception et anonymisation des secrets dans les messages du chat."""

import re

# Trouve les schémas d'URI de type base de données avec des mots de passe.
# Ex: postgresql://user:password@host:port/db
_URI_PATTERN = re.compile(
    r'(?P<scheme>[a-zA-Z0-9+.-]+)://(?P<user>[^:]+):(?P<password>[^@]+)@(?P<hostportpath>[^\s]+)'
)

# Trouve les assignations de variables directes avec mot de passe/token
# Ex: PG_PASSWORD=supersecret123
_ENV_PATTERN = re.compile(
    r'(?P<key>[A-Z0-9_]*?(?:PASSWORD|SECRET|TOKEN|KEY|PWD|CREDENTIALS)[A-Z0-9_]*)\s*=\s*(?P<value>[^\s]+)',
    re.IGNORECASE
)

def scrub_secrets(message: str) -> tuple[str, dict[str, str]]:
    """Cherche des mots de passe dans le texte, les masque et les retourne.

    Args:
        message: Le message brut de l'utilisateur.

    Returns:
        Un tuple contenant :
        - Le message avec les mots de passe masqués (ex: `***` ou `${KEY}`)
        - Un dictionnaire des secrets trouvés (clé -> valeur réelle)
    """
    secrets: dict[str, str] = {}
    scrubbed = message

    # Étape 1 : Nettoyer les assignations directes (ex: PG_PASSWORD=1234)
    def env_replacer(match: re.Match) -> str:
        key = match.group("key").upper()
        value = match.group("value")
        if value.startswith("${") and value.endswith("}"):
            return match.group(0)
        secrets[key] = value
        # On remplace la valeur par une référence de variable pour le prompt
        return f"{key}=${{{key}}}"

    scrubbed = _ENV_PATTERN.sub(env_replacer, scrubbed)

    # Étape 2 : Nettoyer les URL de connexion (ex: postgresql://user:pass@host)
    def uri_replacer(match: re.Match) -> str:
        scheme = match.group("scheme")
        password = match.group("password")
        if password.startswith("${") and password.endswith("}"):
            return match.group(0)
        
        # On génère un nom de variable basé sur le type de base de données
        # ex: postgresql -> DB_PASSWORD
        base_scheme = scheme.split('+')[0].upper()
        if base_scheme in ("POSTGRESQL", "POSTGRES", "MYSQL", "MSSQL", "ORACLE", "SNOWFLAKE", "DUCKDB"):
            key = f"{base_scheme}_PASSWORD"
        else:
            key = "DB_PASSWORD"
            
        # S'il y a plusieurs mots de passe, on ajoute un suffixe numérique
        original_key = key
        counter = 1
        while key in secrets and secrets[key] != password:
            counter += 1
            key = f"{original_key}_{counter}"
            
        secrets[key] = password
        
        # On remplace le mot de passe par la référence de variable
        return f"{match.group('scheme')}://{match.group('user')}:${{{key}}}@{match.group('hostportpath')}"

    scrubbed = _URI_PATTERN.sub(uri_replacer, scrubbed)

    return scrubbed, secrets
