"""Détection automatique de l'encodage des fichiers source.

Utilise ``charset_normalizer`` pour analyser un échantillon du fichier et
retourner l'encodage le plus probable.  Utilisé par ``error_suggestions``
pour corriger automatiquement les pipelines qui échouent avec
``UnicodeDecodeError``.
"""

from __future__ import annotations

import glob as _glob
import logging
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

logger = logging.getLogger(__name__)

# Taille maximale de l'échantillon à lire pour la détection (32 Ko).
_SAMPLE_SIZE = 32_768

# Encodage de secours quand la détection échoue ou que le fichier est
# inaccessible (le plus courant pour les fichiers français).
_FALLBACK_ENCODING = "latin-1"


def _resolve_local_path(bucket_url: str, file_glob: str | None = None) -> Path | None:
    """Résout un ``bucket_url`` local en chemin fichier concret.

    Supporte les formes :
    - ``file:///C:/data/exports/data.csv``   (fichier direct)
    - ``file:///C:/data/exports/``           (dossier — on cherche le premier fichier)
    - ``C:/data/exports/data.csv``           (chemin brut sans schéma)
    - ``./data/exports/``                    (relatif)

    Retourne ``None`` si le chemin est un bucket cloud (s3://, gs://, az://)
    ou si aucun fichier n'est trouvé.
    """
    from app.engine.sources.filesystem_source import (
        find_local_source_file,
        local_dir_from_bucket_url,
        local_path_from_bucket_url,
    )

    path = local_path_from_bucket_url(bucket_url)
    if path is None:
        return None

    if path.is_file():
        return path

    folder = local_dir_from_bucket_url(bucket_url)
    if folder and folder.is_dir():
        matched = find_local_source_file(bucket_url, file_glob=file_glob)
        if matched and matched.is_file():
            return matched
        pattern = file_glob or "**/*.csv"
        try:
            matches = sorted(folder.glob(pattern))
            if matches:
                return matches[0]
            any_files = sorted([p for p in folder.iterdir() if p.is_file()])
            if any_files:
                return any_files[0]
        except OSError:
            pass

    return None


def detect_file_encoding(
    bucket_url: str,
    file_glob: str | None = None,
    *,
    fallback: str = _FALLBACK_ENCODING,
) -> str:
    """Détecte l'encodage d'un fichier source.

    Parameters
    ----------
    bucket_url:
        URL ou chemin du bucket/dossier/fichier source.
    file_glob:
        Motif glob optionnel pour trouver le fichier dans un dossier.
    fallback:
        Encodage de secours si la détection échoue.

    Returns
    -------
    str
        L'encodage détecté (ex: ``latin-1``, ``cp1252``, ``windows-1252``).
        Retourne *fallback* si le fichier est inaccessible ou la détection
        échoue.
    """
    local_path = _resolve_local_path(bucket_url, file_glob)
    if local_path is None:
        logger.debug(
            "Impossible de résoudre un chemin local pour '%s' — fallback %s",
            bucket_url,
            fallback,
        )
        return fallback

    return detect_encoding_from_path(local_path, fallback=fallback)


def detect_encoding_from_path(
    path: Path,
    *,
    fallback: str = _FALLBACK_ENCODING,
) -> str:
    """Détecte l'encodage d'un fichier local.

    Lit les premiers ``_SAMPLE_SIZE`` octets et utilise
    ``charset_normalizer`` pour déterminer l'encodage.
    """
    try:
        sample = path.read_bytes()[:_SAMPLE_SIZE]
    except OSError as exc:
        logger.warning("Impossible de lire '%s' pour détecter l'encodage : %s", path, exc)
        return fallback

    if not sample:
        return fallback

    try:
        from charset_normalizer import from_bytes

        result = from_bytes(sample)
        best = result.best()
        if best is None:
            logger.debug("charset_normalizer n'a pas pu déterminer l'encodage de '%s'", path)
            return fallback

        detected = best.encoding
        confidence = best.encoding_aliases  # informational

        # Normaliser les alias courants
        normalized = _normalize_encoding_name(detected, sample=sample)
        logger.info(
            "Encodage détecté pour '%s' : %s (brut: %s)",
            path,
            normalized,
            detected,
        )
        return normalized

    except ImportError:
        logger.warning("charset_normalizer n'est pas installé — fallback %s", fallback)
        return fallback
    except Exception as exc:  # noqa: BLE001
        logger.warning("Erreur de détection d'encodage pour '%s' : %s", path, exc)
        return fallback


