"""FilesystemSource — S3, GCS, Azure, local. CSV / Parquet / JSONL.

Seul connecteur des trois où dlt renvoie une *resource* et non une source :
`filesystem()` liste les fichiers, un transformeur les lit. C'est exactement le
genre d'hétérogénéité que `BaseSource` masque.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from dlt.extract.source import DltSource
from dlt.sources.filesystem import filesystem, read_csv, read_jsonl, read_parquet

from app.core.errors import ConfigError
from app.engine.options import OptionField, OptionSchema
from app.engine.sources.base import BaseSource, Discovery, wrap_resource
from app.engine.sources.registry import register_source

_READERS = {"csv": read_csv, "parquet": read_parquet, "jsonl": read_jsonl}
_DEFAULT_GLOB = {"csv": "**/*.csv", "parquet": "**/*.parquet", "jsonl": "**/*.jsonl"}
_FILE_SUFFIXES = {".csv", ".parquet", ".jsonl", ".json", ".txt", ".tsv"}
_WINDOWS_FILE_URL = re.compile(
    r"^file://(?!/)(?P<path>[A-Za-z]:[\\/].*)$"
)
_WINDOWS_FILE_ONE_SLASH = re.compile(
    r"^file:/(?!/)(?P<path>[A-Za-z]:[\\/].*)$"
)
_WINDOWS_DRIVE_PATH = re.compile(r"^[A-Za-z]:/")


def _path_to_file_uri(path: Path) -> str:
    posix = path.expanduser().as_posix()
    if _WINDOWS_DRIVE_PATH.match(posix):
        return "file:///" + posix
    if posix.startswith("//"):
        return "file:" + posix
    return path.expanduser().as_uri()


def normalize_filesystem_bucket_url(url: str) -> str:
    """Normalise un chemin local Windows ou une URL ``file://`` mal formée.

    ``file://C:/data`` est lu par fsspec comme un hôte ``C:`` : aucun fichier
    n'est trouvé. Un chemin ``C:\\data\\file.csv`` n'est pas une URL non plus.
    """
    if not isinstance(url, str):
        return url
    text = url.strip().strip("\"'").replace("\\", "/")
    if _WINDOWS_DRIVE_PATH.match(text):
        return "file:///" + text
    match = _WINDOWS_FILE_URL.match(text) or _WINDOWS_FILE_ONE_SLASH.match(text)
    if match:
        return "file:///" + match.group("path")
    return text


def local_path_from_bucket_url(url: str) -> Path | None:
    """Chemin local (fichier ou dossier) pour un ``bucket_url``, ou None si cloud."""
    if not isinstance(url, str) or not url.strip():
        return None
    normalized = normalize_filesystem_bucket_url(url.strip())
    parsed = urlparse(normalized)
    if parsed.scheme in {"s3", "gs", "az", "abfss", "gcs"}:
        return None
    if parsed.scheme == "file":
        if parsed.netloc and len(parsed.netloc) >= 2 and parsed.netloc[1] == ":":
            raw = unquote(parsed.netloc + parsed.path)
        elif parsed.netloc and parsed.netloc.lower() not in {"", "localhost"}:
            raw = unquote("//" + parsed.netloc + parsed.path)
        else:
            raw = unquote(parsed.path)
        if len(raw) > 2 and raw[0] == "/" and raw[2] == ":":
            raw = raw[1:]
        return Path(raw) if raw else None
    if len(parsed.scheme) == 1 and parsed.scheme.isalpha():
        return Path(normalized)
    if parsed.scheme:
        return None
    return Path(normalized)


def local_dir_from_bucket_url(url: str) -> Path | None:
    """Dossier local correspondant à un ``bucket_url`` ``file://`` ou chemin Windows."""
    path = local_path_from_bucket_url(url)
    if path is None:
        return None
    if path.is_file() or path.suffix.lower() in _FILE_SUFFIXES:
        parent = path.parent
        return parent if parent.exists() else parent
    if path.is_dir():
        return path
    if path.exists():
        return path
    return path.parent if path.suffix.lower() in _FILE_SUFFIXES else path


def split_local_bucket_url(url: str) -> tuple[str, str | None]:
    """Si l'URL pointe vers un fichier, retourne (dossier file:///, nom)."""
    normalized = normalize_filesystem_bucket_url(url)
    path = local_path_from_bucket_url(normalized)
    if path is None:
        return normalized, None
    looks_like_file = path.is_file() or path.suffix.lower() in _FILE_SUFFIXES
    if looks_like_file:
        return _path_to_file_uri(path.parent), path.name
    if path.is_dir() or not path.suffix:
        uri = _path_to_file_uri(path)
        if not uri.endswith("/"):
            uri += "/"
        return uri, None
    return normalized, None


def glob_stem(file_glob: str | None, table_name: str | None = None) -> str:
    """Extrait le nom de fichier / préfixe depuis un motif ou un nom de table."""
    raw = (file_glob or "").strip().replace("\\", "/")
    raw = raw.split("/")[-1] if raw else ""
    raw = raw.replace("**", "").replace("*", "").replace("?", "")
    if "." in raw:
        raw = raw.rsplit(".", 1)[0]
    if raw:
        return raw
    table = (table_name or "").strip()
    if "." in table:
        table = table.rsplit(".", 1)[0]
    return table


