# Part of OpenSPP. See LICENSE file for full copyright and licensing details.
"""Browse public metadata while configuring a provider. No CEL runtime hooks."""

import re
from contextlib import contextmanager
from urllib.parse import urlsplit

from odoo import Command, fields, models
from odoo.exceptions import AccessError, UserError

from ..services.directory import Directory, DirectoryError, validate_base_url

_MANAGER = "spp_cel_domain.group_cel_domain_manager"
_PARAMETER = "spp_cel_discovery.directory_url"
_MAX_SERVICES = 200
_DSP_PROFILE = "https://w3id.org/dspace/2025/1"
_SERVICE_FIELDS = {
    "service_id": "serviceId",
    "record_id": "recordId",
    "origin_id": "originId",
    "origin_url": "originUrl",
}


def _text(value):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 4096
        or not value.isprintable()
        or re.search(r"\s", value)
    ):
        raise DirectoryError("Invalid public metadata.")
    return value


def _uri(value, *, public_url=False):
    """Keep the original claim. Public document URLs are displayed, never followed."""
    try:
        parts = urlsplit(_text(value))
        if not parts.scheme or not (parts.netloc or parts.path):
            raise DirectoryError("Invalid identifier.")
        if parts.scheme in ("https", "http") and (not parts.hostname or parts.port == 0 or "@" in parts.netloc):
            raise DirectoryError("Invalid HTTP identifier.")
    except ValueError:
        raise DirectoryError("Invalid identifier.") from None
    if public_url:
        loopback = parts.scheme == "http" and parts.hostname in ("localhost", "127.0.0.1", "::1")
        if (parts.scheme != "https" and not loopback) or "?" in value or "#" in value or "//" in parts.path:
            raise DirectoryError("Invalid publication URL.")
    return value


def _label(value):
    # Display text may include non-breaking spaces and script-specific word separators.
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 16384
        or re.search(r"[\x00-\x1f\x7f-\x9f]", value)
    ):
        raise DirectoryError("Invalid display label.")
    return value


def _digest(value):
    if not re.fullmatch(r"sha256:[0-9a-f]{64}", _text(value)):
        raise DirectoryError("Invalid digest.")
    return value


def _changed(env):
    return UserError(env._("The published service changed. Find the service again and review the current publication."))


def _services(env, response, origin=None):
    revision = _digest(response.get("catalogRevision"))
    rows = response.get("items")
    if not isinstance(rows, list):
        raise DirectoryError("Invalid service list.")
    if len(rows) > _MAX_SERVICES:
        raise UserError(env._("More than 200 services match. Limit your search to a publication ID."))
    result = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("serviceKind") != "data-service":
            raise DirectoryError("Unexpected service.")
        profiles = row.get("conformsTo", [])
        if not isinstance(profiles, list) or len(profiles) > 256 or any(_uri(p) == _DSP_PROFILE for p in profiles):
            raise DirectoryError("Unexpected service profile.")
        service = {field: _text(row.get(key)) for field, key in _SERVICE_FIELDS.items()}
        service["name"] = _label(row.get("title"))
        # DCAT publisher claims are independent. Never infer a participant from either one.
        service["participant_id"] = _text(row["participantId"]) if "participantId" in row else False
        service["publisher"] = _label(row["publisher"]) if "publisher" in row else False
        service["publisher_id"] = _uri(row["publisherId"]) if "publisherId" in row else False
        record = service["record_id"]
        if record in result or (origin and service["origin_id"] != origin):
            raise DirectoryError("Unexpected publication.")
        service["origin_digest"] = _digest(row.get("originContentDigest"))
        # Services may be descriptions only. Do not offer an unvalidated connection.
        service["endpoint_url"] = _text(row["endpointUrl"]) if "endpointUrl" in row else False
        service["contract_url"] = (
            _uri(row["endpointDescription"], public_url=True) if "endpointDescription" in row else False
        )
        result[record] = service
    return revision, result


def _valid_path(path):
    if path == "/":
        return True
    if not path.startswith("/") or len(path) > 2048:
        return False
    parameters = set()
    for part in path[1:].split("/"):
        if part.startswith("{") and part.endswith("}"):
            part = part[1:-1]
            if len(part) > 128 or part in parameters:
                return False
            parameters.add(part)
        if part in (".", "..") or not re.fullmatch(r"[a-zA-Z0-9._~-]+", part):
            return False
    return True


