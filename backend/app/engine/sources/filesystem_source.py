"""FilesystemSource — S3, GCS, Azure, local. CSV / Parquet / JSONL.

Seul connecteur des trois où dlt renvoie une *resource* et non une source :
`filesystem()` liste les fichiers, un transformeur les lit. C'est exactement le
genre d'hétérogénéité que `BaseSource` masque.
"""

from __future__ import annotations

from typing import Any

from dlt.extract.source import DltSource
from dlt.sources.filesystem import filesystem, read_csv, read_jsonl, read_parquet

from app.core.errors import ConfigError
from app.engine.options import OptionField, OptionSchema
from app.engine.sources.base import BaseSource, Discovery, wrap_resource
from app.engine.sources.registry import register_source

_READERS = {"csv": read_csv, "parquet": read_parquet, "jsonl": read_jsonl}
_DEFAULT_GLOB = {"csv": "**/*.csv", "parquet": "**/*.parquet", "jsonl": "**/*.jsonl"}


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
                help="Encodage (ex. utf-8, latin1, cp1252). Utile pour le CSV.",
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

    def _list_resource(self, options: dict[str, Any]) -> Any:
        file_format = options["file_format"]
        kwargs: dict[str, Any] = {
            "bucket_url": options["bucket_url"],
            "file_glob": options.get("file_glob") or _DEFAULT_GLOB[file_format],
        }
        credentials = self._credentials(options)
        if credentials is not None:
            kwargs["credentials"] = credentials
        return filesystem(**kwargs)

    def _build(self, options: dict[str, Any]) -> DltSource:
        table_name = options["table_name"]
        reader = _READERS[options["file_format"]]
        
        reader_kwargs = {}
        if options["file_format"] == "csv" and options.get("encoding"):
            reader_kwargs["encoding"] = options["encoding"]
            
        pipe = (self._list_resource(options) | reader(**reader_kwargs)).with_name(table_name)
        return wrap_resource(pipe, name=f"filesystem_{table_name}")

    def _check_connection(self, options: dict[str, Any]) -> None:
        """Liste réellement le bucket : un build ne déclenche aucune I/O."""
        for _ in _iter_files(self._list_resource(options)):
            return  # un premier fichier suffit à valider accès et motif

        # Un accès valide mais zéro fichier est presque toujours une erreur de
        # motif ou de chemin. Le signaler vaut mieux qu'annoncer un succès qui
        # produira un run à zéro ligne.
        raise ValueError(
            f"Aucun fichier ne correspond à {options.get('file_glob') or 'motif par défaut'} "
            f"dans {options['bucket_url']}."
        )

    def _discover(self, options: dict[str, Any], limit: int = 50) -> Discovery:
        names: list[str] = []
        for item in _iter_files(self._list_resource(options)):
            names.append(item.get("file_name") or item.get("file_url") or str(item))
            if len(names) >= limit:
                break

        glob = options.get("file_glob") or _DEFAULT_GLOB[options["file_format"]]
        note = (
            f"{len(names)} fichier(s) correspondent à {glob}."
            if names
            else f"Aucun fichier ne correspond à {glob}."
        )
        if len(names) >= limit:
            note = f"Les {limit} premiers fichiers correspondant à {glob}."

        return Discovery(assets=names, target=None, note=note)