def normalize_filesystem_file_glob(file_glob: str | None, file_format: str = "csv") -> str | None:
    """Préfixe ``**/`` et ajoute l'extension si le LLM n'a donné qu'un nom de fichier."""
    if not file_glob or not str(file_glob).strip():
        return None
    text = str(file_glob).strip().strip("\"'").replace("\\", "/")
    if text.startswith(("s3://", "gs://", "az://", "file:")) or re.match(r"^[A-Za-z]:/", text):
        return None
    fmt = (file_format or "csv").lstrip(".")
    if "/" not in text and "**" not in text:
        if "*" not in text and "?" not in text and "." not in text:
            text = f"{text}*.{fmt}"
        text = f"**/{text.lstrip('/')}"
    return text


def find_local_source_file(
    bucket_url: str,
    *,
    file_glob: str | None = None,
    table_name: str | None = None,
    file_format: str = "csv",
) -> Path | None:
    """Trouve un fichier local unique correspondant au glob ou au nom de table."""
    folder = local_dir_from_bucket_url(bucket_url)
    if folder is None or not folder.exists() or not folder.is_dir():
        return None
    fmt = (file_format or "csv").lstrip(".").lower()
    stem = glob_stem(file_glob, table_name).lower()
    try:
        files = [path for path in folder.iterdir() if path.is_file()]
    except OSError:
        return None
    if not files:
        return None
    if stem:
        exact = folder / f"{stem}.{fmt}"
        if exact.is_file():
            return exact
        matching_fmt_files = [path for path in files if path.suffix.lower().lstrip(".") == fmt]
        prefix = [path for path in matching_fmt_files if path.name.lower().startswith(stem)]
        if len(prefix) == 1:
            return prefix[0]
        contains = [path for path in matching_fmt_files if stem in path.stem.lower()]
        if len(contains) == 1:
            return contains[0]
    return None


def resolve_filesystem_file_glob(options: dict[str, Any]) -> str:
    """Glob effectif : fichier local unique si possible, sinon motif normalisé."""
    file_format = str(options.get("file_format") or "csv")
    configured = options.get("file_glob")
    table_name = options.get("table_name")
    bucket = str(options.get("bucket_url") or "")
    match = find_local_source_file(
        bucket,
        file_glob=configured if isinstance(configured, str) else None,
        table_name=table_name if isinstance(table_name, str) else None,
        file_format=file_format,
    )
    if match is not None:
        return f"**/{match.name}"
    if configured and isinstance(configured, str) and configured.strip():
        return normalize_filesystem_file_glob(configured, file_format=file_format) or configured
    return _DEFAULT_GLOB.get(file_format, f"**/*.{file_format}")


def _iter_files(resource: Any) -> Any:
    """Aplatit le listing, que dlt rende les fichiers un par un ou par lots.

    La resource `filesystem` a rendu les deux formes selon les versions ; on
    ne veut pas qu'un changement de packaging casse la découverte.
    """
    for emitted in resource:
        if isinstance(emitted, dict):
            yield emitted
        elif isinstance(emitted, (list, tuple)):
            yield from emitted