def _normalize_encoding_name(name: str, sample: bytes | None = None) -> str:
    """Normalise le nom d'encodage pour les cas courants.

    ``charset_normalizer`` peut retourner des noms variés comme
    ``iso-8859-1``, ``windows-1252``, ``cp1252``, ``mac_latin2``, etc.
    On normalise vers les noms les plus courants et reconnus par Python.
    Si le détecteur retourne 'ascii' mais que le fichier contient des bytes
    > 127, on le traite comme latin-1 (très courant pour les CSV français).
    """
    lower = name.lower().replace("-", "").replace("_", "")

    # ISO-8859-1 / latin-1
    if lower in ("iso88591", "latin1", "l1", "iso885915", "latin9"):
        return "latin-1"

    # Mac extensions qui correspondent à latin-1 / iso-8859-x
    if lower in ("maclatin2", "maclatin1", "maccenteuro", "macce", "iso88592", "latin2", "l2"):
        return "latin-1"

    # Windows-1252 / cp1252 / cp1250 / cp1254
    if lower in ("windows1252", "cp1252", "windows1250", "cp1250", "cp1254"):
        return "cp1252"

    # UTF-8 avec BOM
    if lower in ("utf8sig", "utf8bom"):
        return "utf-8-sig"

    # UTF-8 standard
    if lower in ("utf8",):
        return "utf-8"

    # ASCII : si le fichier contient des octets > 0x7F, c'est probablement latin-1
    if lower in ("ascii", "us_ascii", "usascii") and sample is not None:
        if any(b > 0x7F for b in sample):
            return "latin-1"
        return "utf-8"  # ASCII pur = compatible UTF-8

    # Retourner le nom tel quel pour les encodages moins courants
    return name



def detect_encoding_for_config(config: dict[str, Any]) -> str | None:
    """Détecte l'encodage à partir d'une configuration de pipeline.

    Extrait ``bucket_url`` et ``file_glob`` de la config source et
    lance la détection. Retourne ``None`` si la source n'est pas de
    type ``filesystem`` ou si le fichier n'existe pas localement.
    """
    source = config.get("source") if isinstance(config.get("source"), dict) else {}
    if source.get("type") != "filesystem":
        return None

    options = source.get("options") if isinstance(source.get("options"), dict) else {}
    bucket_url = options.get("bucket_url")
    if not bucket_url:
        return None

    file_glob = options.get("file_glob")
    local_path = _resolve_local_path(bucket_url, file_glob)
    if local_path is None or not local_path.is_file():
        return None
    return detect_encoding_from_path(local_path, fallback=_FALLBACK_ENCODING)


def detect_csv_delimiter(
    bucket_url: str,
    file_glob: str | None = None,
    *,
    encoding: str = "utf-8",
) -> str:
    """Détecte automatiquement le séparateur CSV (; , \\t |) sur les premières lignes."""
    path = _resolve_local_path(bucket_url, file_glob)
    if path is None or not path.is_file():
        return ","

    try:
        content = ""
        encs = [encoding, "utf-8", "latin-1", "cp1252"]
        for enc in encs:
            try:
                content = path.read_text(encoding=enc, errors="ignore")[:4096]
                if content:
                    break
            except Exception:
                continue

        if not content:
            return ","

        lines = [line.strip() for line in content.splitlines() if line.strip()][:5]
        if not lines:
            return ","

        header = lines[0]
        candidates = {";": header.count(";"), "\t": header.count("\t"), ",": header.count(","), "|": header.count("|")}
        best_sep = max(candidates, key=candidates.get)
        if candidates[best_sep] > 0:
            return best_sep

    except Exception:
        pass

    return ","


def inspect_csv_headers(
    bucket_url: str,
    file_glob: str | None = None,
    *,
    encoding: str = "utf-8",
    delimiter: str | None = None,
) -> tuple[str, list[str]]:
    """Retourne (délimiteur_détecté, liste_des_colonnes_du_header)."""
    sep = delimiter or detect_csv_delimiter(bucket_url, file_glob, encoding=encoding)
    path = _resolve_local_path(bucket_url, file_glob)
    if path is None or not path.is_file():
        return sep, []

    try:
        import csv

        content = ""
        encs = [encoding, "utf-8", "latin-1", "cp1252"]
        for enc in encs:
            try:
                content = path.read_text(encoding=enc, errors="ignore")[:8192]
                if content:
                    break
            except Exception:
                continue

        if not content:
            return sep, []

        lines = [line for line in content.splitlines() if line.strip()]
        if not lines:
            return sep, []

        reader = csv.reader(lines, delimiter=sep)
        headers = next(reader, [])
        cleaned = [h.strip().strip('"').strip("'") for h in headers if h.strip()]
        return sep, cleaned
    except Exception:
        return sep, []
