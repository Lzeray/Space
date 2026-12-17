"""Typed local errors for the program pipeline."""
from __future__ import annotations


class PrivacyError(RuntimeError):
    code = "PRIVACY_ERROR"


class UnknownOperatorError(PrivacyError):
    code = "UNKNOWN_OPERATOR"


class ProgramValidationError(PrivacyError):
    code = "INVALID_PROGRAM"


class DuplicateKeyError(ProgramValidationError):
    code = "DUPLICATE_KEY"


class SlotBindingError(PrivacyError):
    code = "SLOT_BINDING"


class SlotValidationError(SlotBindingError):
    code = "INVALID_SLOT_VALUE"


class AccessDeniedError(PrivacyError):
    code = "ACCESS_DENIED"


class AccessRevokedError(PrivacyError):
    code = "ACCESS_REVOKED"


class SemanticVerificationError(PrivacyError):
    code = "SEMANTIC_MISMATCH"


class EvidenceBlockedError(PrivacyError):
    code = "EVIDENCE_BLOCKED"


class IndexUnavailableError(PrivacyError):
    code = "INDEX_UNAVAILABLE"


class ProgramExecutionError(PrivacyError):
    code = "EXECUTION_ERROR"


class CloudResponseError(PrivacyError):
    code = "CLOUD_RESPONSE_INVALID"
