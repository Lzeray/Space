"""Typed local errors for the program pipeline."""
from __future__ import annotations


class SpaceError(RuntimeError):
    code = "SPACE_ERROR"


class UnknownOperatorError(SpaceError):
    code = "UNKNOWN_OPERATOR"


class ProgramValidationError(SpaceError):
    code = "INVALID_PROGRAM"


class DuplicateKeyError(ProgramValidationError):
    code = "DUPLICATE_KEY"


class SlotBindingError(SpaceError):
    code = "SLOT_BINDING"


class SlotValidationError(SlotBindingError):
    code = "INVALID_SLOT_VALUE"


class AccessDeniedError(SpaceError):
    code = "ACCESS_DENIED"


class AccessRevokedError(SpaceError):
    code = "ACCESS_REVOKED"


class SemanticVerificationError(SpaceError):
    code = "SEMANTIC_MISMATCH"


class EvidenceBlockedError(SpaceError):
    code = "EVIDENCE_BLOCKED"


class IndexUnavailableError(SpaceError):
    code = "INDEX_UNAVAILABLE"


class ProgramExecutionError(SpaceError):
    code = "EXECUTION_ERROR"


class CloudResponseError(SpaceError):
    code = "CLOUD_RESPONSE_INVALID"
