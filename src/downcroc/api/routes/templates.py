from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

from fastapi import APIRouter, Request

from downcroc.core.inputs import templates
from downcroc.domain.errors import InputUnreadable

router = APIRouter(prefix="/api/templates", tags=["templates"])

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@router.get("", response_model=list[dict[str, object]])
def list_templates(request: Request) -> list[dict[str, object]]:
    root = request.app.state.paths.templates
    found: list[dict[str, object]] = []
    if not root.is_dir():
        return []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or not _NAME.match(child.name):
            continue
        try:
            template = templates.load(root, child.name)
            found.append(_out(template))
        except InputUnreadable:
            continue
    return found


@router.get("/{name}", response_model=dict[str, object])
def get_template(name: str, request: Request) -> dict[str, object]:
    root = request.app.state.paths.templates
    return _out(templates.load(root, _safe_name(name)))


@router.post("", response_model=dict[str, object], status_code=201)
def create_template(request: Request, body: dict[str, object]) -> dict[str, object]:
    return _write(request, _safe_name(str(body.get("name") or "")), body, create=True)


@router.put("/{name}", response_model=dict[str, object])
def update_template(
    name: str, request: Request, body: dict[str, object]
) -> dict[str, object]:
    return _write(request, _safe_name(name), body, create=False)


@router.post("/{name}/validate", response_model=dict[str, object])
def validate_template(
    name: str, request: Request, body: dict[str, object] | None = None
) -> dict[str, object]:
    safe = _safe_name(name)
    root = request.app.state.paths.templates
    try:
        template = templates.load(root, safe)
        if body and body.get("subject"):
            template = templates.Template(
                name=template.name,
                subject=str(body["subject"]),
                text=str(body.get("text", template.text)),
                html=str(body.get("html"))
                if body.get("html") is not None
                else template.html,
                defaults=template.defaults,
                reply_to=template.reply_to,
                attachments=template.attachments,
            )
        variables = sorted(
            {
                *templates.variables_in(template.subject),
                *templates.variables_in(template.text),
                *templates.variables_in(template.html or ""),
            }
        )
        covered = sorted(set(template.defaults))
        missing = [
            v
            for v in variables
            if v.strip().casefold() not in {c.casefold() for c in covered}
        ]
        if missing:
            request.app.state.log.warning(
                "template.validate_failed", name=safe, fields=missing
            )
            return {
                "name": safe,
                "ok": False,
                "errors": [f"missing variable {v}" for v in missing],
                "variables": variables,
                "covered": covered,
                "missing": missing,
            }
        return {
            "name": safe,
            "ok": True,
            "errors": [],
            "variables": variables,
            "covered": covered,
            "missing": [],
        }
    except InputUnreadable as error:
        request.app.state.log.warning(
            "template.validate_failed", name=safe, fields=[error.message]
        )
        return {
            "name": safe,
            "ok": False,
            "errors": [error.message],
            "variables": [],
            "covered": [],
            "missing": [],
        }


def _safe_name(name: str) -> str:
    if not name or name in {".", ".."} or "/" in name or "\\" in name or "\x00" in name:
        raise InputUnreadable("invalid template name")
    if not _NAME.match(name):
        raise InputUnreadable(f"invalid template name {name!r}")
    return name


def _write(
    request: Request, name: str, body: dict[str, object], *, create: bool
) -> dict[str, object]:
    root = request.app.state.paths.templates
    directory = root / name
    if create and directory.exists():
        raise InputUnreadable(f"template {name} already exists")
    if not create and not directory.is_dir():
        raise InputUnreadable(f"template {name} does not exist")
    directory.mkdir(parents=True, exist_ok=True)
    subject = str(body.get("subject") or "").strip()
    if not subject:
        raise InputUnreadable("template needs a non-empty subject")
    text = str(body.get("text", ""))
    manifest = {"subject": subject}
    defaults = body.get("defaults")
    if isinstance(defaults, dict):
        manifest["defaults"] = {str(k): str(v) for k, v in defaults.items()}
    if body.get("reply_to"):
        manifest["reply_to"] = str(body["reply_to"])
    _atomic_write(directory / "template.toml", _toml(manifest))
    _atomic_write(directory / "body.txt", text)
    if body.get("html") is not None:
        _atomic_write(directory / "body.html", str(body["html"]))
    request.app.state.log.info("template.written", name=name, bytes=len(text.encode()))
    return _out(templates.load(root, name))


def _toml(manifest: dict) -> str:
    lines = [f"subject = {_toml_string(manifest['subject'])}"]
    defaults = manifest.get("defaults", {})
    if defaults:
        lines.append("[defaults]")
        lines.extend(
            f"{key} = {_toml_string(value)}" for key, value in defaults.items()
        )
    if manifest.get("reply_to"):
        lines.append(f"reply_to = {_toml_string(manifest['reply_to'])}")
    return "\n".join(lines) + "\n"


def _toml_string(value: str) -> str:
    return (
        '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    )


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _out(template: templates.Template) -> dict[str, object]:
    variables = sorted(
        {
            *templates.variables_in(template.subject),
            *templates.variables_in(template.text),
            *templates.variables_in(template.html or ""),
        }
    )
    return {
        "name": template.name,
        "subject": template.subject,
        "text": template.text,
        "html": template.html,
        "defaults": template.defaults,
        "reply_to": template.reply_to,
        "attachments": [str(p) for p in template.attachments],
        "variables": variables,
    }
