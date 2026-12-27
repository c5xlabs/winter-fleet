"""Refusals shared by role and grant changes."""

from winter_fleet.hub.api.problem_exceptions import ProblemHTTPException
from winter_fleet.wire.access import GrantRefusedProblem


def grant_refused(status_code: int, detail: str) -> ProblemHTTPException:
    def problem(*, instance: str) -> GrantRefusedProblem:
        return GrantRefusedProblem(
            type="urn:blizzard:problem:grant-refused",
            title="Grant change refused",
            detail=detail,
            status=status_code,
            instance=instance,
        )

    return ProblemHTTPException(problem)
