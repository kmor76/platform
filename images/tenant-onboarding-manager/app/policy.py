from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from string import Template

TEMPLATE_NAMES = (
    "tenant-admin.json",
    "tenant-member.json",
    "tenant-consumer.json",
)
_UNRESOLVED = re.compile(r"\$(?:\{)?[A-Za-z_]")


class PolicyTemplateError(RuntimeError):
    """Шаблон policy отсутствует, содержит незаполненные поля или битый JSON."""


class PolicyRenderer:
    def __init__(self, directory: str) -> None:
        self._directory = Path(directory)

    def render(self, filename: str, tenant: str) -> dict:
        path = self._directory / filename
        if not path.is_file():
            raise PolicyTemplateError(f"policy template not found: {path}")
        raw = path.read_text(encoding="utf-8")
        rendered = Template(raw).safe_substitute(tenant=tenant)
        if _UNRESOLVED.search(rendered):
            raise PolicyTemplateError(
                f"policy template {filename} has unresolved placeholders"
            )
        try:
            document = json.loads(rendered)
        except json.JSONDecodeError as exc:
            raise PolicyTemplateError(
                f"policy template {filename} is not valid JSON: {exc}"
            ) from exc
        if not isinstance(document, dict) or not document.get("Statement"):
            raise PolicyTemplateError(
                f"policy template {filename} must contain a non-empty Statement"
            )
        return document

    def spec_hash(self) -> str:
        digest = hashlib.sha256()
        for name in TEMPLATE_NAMES:
            path = self._directory / name
            if not path.is_file():
                raise PolicyTemplateError(f"policy template not found: {path}")
            digest.update(name.encode("utf-8"))
            digest.update(b"\0")
            digest.update(path.read_bytes())
            digest.update(b"\0")
        return digest.hexdigest()
