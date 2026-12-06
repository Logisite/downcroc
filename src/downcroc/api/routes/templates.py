from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

import tomli_w
from fastapi import APIRouter, Request

from downcroc.api.schemas.templates import (
    TemplateOut,
    TemplateValidateOut,
    TemplateValidateRequest,
    TemplateWrite,
)
from downcroc.core.inputs import templates
from downcroc.domain.errors import InputUnreadable

router = APIRouter(prefix="/api/templates", tags=["templates"])

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


@router.get("", response_model=list[TemplateOut])
def list_templates(request: Request) -> list[TemplateOut]:
    root = request.app.state.paths.templates
    found: list[TemplateOut] = []
    if not root.is_dir():
        return []
    for child in sorted(root.iterdir()):
        if not child.is_dir() or not _NAME.match(child.name):
            continue
        try:
            found.append(_out(templates.load(root, child.name)))
        except InputUnreadable:
            continue
    return found


@router.get("/{name}", response_model=TemplateOut)
def get_template(name: str, request: Request) -> TemplateOut:
    root = request.app.state.paths.templates
    return _out(templates.load(root, _safe_name(name)))


@router.post("", response_model=TemplateOut, status_code=201)
def create_template(request: Request, body: TemplateWrite) -> TemplateOut:
    return _write(request, _safe_name(body.name or ""), body, create=True)


@router.put("/{name}", response_model=TemplateOut)
def update_template(name: str, request: Request, body: TemplateWrite) -> TemplateOut:
    return _write(request, _safe_name(name), body, create=False)


@router.post("/{name}/validate", response_model=TemplateValidateOut)
def validate_template(
    name: str, request: Request, body: TemplateValidateRequest | None = None
) -> TemplateValidateOut:
    safe = _safe_name(name)
    root = request.app.state.paths.templates
    try:
        template = templates.load(root, safe)
    except InputUnreadable as error:
        request.app.state.log.warning(
            "template.validate_failed", name=safe, fields=[error.message]
        )
        return TemplateValidateOut(
            name=safe,
            ok=False,
            errors=[error.message],
            variables=[],
            covered=[],
            missing=[],
        )
    subject = template.subject
    text = template.text
    html = template.html
    defaults = template.defaults
    if body is not None:
        if body.subject is not None:
            subject = body.subject
        if body.text is not None:
            text = body.text
        if body.html is not None:
            html = body.html
        if body.defaults is not None:
            defaults = body.defaults
    variables = sorted(
        {
            *templates.variables_in(subject),
            *templates.variables_in(text),
            *templates.variables_in(html or ""),
        }
    )
    covered = sorted(set(defaults))
    folded = {item.strip().casefold() for item in covered}
    missing = [v for v in variables if v.strip().casefold() not in folded]
    if missing:
        request.app.state.log.warning(
            "template.validate_failed", name=safe, fields=missing
        )
        return TemplateValidateOut(
            name=safe,
            ok=False,
            errors=[f"missing variable {v}" for v in missing],
            variables=variables,
            covered=covered,
            missing=missing,
        )
    return TemplateValidateOut(
        name=safe, ok=True, errors=[], variables=variables, covered=covered, missing=[]
    )


def _safe_name(name: str) -> str:
    if not name or name in {".", ".."} or "/" in name or "\\" in name or "\x00" in name:
        raise InputUnreadable("invalid template name")
    if not _NAME.match(name):
        raise InputUnreadable(f"invalid template name {name!r}")
    return name


def _write(
    request: Request, name: str, body: TemplateWrite, *, create: bool
) -> TemplateOut:
    root = request.app.state.paths.templates
    directory = root / name
    if create and directory.exists():
        raise InputUnreadable(f"template {name} already exists")
    if not create and not directory.is_dir():
        raise InputUnreadable(f"template {name} does not exist")
    subject = body.subject.strip()
    if not subject:
        raise InputUnreadable("template needs a non-empty subject")
    manifest: dict[str, object] = {"subject": subject}
    if body.defaults:
        manifest["defaults"] = dict(body.defaults)
    if body.reply_to:
        manifest["reply_to"] = body.reply_to
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root, prefix=".staging-") as temporary:
        stage_root = Path(temporary)
        stage_dir = stage_root / name
        stage_dir.mkdir()
        (stage_dir / "template.toml").write_text(
            tomli_w.dumps(manifest), encoding="utf-8"
        )
        (stage_dir / "body.txt").write_text(body.text, encoding="utf-8")
        if body.html is not None:
            (stage_dir / "body.html").write_text(body.html, encoding="utf-8")
        templates.load(stage_root, name)
        directory.mkdir(parents=True, exist_ok=True)
        for staged in sorted(stage_dir.iterdir()):
            os.replace(staged, directory / staged.name)
    request.app.state.log.info(
        "template.written", name=name, bytes=len(body.text.encode())
    )
    return _out(templates.load(root, name))


def _out(template: templates.Template) -> TemplateOut:
    variables = sorted(
        {
            *templates.variables_in(template.subject),
            *templates.variables_in(template.text),
            *templates.variables_in(template.html or ""),
        }
    )
    return TemplateOut(
        name=template.name,
        subject=template.subject,
        text=template.text,
        html=template.html,
        defaults=dict(template.defaults),
        reply_to=template.reply_to,
        attachments=[str(p) for p in template.attachments],
        variables=variables,
    )
