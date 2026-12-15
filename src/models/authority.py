"""Local authority profile, SQLite authorizer and display-time release gate."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from src.models.errors import AccessDeniedError, AccessRevokedError, ProgramExecutionError
from src.models.schema import RELATIONS


@dataclass
class SecurityProfile:
    name: str
    allowed_relations: frozenset[str]
    allowed_fields: dict[str, frozenset[str]] | None = None
    active: bool = True
    revision: int = 1

    def revoke(self) -> None:
        self.active = False
        self.revision += 1

    def restore(self) -> None:
        self.active = True
        self.revision += 1

    def allows_relation(self, relation: str) -> bool:
        return self.active and relation in self.allowed_relations

    def allows_field(self, relation: str, field_name: str) -> bool:
        if not self.allows_relation(relation):
            return False
        if field_name == "__prov":
            return True
        if field_name not in RELATIONS.get(relation, ()):
            return False
        if self.allowed_fields is None or relation not in self.allowed_fields:
            return True
        return field_name in self.allowed_fields[relation]

    def check(self, relations: set[str], fields: dict[str, set[str]] | list[tuple[str, str]]) -> None:
        if not self.active:
            raise AccessRevokedError(f"Profile {self.name} is revoked")
        for rel in relations:
            if not self.allows_relation(rel):
                raise AccessDeniedError(f"Relation {rel} is not allowed for profile {self.name}")
        pairs = fields.items() if isinstance(fields, dict) else fields
        if isinstance(fields, dict):
            for rel, flds in fields.items():
                for f in flds:
                    if not self.allows_field(rel, f):
                        raise AccessDeniedError(f"Field {rel}.{f} is denied for profile {self.name}")
        else:
            for rel, f in fields:
                if not self.allows_field(rel, f):
                    raise AccessDeniedError(f"Field {rel}.{f} is denied for profile {self.name}")


def default_profile() -> SecurityProfile:
    """Profile of an authorised employee for the demo stand.

    It grants business and contact fields required by the learning-set task
    families.  Passport/SNILS fields are not exposed as public relations at
    all.  Tests can create narrower profiles or revoke this one.
    """
    return SecurityProfile(
        name="authorised_employee",
        allowed_relations=frozenset(RELATIONS.keys()),
        allowed_fields=None,
    )


# SQLite authorizer action names allowed for compiled read-only queries.
ALLOWED_ACTION_NAMES = {
    "SQLITE_SELECT", "SQLITE_READ", "SQLITE_FUNCTION", "SQLITE_RECURSIVE",
}
DENIED_ACTION_NAMES = {
    "SQLITE_ATTACH", "SQLITE_DETACH", "SQLITE_PRAGMA", "SQLITE_INSERT",
    "SQLITE_UPDATE", "SQLITE_DELETE", "SQLITE_CREATE_TABLE",
    "SQLITE_CREATE_INDEX", "SQLITE_CREATE_VIEW", "SQLITE_CREATE_TRIGGER",
    "SQLITE_CREATE_VTABLE", "SQLITE_DROP_TABLE", "SQLITE_DROP_INDEX",
    "SQLITE_DROP_VIEW", "SQLITE_DROP_TRIGGER", "SQLITE_DROP_VTABLE",
    "SQLITE_ALTER_TABLE", "SQLITE_REINDEX", "SQLITE_ANALYZE",
    "SQLITE_TRANSACTION", "SQLITE_SAVEPOINT",
}


def install_read_only_authorizer(con: sqlite3.Connection) -> None:
    """Deny ATTACH, writes, DDL, pragmas and transactions on the connection."""
    allowed = {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
    }
    recursive = getattr(sqlite3, "SQLITE_RECURSIVE", None)
    if isinstance(recursive, int):
        allowed.add(recursive)

    def authorizer(action: int, arg1: Any, arg2: Any, dbname: Any, source: Any) -> int:
        if action in allowed:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    con.set_authorizer(authorizer)


@dataclass
class ExecutionSeal:
    result_sha256: str
    profile_name: str
    profile_revision: int
    output_fields: tuple[tuple[str, str], ...] = ()


class OutputGate:
    """Independent final gate before showing an answer to an employee."""

    def __init__(self, profile: SecurityProfile):
        self.profile = profile

    def reveal(self, result: Any) -> Any:
        if not self.profile.active:
            raise AccessRevokedError("Access revoked before displaying the result")
        if self.profile.revision != result.seal.profile_revision:
            raise AccessRevokedError("Access profile changed before displaying the result")
        expected = compute_result_seal(result)
        if expected != result.seal.result_sha256:
            raise ProgramExecutionError("Result integrity check failed before display")
        for relation, field_name in result.seal.output_fields:
            if not self.profile.allows_field(relation, field_name):
                raise AccessDeniedError("An output field is no longer allowed by the profile")
        return result


def compute_result_seal(result: Any) -> str:
    payload = {
        "data": result.data,
        "text": result.text,
        "status": result.status,
        "incomplete": result.incomplete,
    }
    raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()
