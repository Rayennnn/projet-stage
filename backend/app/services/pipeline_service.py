"""Service des pipelines : validation moteur + persistance.

Règle tenue ici : **rien n'est persisté sans avoir été validé par le moteur**.
C'est ce qui donne corps à NF6 — une configuration fausse échoue à
l'enregistrement, avec les erreurs champ par champ, et non au milieu d'un run
trois heures plus tard.
"""

from __future__ import annotations

from typing import Any

import yaml

from app.core.errors import ConfigError, ConflictError, NotFoundError
from app.domain.models import PipelineRecord
from app.engine.config import PipelineConfig
from app.engine.destinations.resolver import destination_option_schema
from app.engine.loader import dump_pipelines, parse_pipelines
from app.engine.options import mask_secrets, merge_secrets
from app.engine.pipeline import GenericPipeline
from app.engine.secrets import env_status, reference_name
from app.engine.sources.base import Discovery
from app.engine.sources.registry import get_source_class
from app.repositories.pipeline_repository import PipelineRepository


class PipelineService:
    def __init__(self, repository: PipelineRepository) -> None:
        self._repository = repository

    # -- lecture ------------------------------------------------------------

    def list(self) -> list[PipelineRecord]:
        return self._repository.list()

    def get(self, pipeline_id: int) -> PipelineRecord:
        record = self._repository.get(pipeline_id)
        if record is None:
            raise NotFoundError("Pipeline", pipeline_id)
        return record

    # -- écriture -----------------------------------------------------------

    def create(self, payload: dict[str, Any]) -> PipelineRecord:
        config = self._validate(payload)

        if self._repository.get_by_name(config.name) is not None:
            raise ConflictError(f"Un pipeline nommé {config.name!r} existe déjà.")

        return self._repository.add(
            PipelineRecord(
                name=config.name,
                description=config.description,
                config=config.model_dump(mode="json"),
            )
        )

    def update(self, pipeline_id: int, payload: dict[str, Any]) -> PipelineRecord:
        record = self.get(pipeline_id)

        # Le client renvoie des masques à la place des secrets qu'il n'a
        # jamais reçus (NF8). On restaure les valeurs stockées avant de valider,
        # sinon toute édition effacerait les mots de passe.
        payload = self._restore_secrets(payload, record.config)
        config = self._validate(payload)

        clash = self._repository.get_by_name(config.name)
        if clash is not None and clash.id != record.id:
            raise ConflictError(f"Un pipeline nommé {config.name!r} existe déjà.")

        record.name = config.name
        record.description = config.description
        record.config = config.model_dump(mode="json")
        return self._repository.update(record)

    def delete(self, pipeline_id: int) -> None:
        self._repository.delete(self.get(pipeline_id))

    # -- actions moteur -----------------------------------------------------

    def test_connection(self, payload: dict[str, Any]) -> None:
        """Teste sans rien enregistrer : le formulaire doit pouvoir essayer."""
        GenericPipeline(self._validate(payload)).test_connection()

    def test_connection_stored(self, pipeline_id: int) -> None:
        record = self.get(pipeline_id)
        GenericPipeline(PipelineConfig.model_validate(record.config)).test_connection()

    def discover(self, payload: dict[str, Any]) -> Discovery:
        """Liste le contenu de la source décrite, sans rien enregistrer."""
        return GenericPipeline(self._validate(payload)).source.discover()

    # -- audit des secrets --------------------------------------------------

    def audit_secrets(self) -> list[dict[str, Any]]:
        """Signale les secrets stockés en clair et les références non résolues.

        Deux problèmes distincts, tous deux invisibles jusqu'au run :
        un mot de passe littéral finira dans l'export YAML, et une référence
        `${VAR}` sans variable définie fera échouer le chargement.
        """
        findings: list[dict[str, Any]] = []

        for record in self._repository.list():
            config = record.config
            blocks = (
                ("source", config.get("source", {}), self._source_schema),
                ("destination", config.get("destination", {}), self._destination_schema),
            )

            for section, block, schema_for in blocks:
                schema = schema_for(block.get("type", ""))
                if schema is None:
                    continue

                options = block.get("options", {})
                for spec in schema:
                    if not spec.secret:
                        continue
                    value = options.get(spec.name)
                    if not value:
                        continue

                    variable = reference_name(value)
                    if variable is None:
                        findings.append(
                            {
                                "pipeline": record.name,
                                "field": f"{section}.{spec.name}",
                                "level": "warning",
                                "message": (
                                    "Valeur littérale : elle ressortira en clair "
                                    "à l'export YAML. Préférez ${VARIABLE}."
                                ),
                            }
                        )
                    elif not env_status([variable])[variable]:
                        findings.append(
                            {
                                "pipeline": record.name,
                                "field": f"{section}.{spec.name}",
                                "level": "error",
                                "message": (
                                    f"La variable {variable} n'est pas définie sur "
                                    "le serveur : le prochain run échouera."
                                ),
                            }
                        )

        return findings

    @staticmethod
    def _source_schema(type_name: str):
        try:
            return get_source_class(type_name).option_schema()
        except ConfigError:
            return None

    @staticmethod
    def _destination_schema(type_name: str):
        try:
            return destination_option_schema(type_name)
        except ConfigError:
            return None

    # -- import / export YAML (F10) -----------------------------------------

    def export_yaml(self) -> str:
        configs = [
            PipelineConfig.model_validate(record.config)
            for record in self._repository.list()
        ]
        return dump_pipelines(configs)

    def import_yaml(self, document: str) -> list[PipelineRecord]:
        """Remplace le référentiel par le contenu du YAML fourni.

        Tout est validé avant la moindre écriture : un fichier partiellement
        faux ne laisse pas la base à moitié importée.
        """
        try:
            parsed = yaml.safe_load(document)
        except yaml.YAMLError as exc:
            raise ConfigError(f"YAML illisible : {exc}") from exc

        configs = parse_pipelines(parsed)
        for config in configs:
            GenericPipeline(config).validate()

        return self._repository.replace_all(
            [config.model_dump(mode="json") for config in configs]
        )

    # -- présentation -------------------------------------------------------

    def to_public_dict(self, record: PipelineRecord) -> dict[str, Any]:
        """Représentation sortante, secrets masqués (NF8)."""
        config = dict(record.config)
        source = dict(config.get("source", {}))
        destination = dict(config.get("destination", {}))

        try:
            source_schema = get_source_class(source.get("type", "")).option_schema()
            source["options"] = mask_secrets(source_schema, source.get("options", {}))
        except ConfigError:
            pass  # type devenu inconnu : on renvoie tel quel plutôt qu'échouer

        try:
            dest_schema = destination_option_schema(destination.get("type", ""))
            destination["options"] = mask_secrets(
                dest_schema, destination.get("options", {})
            )
        except ConfigError:
            pass

        config["source"] = source
        config["destination"] = destination

        return {
            "id": record.id,
            "name": record.name,
            "description": record.description,
            "config": config,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
        }

    # -- interne ------------------------------------------------------------

    @staticmethod
    def _validate(payload: dict[str, Any]) -> PipelineConfig:
        """Modèle + moteur. Les deux, toujours, avant toute écriture."""
        try:
            config = PipelineConfig.model_validate(payload)
        except ConfigError:
            raise
        except Exception as exc:  # erreurs de validation pydantic
            raise ConfigError(str(exc)) from exc

        GenericPipeline(config).validate()
        return config

    @staticmethod
    def _restore_secrets(
        payload: dict[str, Any], stored: dict[str, Any]
    ) -> dict[str, Any]:
        payload = dict(payload)

        source = dict(payload.get("source", {}))
        if source.get("type"):
            try:
                schema = get_source_class(source["type"]).option_schema()
                source["options"] = merge_secrets(
                    schema,
                    source.get("options", {}),
                    stored.get("source", {}).get("options", {}),
                )
                payload["source"] = source
            except ConfigError:
                pass

        destination = dict(payload.get("destination", {}))
        if destination.get("type"):
            try:
                schema = destination_option_schema(destination["type"])
                destination["options"] = merge_secrets(
                    schema,
                    destination.get("options", {}),
                    stored.get("destination", {}).get("options", {}),
                )
                payload["destination"] = destination
            except ConfigError:
                pass

        return payload