@register_source
class FilesystemSource(BaseSource):
    type_name = "filesystem"
    label = "Fichiers"
    description = "Charge des fichiers CSV, Parquet ou JSONL depuis S3, GCS, Azure ou le disque local."

    # Les fichiers trouvés ne remplissent aucune option : ils servent à
    # vérifier que le motif attrape bien ce qu'on croit, avant le premier run.
    supports_discovery = True
    discovery_target = None
    discovery_label = "Voir les fichiers correspondants"

    @classmethod
    def option_schema(cls) -> OptionSchema:
        return (
            OptionField(
                name="bucket_url",
                label="URL du bucket ou dossier",
                type="string",
                required=True,
                placeholder="s3://mon-bucket/exports/  ou  file:///data/exports",
            ),
            OptionField(
                name="file_format",
                label="Format",
                type="select",
                required=True,
                default="csv",
                choices=tuple(_READERS),
            ),
            OptionField(
                name="file_glob",
                label="Motif de fichiers",
                type="string",
                help="Vide = motif par défaut du format choisi (ex. **/*.csv).",
                placeholder="**/*.csv",
            ),
            OptionField(
                name="table_name",
                label="Table cible",
                type="string",
                required=True,
                help="Nom de la table produite dans la destination.",
            ),
            OptionField(
                name="aws_access_key_id",
                label="AWS access key id",
                type="string",
                help="Uniquement pour s3://. Vide = chaîne de credentials par défaut.",
            ),
            OptionField(
                name="aws_secret_access_key",
                label="AWS secret access key",
                type="string",
                secret=True,
                placeholder="${AWS_SECRET_ACCESS_KEY}",
            ),
            OptionField(
                name="encoding",
                label="Encodage des fichiers",
                type="string",
                default="utf-8",
                essential=True,
                help="Encodage (ex. utf-8, latin1, cp1252). Utile pour le CSV.",
            ),
            OptionField(
                name="delimiter",
                label="Séparateur de colonnes",
                type="string",
                default=",",
                essential=True,
                help="Délimiteur pour les fichiers CSV (ex: , ou ; ou \\t).",
            ),
        )

    def _credentials(self, options: dict[str, Any]) -> dict[str, Any] | None:
        key_id = options.get("aws_access_key_id")
        secret = options.get("aws_secret_access_key")
        if key_id and secret:
            return {"aws_access_key_id": key_id, "aws_secret_access_key": secret}
        if key_id or secret:
            raise ConfigError(
                "Options invalides",
                field_errors={
                    "aws_secret_access_key": (
                        "les deux credentials AWS doivent être fournis ensemble, "
                        "ou aucun des deux"
                    )
                },
            )
        return None

    def _list_resource(self, options: dict[str, Any], *, resolve_glob: bool = True) -> Any:
        file_format = options["file_format"]
        raw_bucket = options["bucket_url"]
        folder_url, direct_file = split_local_bucket_url(raw_bucket)

        if direct_file:
            glob = f"**/{direct_file}"
            bucket = folder_url
        else:
            bucket = normalize_filesystem_bucket_url(raw_bucket)
            if resolve_glob:
                glob = resolve_filesystem_file_glob(options)
            else:
                glob = options.get("file_glob") or _DEFAULT_GLOB.get(file_format, f"**/*.{file_format}")

        kwargs: dict[str, Any] = {
            "bucket_url": bucket,
            "file_glob": glob,
        }
        credentials = self._credentials(options)
        if credentials is not None:
            kwargs["credentials"] = credentials
        return filesystem(**kwargs)

    def _build(self, options: dict[str, Any]) -> DltSource:
        table_name = options["table_name"]
        reader = _READERS[options["file_format"]]
        
        reader_kwargs = {}
        if options["file_format"] == "csv":
            encoding = options.get("encoding")
            if not encoding or encoding == "auto":
                from app.engine.encoding_detector import detect_file_encoding

                detected = detect_file_encoding(options["bucket_url"], options.get("file_glob"))
                encoding = detected or "utf-8"
            reader_kwargs["encoding"] = encoding

            delimiter = options.get("delimiter")
            if not delimiter or delimiter == "auto":
                from app.engine.encoding_detector import detect_csv_delimiter

                delimiter = detect_csv_delimiter(options["bucket_url"], options.get("file_glob"), encoding=encoding)

            sep = str(delimiter or ",")
            if sep == "\\t":
                sep = "\t"
            reader_kwargs["sep"] = sep
            
        pipe = (self._list_resource(options) | reader(**reader_kwargs)).with_name(table_name)
        return wrap_resource(pipe, name=f"filesystem_{table_name}")

    def _check_connection(self, options: dict[str, Any]) -> None:
        """Liste réellement le bucket : un build ne déclenche aucune I/O."""
        for _ in _iter_files(self._list_resource(options)):
            return  # un premier fichier suffit à valider accès et motif

        raw_bucket = options["bucket_url"]
        folder_url, direct_file = split_local_bucket_url(raw_bucket)
        if direct_file:
            glob = f"**/{direct_file}"
            bucket = folder_url
        else:
            bucket = normalize_filesystem_bucket_url(raw_bucket)
            glob = resolve_filesystem_file_glob(options)

        available: list[str] = []
        default_glob = _DEFAULT_GLOB.get(options["file_format"], f"**/*.{options['file_format']}")
        try:
            probe = dict(options)
            probe["bucket_url"] = bucket
            probe["file_glob"] = default_glob
            for item in _iter_files(self._list_resource(probe, resolve_glob=False)):
                available.append(item.get("file_name") or item.get("file_url") or str(item))
                if len(available) >= 8:
                    break
        except Exception:
            available = []
        hint = ""
        if available:
            hint = f" Fichiers disponibles : {', '.join(available)}."
        elif bucket != options["bucket_url"]:
            hint = (
                " Sur Windows, utilisez file:///C:/... (trois slashs) et non file://C:/..."
            )
        raise ValueError(
            f"Aucun fichier ne correspond à {glob} dans {bucket}.{hint}"
        )

    def _discover(self, options: dict[str, Any], limit: int = 50) -> Discovery:
        names: list[str] = []
        for item in _iter_files(self._list_resource(options)):
            names.append(item.get("file_name") or item.get("file_url") or str(item))
            if len(names) >= limit:
                break

        raw_bucket = options["bucket_url"]
        folder_url, direct_file = split_local_bucket_url(raw_bucket)
        glob = f"**/{direct_file}" if direct_file else resolve_filesystem_file_glob(options)
        note = (
            f"{len(names)} fichier(s) correspondent à {glob}."
            if names
            else f"Aucun fichier ne correspond à {glob}."
        )
        if len(names) >= limit:
            note = f"Les {limit} premiers fichiers correspondant à {glob}."

        return Discovery(assets=names, target=None, note=note)
