from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

SECURITY_SCHEMES: dict[str, object] = {
    "bearerAuth": {"type": "http", "scheme": "bearer"},
    "cookieAuth": {"type": "apiKey", "in": "cookie", "name": "downcroc_web"},
}

ERROR_SCHEMA: dict[str, object] = {
    "type": "object",
    "required": ["error", "message", "status"],
    "properties": {
        "error": {"type": "string"},
        "message": {"type": "string"},
        "status": {"type": "integer"},
        "hint": {"type": "string"},
        "fields": {
            "type": "object",
            "additionalProperties": {"type": "string"},
        },
        "details": {},
        "retryable": {"type": "boolean"},
        "action": {"type": "string"},
        "next_step": {"type": "string"},
    },
}

ERROR_STATUS_CODES = ("400", "401", "403", "404", "409", "423", "500")

_ERROR_RESPONSE = {
    "description": "downcroc error envelope",
    "content": {
        "application/json": {
            "schema": {"$ref": "#/components/schemas/Error"},
        }
    },
}


def install(app: FastAPI) -> None:
    def build() -> dict[str, Any]:
        if getattr(app, "openapi_schema", None):
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            openapi_version=app.openapi_version,
            description=app.description,
            routes=app.routes,
        )
        _annotate(schema)
        _dedupe_operation_ids(schema)
        app.openapi_schema = schema
        return schema

    app.openapi = build  # type: ignore[method-assign]


def _annotate(schema: dict[str, Any]) -> None:
    components = schema.setdefault("components", {})
    components["securitySchemes"] = SECURITY_SCHEMES
    components.setdefault("schemas", {})["Error"] = ERROR_SCHEMA
    for path, methods in schema.get("paths", {}).items():
        if not path.startswith("/api") or path == "/api/health":
            continue
        for operation in methods.values():
            if not isinstance(operation, dict):
                continue
            operation["security"] = [{"bearerAuth": []}, {"cookieAuth": []}]
            responses = operation.setdefault("responses", {})
            for code in ERROR_STATUS_CODES:
                responses.setdefault(code, _ERROR_RESPONSE)


def _dedupe_operation_ids(schema: dict[str, Any]) -> None:
    seen: dict[str, int] = {}
    for methods in schema.get("paths", {}).values():
        for operation in methods.values():
            if not isinstance(operation, dict):
                continue
            operation_id = operation.get("operationId")
            if not operation_id:
                continue
            count = seen.get(operation_id, 0)
            seen[operation_id] = count + 1
            if count:
                operation["operationId"] = f"{operation_id}_{count + 1}"