def _describe(env, response, contract_url):
    rows = response.get("items")
    if not isinstance(rows, list) or len(rows) > 256:
        raise DirectoryError("Invalid operation list.")
    if not rows:
        if "openapiDigest" in response or "contractUrl" in response:
            raise DirectoryError("Unexpected contract.")
        return False, env._("No operations published")
    if not contract_url or response.get("contractUrl") != contract_url:
        raise _changed(env)
    lines = {}
    identifiers = set()
    templates = {}
    for row in rows:
        if not isinstance(row, dict):
            raise DirectoryError("Invalid operation.")
        method = _text(row.get("method"))
        path = _text(row.get("path"))
        if (
            (method, path) in lines
            or not _valid_path(path)
            or method not in ("GET", "PUT", "POST", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE")
        ):
            raise DirectoryError("Invalid operation.")
        # OpenAPI disallows distinct paths that differ only in parameter names.
        shape = re.sub(r"\{[^}]+\}", "{}", path)
        if templates.setdefault(shape, path) != path:
            raise DirectoryError("Ambiguous operation path.")
        prefix = ""
        if "operationId" in row:
            identifier = _text(row["operationId"])
            if identifier in identifiers or not re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", identifier):
                raise DirectoryError("Invalid operation ID.")
            identifiers.add(identifier)
            prefix = f"{identifier}   "
        lines[method, path] = f"{prefix}{method} {path}"
    return _digest(response.get("openapiDigest")), "\n".join(lines[key] for key in sorted(lines))


@contextmanager
def _directory(record):
    record.ensure_one()
    if not record.env.user.has_group(_MANAGER):
        raise AccessError(record.env._("Only CEL managers can review data providers."))
    record.check_access("write")
    if record.create_uid != record.env.user or record.company_id != record.env.company:
        raise AccessError(record.env._("Start a new search in the current company."))
    # Only a system administrator can set the directory. A manager supplies filters only.
    url = record.env["ir.config_parameter"].sudo().get_param(_PARAMETER)  # nosemgrep: odoo-sudo-without-context
    if not url:
        raise UserError(record.env._("Ask the system administrator to configure spp_cel_discovery.directory_url."))
    try:
        yield url, Directory(url)
    except DirectoryError:
        raise UserError(
            record.env._("Cannot read Discovery. Check the HTTPS setting, published metadata or publication filter.")
        ) from None


def _modal(record):
    return {
        "type": "ir.actions.act_window",
        "name": record._description,
        "res_model": record._name,
        "res_id": record.id,
        "view_mode": "form",
        "views": [(False, "form")],
        "target": "new",
    }


class DiscoveryWizard(models.TransientModel):
    _name = "spp.cel.discovery.wizard"
    _description = "Find a Data Provider"

    company_id = fields.Many2one("res.company", required=True, readonly=True, default=lambda self: self.env.company)
    origin_id = fields.Char(string="Publication ID", size=64)
    service_ids = fields.One2many("spp.cel.discovery.service", "wizard_id", string="Services", readonly=True)

    def action_find(self):
        with _directory(self) as (url, client):
            origin = self.origin_id or None
            _revision, services = _services(self.env, client.catalog(origin_id=origin), origin)
            if not services:
                raise UserError(
                    self.env._("No data services found. Check the publication ID or ask the directory operator.")
                )
            self.service_ids = [Command.clear()] + [
                Command.create(dict(service, directory_url=url)) for service in services.values()
            ]
        return _modal(self)


class DiscoveryService(models.TransientModel):
    _name = "spp.cel.discovery.service"
    _description = "Review Published Service"

    wizard_id = fields.Many2one("spp.cel.discovery.wizard", required=True, ondelete="cascade")
    company_id = fields.Many2one(related="wizard_id.company_id")
    directory_url = fields.Char(readonly=True)
    name = fields.Char(string="Service", readonly=True)
    publisher = fields.Char(readonly=True)
    publisher_id = fields.Char(string="Publisher ID", readonly=True)
    participant_id = fields.Char(string="Participant ID", readonly=True)
    service_id = fields.Char(string="Service ID", readonly=True)
    record_id = fields.Char(string="Record ID", readonly=True)
    origin_id = fields.Char(string="Publication ID", readonly=True)
    # Publication provenance is plain text only. It is never followed or copied to the provider.
    origin_url = fields.Char(string="Publication URL", readonly=True)
    origin_digest = fields.Char(string="Publication Digest", readonly=True)
    endpoint_url = fields.Char(string="Published Endpoint", readonly=True)
    contract_url = fields.Char(string="Endpoint Description URL", readonly=True)
    operations = fields.Text(string="Published Operations", readonly=True)
    openapi_digest = fields.Char(string="OpenAPI Digest", readonly=True)
    approved_url = fields.Char(string="Approved Endpoint")

    def _current(self):
        with _directory(self) as (url, client):
            if url != self.directory_url:
                raise _changed(self.env)
            if not self.endpoint_url:
                raise UserError(self.env._("This service has no published endpoint. Contact its publisher."))
            validate_base_url(self.endpoint_url)
            for _attempt in range(2):
                revision, services = _services(self.env, client.catalog(record_id=self.record_id))
                if list(services) != [self.record_id]:
                    raise _changed(self.env)
                service = services[self.record_id]
                if any(self[key] != value for key, value in service.items()):
                    raise _changed(self.env)
                details = client.operations(self.record_id)
                if details.get("recordId") != self.record_id or details.get("serviceId") != self.service_id:
                    raise _changed(self.env)
                if (
                    details.get("catalogRevision") == revision
                    and details.get("originContentDigest") == self.origin_digest
                ):
                    return _describe(self.env, details, self.contract_url)
            raise _changed(self.env)

    def action_review(self):
        digest, operations = self._current()
        self.write({"openapi_digest": digest, "operations": operations, "approved_url": False})
        return _modal(self)

    def action_prepare(self):
        digest, operations = self._current()
        if not self.operations or (digest, operations) != (self.openapi_digest, self.operations):
            raise _changed(self.env)
        if self.approved_url != self.endpoint_url:
            raise UserError(self.env._("Enter the exact HTTPS endpoint confirmed independently with the provider."))
        # Use the manager's entry. No existing connection, credential or CEL variable is modified.
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("New Data Provider"),
            "res_model": "spp.data.provider",
            "views": [(False, "form")],
            "view_mode": "form",
            "target": "current",
            "context": {
                "default_name": self.name,
                "default_base_url": self.approved_url,
                "default_active": False,
                "default_auth_type": "none",
                "default_company_id": self.env.company.id,
            },
        }
