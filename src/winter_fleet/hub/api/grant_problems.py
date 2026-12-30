"""Refusals shared by role and grant changes."""

from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.wire.access import GrantRefusedProblem, RoleNotFoundProblem


def grant_refused(status_code: int, detail: str, *, missing_actor: bool = False) -> ProblemHTTPException:
    def problem(*, instance: str) -> GrantRefusedProblem:
        return GrantRefusedProblem(
            type="urn:blizzard:problem:grant-refused",
            title="Grant change refused",
            detail=detail,
            missing_actor=missing_actor,
            status=status_code,
            instance=instance,
        )

    return ProblemHTTPException(problem)


def role_not_found() -> ProblemHTTPException:
    def problem(*, instance: str) -> RoleNotFoundProblem:
        return RoleNotFoundProblem(
            type="urn:blizzard:problem:role-not-found",
            title="Role not found",
            detail="The built-in role has been removed.",
            status=422,
            instance=instance,
        )

    return ProblemHTTPException(problem)
