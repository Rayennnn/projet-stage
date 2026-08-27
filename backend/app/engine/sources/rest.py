"""RestAPISource — toute API REST. Enveloppe `rest_api_source()`."""

from __future__ import annotations

from typing import Any

from dlt.extract.source import DltSource
from dlt.sources.rest_api import rest_api_source

from app.engine.config import dlt_write_disposition
from app.engine.options import OptionField, OptionSchema
from app.engine.sources.base import BaseSource
from app.engine.sources.registry import register_source

_AUTH_TYPES = ("none", "bearer", "api_key", "http_basic")
_PAGINATORS = ("auto", "json_link", "header_link", "offset", "page_number", "cursor")


@register_source
class RestAPISource(BaseSource):
    type_name = "rest_api"
    label = "API REST"
    description = "Ingère une API REST paginée et authentifiée."

    @classmethod
    def option_schema(cls) -> OptionSchema:
        return (
            OptionField(
                name="base_url",
                label="URL de base",
                type="string",
                required=True,
                placeholder="https://api.exemple.com/v1/",
            ),
            OptionField(
                name="endpoints",
                label="Endpoints",
                type="list",
                required=True,
                help="Chemins relatifs à l'URL de base.",
                placeholder="clients, commandes",
            ),
            OptionField(
                name="auth_type",
                label="Authentification",
                type="select",
                default="none",
                choices=_AUTH_TYPES,
            ),
            OptionField(
                name="token",
                label="Jeton / mot de passe",
                type="string",
                secret=True,
                help="Requis dès que l'authentification n'est pas « none ».",
                placeholder="${API_TOKEN}",
            ),
            OptionField(
                name="username",
                label="Utilisateur",
                type="string",
                help="Uniquement pour l'authentification http_basic.",
            ),
            OptionField(
                name="api_key_name",
                label="Nom du paramètre de clé",
                type="string",
                default="api_key",
                help="Uniquement pour l'authentification api_key.",
            ),
            OptionField(
                name="paginator",
                label="Pagination",
                type="select",
                default="auto",
                choices=_PAGINATORS,
                help="« auto » laisse dlt détecter le schéma de pagination.",
            ),
            OptionField(
                name="data_selector",
                label="Sélecteur de données",
                type="string",
                help="Chemin JSON vers le tableau de résultats, ex. results.items",
            ),
            OptionField(
                name="page_size",
                label="Taille de page",
                type="integer",
                default=100,
            ),
        )

    def _auth_config(self, options: dict[str, Any]) -> dict[str, Any] | None:
        auth_type = options.get("auth_type", "none")
        if auth_type == "none":
            return None

        token = options.get("token")
        if not token:
            from app.core.errors import ConfigError

            raise ConfigError(
                "Options invalides",
                field_errors={"token": f"obligatoire pour l'authentification {auth_type}"},
            )

        if auth_type == "bearer":
            return {"type": "bearer", "token": token}
        if auth_type == "api_key":
            return {
                "type": "api_key",
                "name": options.get("api_key_name", "api_key"),
                "api_key": token,
                "location": "query",
            }
        if auth_type == "http_basic":
            return {
                "type": "http_basic",
                "username": options.get("username", ""),
                "password": token,
            }
        return None

    def _endpoint_incremental(self) -> dict[str, Any] | None:
        """Config incrémentale au niveau endpoint (requis par rest_api_source).

        Si l'on passe l'incrémental uniquement via ``apply_hints``, dlt lie
        ``incremental_object`` au runtime mais laisse ``incremental_param`` à
        None dans ``paginate_resource`` — ce qui provoque l'erreur
        ``'NoneType' object has no attribute 'start'``.
        """
        if self.hints.incremental is None:
            return None
        config: dict[str, Any] = {
            "cursor_path": self.hints.incremental.cursor_path,
        }
        if self.hints.incremental.initial_value is not None:
            config["initial_value"] = self.hints.incremental.initial_value
        return config

    def _paginator_config(self, options: dict[str, Any]) -> dict[str, Any] | None:
        paginator = options.get("paginator", "auto")
        if paginator == "auto":
            return None

        page_size = options.get("page_size", 100)
        config: dict[str, Any] = {"type": paginator}
        if paginator == "offset":
            # limit est porté par le paginateur ; total_path=None pour les APIs
            # qui renvoient un tableau JSON brut (sans enveloppe {total: …}).
            config.update(
                {
                    "limit": page_size,
                    "total_path": None,
                }
            )
        return config

    def _build(self, options: dict[str, Any]) -> DltSource:
        client: dict[str, Any] = {"base_url": options["base_url"]}

        auth = self._auth_config(options)
        if auth is not None:
            client["auth"] = auth

        paginator_config = self._paginator_config(options)
        if paginator_config is not None:
            client["paginator"] = paginator_config

        endpoint_defaults: dict[str, Any] = {}
        if options.get("data_selector"):
            endpoint_defaults["data_selector"] = options["data_selector"]

        incremental = self._endpoint_incremental()
        endpoint: dict[str, Any] = {"path": ""}
        if incremental is not None:
            endpoint["incremental"] = incremental

        resources = [
            {
                "name": path.strip("/").replace("/", "_"),
                "endpoint": {**endpoint, "path": path},
            }
            for path in options["endpoints"]
        ]

        # write_disposition / primary_key : BaseSource._apply_hints après le build.
        # L'incrémental REST est posé sur l'endpoint ci-dessus, pas via apply_hints.
        return rest_api_source(
            {
                "client": client,
                "resource_defaults": {"endpoint": endpoint_defaults},
                "resources": resources,
            }
        )

    def _apply_hints(self, source: DltSource) -> None:
        """Applique les hints sauf l'incrémental (déjà configuré sur l'endpoint)."""
        hints: dict[str, Any] = {"write_disposition": dlt_write_disposition(self.hints)}

        if self.hints.primary_key:
            hints["primary_key"] = list(self.hints.primary_key)

        for resource in source.resources.values():
            resource.apply_hints(**hints)

    def _check_connection(self, options: dict[str, Any]) -> None:
        import httpx

        headers: dict[str, str] = {}
        params: dict[str, str] = {}
        auth = self._auth_config(options)
        basic = None

        if auth and auth["type"] == "bearer":
            headers["Authorization"] = f"Bearer {auth['token']}"
        elif auth and auth["type"] == "api_key":
            params[auth["name"]] = auth["api_key"]
        elif auth and auth["type"] == "http_basic":
            basic = (auth["username"], auth["password"])

        base = options["base_url"].rstrip("/")
        first = options["endpoints"][0].strip("/")
        response = httpx.get(
            f"{base}/{first}",
            headers=headers,
            params=params,
            auth=basic,
            timeout=15.0,
            follow_redirects=True,
        )
        response.raise_for_status()
