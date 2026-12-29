"""Source-reviewed producer candidates for the real GET /api/me operation."""

SESSION_PRODUCERS = {
    ("winter_fleet.hub.api.auth_session.resolve_identity", "ProblemHTTPException(_disabled)"),
    (
        "winter_fleet.hub.api.auth_session.resolve_identity",
        "ProblemHTTPException(partial(problems.authentication_required_problem, detail='session required'))",
    ),
}
KEY_PRODUCERS = {
    ("winter_fleet.hub.api.auth_session.key_identity", "ProblemHTTPException(_disabled)"),
    ("winter_fleet.hub.api.auth_session.key_identity", "ProblemHTTPException(partial(_inactive, target))"),
    (
        "winter_fleet.hub.api.auth_session.key_identity",
        "ProblemHTTPException(partial(authentication_unresolved_problem, detail='Unknown access key.'))",
    ),
}
STEP_ENDED = (
    "winter_fleet.hub.api.auth_session.resolve_identity",
    "ProblemHTTPException(problems.step_ended_problem)",
)
AGENT_MISMATCH = (
    "winter_fleet.hub.api.auth_session._check_agent_tenant",
    "ProblemHTTPException(problems.tenant_credential_mismatch_problem)",
)

REVIEWED = {
    ("GET", "/api/me"): {
        *SESSION_PRODUCERS,
        *KEY_PRODUCERS,
        (
            "winter_fleet.hub.api.auth_session._no_such_tenant",
            "ProblemHTTPException(problems.tenant_not_found_problem)",
        ),
        (
            "winter_fleet.hub.api.auth_session._tenant_headers_disagree",
            "ProblemHTTPException(problems.tenant_headers_disagree_problem)",
        ),
        STEP_ENDED,
        (
            "winter_fleet.hub.api.me.me",
            "problem_response(authentication_required_problem(instance=request.url.path, detail='not authenticated'))",
        ),
        # This response model is a conservative census candidate, not a refusal.
        (
            "winter_fleet.hub.api.me.me",
            "MeResponse(user_id=identity.user_id, username=identity.username, display_name=identity.display_name, role=role, permissions=[*sorted(permissions)], assignable_roles=[*ASSIGNABLE_ROLES], tenants=[t.tenant for t in held], hub_admin=identity.hub_admin, public_url=config.public_address, grants=[_grant_ref(g) for g in grants], reach=_reach_view(reach), sign_in=mode != AUTH_MODE_NONE)",
        ),
        (
            "winter_fleet.hub.api.problem_rendering.problem_response",
            "JSONResponse(content=content, status_code=problem.status, headers=headers, media_type=PROBLEM_MEDIA_TYPE)",
        ),
    },
}
