"""Who may do what with scans and their files: the only place these role rules live (D49).

Endpoints and services ask `require(user, action)` and never compare roles themselves, so the
planned account tiers (docs/progress.md, "Later improvements") change only this module and its
tests. A test fails if code outside the account modules looks at a user's role.

Two separate checks protect user data:
1. This module: may this kind of account do this at all? (403 if not)
2. The database query: is it this user's own scan or file? Every query filters by owner, and
   another user's data is reported as not found (404), so ids cannot be probed
   (SECURITY.md section 5). Nothing here grants access to another user's scans or
   reports: admins see accounts and the audit log, never a scan.
"""

from enum import StrEnum

from app.models import User, UserRole


class Action(StrEnum):
    UPLOAD_SCAN = "upload_scan"
    VIEW_SCAN = "view_scan"  # status and facts card of one's own scan
    DOWNLOAD_SCAN_FILE = "download_scan_file"  # cleaned image and mask (M5)
    DELETE_SCAN = "delete_scan"  # with its result, files and report (M7)
    CREATE_REPORT = "create_report"  # about one's own finished scan (M6)
    VIEW_REPORT = "view_report"
    DOWNLOAD_REPORT = "download_report"  # the PDF
    VIEW_REPORT_TRAIL = "view_report_trail"  # how the report was made and checked (D211)
    REVIEW_REPORT = "review_report"  # edit and approve one's own report (D212)
    VIEW_PATIENT_DETAILS = "view_patient_details"  # of one's own scan (D207)
    CHANGE_PATIENT_DETAILS = "change_patient_details"  # add, change, delete
    EXPORT_DATA = "export_data"  # everything of one's own in one zip (M7)
    MANAGE_USERS = "manage_users"  # the admin page: list, role, two-factor reset (M7)
    VIEW_AUDIT_LOG = "view_audit_log"  # and check its chain
    VIEW_EVALUATIONS = "view_evaluations"  # the Research page: figures of the models (D219)
    DELETE_ACCOUNT = "delete_account"  # one's own, with everything in it (M7)


_ALL_ROLES = frozenset(UserRole)

# Every role may do almost everything with its own scans. Tiers will narrow this table.
_RULES: dict[Action, frozenset[UserRole]] = {
    Action.UPLOAD_SCAN: _ALL_ROLES,
    Action.VIEW_SCAN: _ALL_ROLES,
    Action.DOWNLOAD_SCAN_FILE: _ALL_ROLES,
    Action.DELETE_SCAN: _ALL_ROLES,
    Action.CREATE_REPORT: _ALL_ROLES,
    Action.VIEW_REPORT: _ALL_ROLES,
    Action.DOWNLOAD_REPORT: _ALL_ROLES,
    # A report "reviewed and approved" must have been read by a clinician (owner's answer, D212).
    Action.VIEW_REPORT_TRAIL: frozenset({UserRole.CLINICIAN}),
    Action.REVIEW_REPORT: frozenset({UserRole.CLINICIAN}),
    Action.VIEW_PATIENT_DETAILS: _ALL_ROLES,
    Action.CHANGE_PATIENT_DETAILS: _ALL_ROLES,
    Action.EXPORT_DATA: _ALL_ROLES,
    Action.MANAGE_USERS: frozenset({UserRole.ADMIN}),
    Action.VIEW_AUDIT_LOG: frozenset({UserRole.ADMIN}),
    # Technical figures with model names: not for clinical accounts (owner's decision, D219).
    Action.VIEW_EVALUATIONS: frozenset({UserRole.RESEARCHER, UserRole.ADMIN}),
    # Admins give up that role first, on the command line (D119).
    Action.DELETE_ACCOUNT: _ALL_ROLES - {UserRole.ADMIN},
}

# The admin pages. An admin without two-factor gets none of them (D250). The database refuses such
# an account already (users.admin_has_totp); this holds even if that rule is ever lost.
_ADMIN_ACTIONS = frozenset({Action.MANAGE_USERS, Action.VIEW_AUDIT_LOG})

NOT_ALLOWED = "Your account cannot do this."
ADMIN_NEEDS_TWO_FACTOR = "Turn on two-factor authentication in Settings to use the admin pages."


class PermissionDeniedError(Exception):
    def __init__(self, action: Action, message: str = NOT_ALLOWED) -> None:
        super().__init__(message)
        self.action = action


def is_allowed(user: User, action: Action) -> bool:
    # An action missing from the table is refused for everyone (fail closed).
    return (
        user.is_email_verified
        and user.role in _RULES.get(action, frozenset())
        and not _needs_two_factor(user, action)
    )


def _needs_two_factor(user: User, action: Action) -> bool:
    return action in _ADMIN_ACTIONS and user.role is UserRole.ADMIN and not user.has_totp


def require(user: User, action: Action) -> None:
    if not is_allowed(user, action):
        if _needs_two_factor(user, action):
            raise PermissionDeniedError(action, ADMIN_NEEDS_TWO_FACTOR)
        raise PermissionDeniedError(action)
