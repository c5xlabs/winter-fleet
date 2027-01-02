"""Reviewed registrations conservatively considered for each runner operation."""

HANDLERS = set(
    """\
winter_fleet.foundation.flags.flags.FlagOffError -> winter_fleet.hub.api.flag_guard.refuse_flag_off 1be2115fb3537386b4057fa023701f30ebaf45e386123db6255d8fbc578439e9
winter_fleet.foundation.flags.flags.FlagOffError -> winter_fleet.hub.api.flag_guard.refuse_flag_off transitive a811d95f75ce90cadb4ef6fc89164d907137014a6791d1f135f4b75a5e84bbad
winter_fleet.foundation.registry.interface.ServiceAbsent -> winter_fleet.hub.api.resolution.refuse_absent_service f0fe68b143db3a1998dd859112dc90b4c945664b3a6058f39dcaf549869269dd
winter_fleet.foundation.registry.interface.ServiceAbsent -> winter_fleet.hub.api.resolution.refuse_absent_service transitive a8ff508636c4c95253b7e0e24c49d51351e8cc032e6bfe8bf307bdbfeacf12cc
winter_fleet.hub.auth.memberships.MembershipRoleRefused -> winter_fleet.hub.api.members.refuse_membership_role c5ec0de2e41c981c628394954d27178b02f1ec0e121a94f4a2edc14bef0da5b6
winter_fleet.hub.domain.config.work_sources.BuiltInWorkSource -> winter_fleet.hub.api.work_source_params.refuse_built_in_work_source 06d3d22277234cf8e5d83a2f040b667a254c6684a40060d2db097517a46dc8ba
winter_fleet.hub.domain.projects.model.ProjectRequired -> winter_fleet.hub.api.project_params.refuse_project_required c7fe8991183e3ca1aa5ac6854e00b83b795769d7dca368c5dcb4a71378e36122
winter_fleet.hub.domain.projects.model.ProjectRequired -> winter_fleet.hub.api.project_params.refuse_project_required transitive 89759f58299eb828eac91348c134494575763b00ffd54a5b933a0e04d53483a6
winter_fleet.hub.domain.runners.host.HostRetired -> winter_fleet.hub.app._refuse_retired_host 730639be1f8c671f92139521f68c1279ba86182b05a29fd2ca699ccee0cb6238
winter_fleet.hub.domain.runners.host.HostRetired -> winter_fleet.hub.app._refuse_retired_host transitive 29e2d6fc8c3d2b2fa8b699249aeec4d02a1589762f26f31ed74ea463539ae7b1
winter_fleet.hub.domain.runners.registration.RunnerRetired -> winter_fleet.hub.app._refuse_retired_runner e477618eac8c66823e63731fb522db3d7b126a1069868157cdb57571a3639ee5
winter_fleet.hub.domain.runners.registration.RunnerRetired -> winter_fleet.hub.app._refuse_retired_runner transitive 1b713b92f5a59732c7987285f2de1a58c753630aa85009006d18aed40be389a0
winter_fleet.hub.tenancy.TenantClosed -> winter_fleet.hub.api.auth_session.refuse_closed_tenant 577d924ea286425d1b8aebb006e391cdd0a1fd24efe8da70d288dd74c63cf17f
winter_fleet.hub.tenancy.TenantClosed -> winter_fleet.hub.api.auth_session.refuse_closed_tenant transitive 6523f5d5caea7a88fab050e94591abe04f81d1e3ec61de6a7af6be52fdd14bd1
winter_fleet.hub.tenancy.UnknownTenant -> winter_fleet.hub.api.auth_session.refuse_closed_tenant 577d924ea286425d1b8aebb006e391cdd0a1fd24efe8da70d288dd74c63cf17f
winter_fleet.hub.tenancy.UnknownTenant -> winter_fleet.hub.api.auth_session.refuse_closed_tenant transitive 6523f5d5caea7a88fab050e94591abe04f81d1e3ec61de6a7af6be52fdd14bd1
builtins.Exception -> winter_fleet.hub.app._log_unhandled_request_error bf75524aa16fd475a8bad9482dc6c99f85eb78f6e21ba90831afa42d016945c2
builtins.Exception -> winter_fleet.hub.app._log_unhandled_request_error transitive ab53d33831ab6262733457128962f6aa20a672ba740087a2abd09e597e3a643c
fastapi.exceptions.RequestValidationError -> winter_fleet.hub.app._validation_error ec35dbd53feccdad334301e4a7afb30a7a0e8800fc58c7cb35453bb871a1229e
fastapi.exceptions.RequestValidationError -> winter_fleet.hub.app._validation_error transitive 60c516e85ce2c6c04da029af1b2f6cfbd36e2264c91b64feedc9b85872627b52
fastapi.exceptions.WebSocketRequestValidationError -> fastapi.exception_handlers.websocket_request_validation_exception_handler 32773212f2be401c23e7d840347d435f9498bb340584921433d4b18aa2b229d6
starlette.exceptions.HTTPException -> winter_fleet.hub.api.problem_exceptions.problem_http_exception b7a7604130ccac17c4e52f4a950fead605e0d4b271b0e4dc2ddd0d4f5ce34075
starlette.exceptions.HTTPException -> winter_fleet.hub.api.problem_exceptions.problem_http_exception transitive 2ef2569a2453fdcd373509913d1ec4a11aeb86687a2be0e61abec713fff3a560
""".splitlines()
)

OPERATIONS: set[tuple[str, str]] = {
    (method, path)
    for line in """\
GET /api/auth/authorize
GET /api/auth/jwks.json
GET /api/fleet/chunk-statuses
GET /api/fleet/chunks/{chunk_id}
GET /api/fleet/chunks/{chunk_id}/analytics/counts/agent-types
GET /api/fleet/chunks/{chunk_id}/analytics/counts/files
GET /api/fleet/chunks/{chunk_id}/analytics/counts/nodes
GET /api/fleet/chunks/{chunk_id}/analytics/counts/skills
GET /api/fleet/chunks/{chunk_id}/analytics/spend/graphs
GET /api/fleet/chunks/{chunk_id}/analytics/spend/nodes
GET /api/fleet/chunks/{chunk_id}/artifacts
GET /api/fleet/chunks/{chunk_id}/envelope
GET /api/fleet/chunks/{chunk_id}/findings
GET /api/fleet/chunks/{chunk_id}/findings/{finding_id}
GET /api/fleet/chunks/{chunk_id}/garden/findings
GET /api/fleet/chunks/{chunk_id}/garden/proposals/page
GET /api/fleet/chunks/{chunk_id}/transcript-segments
GET /api/fleet/chunks/{chunk_id}/work-items
GET /api/fleet/host
GET /api/fleet/identity
GET /api/fleet/questions/{question_id}
GET /api/fleet/runners/{runner_id}
GET /api/fleet/runners/{runner_id}/decisions
GET /api/fleet/scopes
GET /api/fleet/summary
GET /api/fleet/system-artifacts
GET /api/fleet/system-artifacts/{name}
GET /api/me
POST /api/fleet/chunks/{chunk_id}/completions
POST /api/fleet/chunks/{chunk_id}/decisions
POST /api/fleet/chunks/{chunk_id}/hub-access
POST /api/fleet/chunks/{chunk_id}/hub-access/renewals
POST /api/fleet/chunks/{chunk_id}/hub-advance
POST /api/fleet/chunks/{chunk_id}/pause
POST /api/fleet/chunks/{chunk_id}/release
POST /api/fleet/chunks/{chunk_id}/release-incomplete-binding
POST /api/fleet/chunks/{chunk_id}/release-throttled
POST /api/fleet/chunks/{chunk_id}/resume
POST /api/fleet/chunks/{chunk_id}/route-token
POST /api/fleet/chunks/{chunk_id}/route-token/recovery
POST /api/fleet/events
POST /api/fleet/host
POST /api/fleet/host/events
PUT /api/fleet/host/mark/icon
PUT /api/fleet/runners/{runner_id}/mark/icon
POST /api/fleet/host/runners
POST /api/fleet/host/runners/{runner_id}/retire
POST /api/fleet/queue/peek
POST /api/fleet/routes
POST /api/fleet/sign-ins/confirm
POST /api/fleet/runners
POST /api/fleet/sentinels/conversations/{conversation_id}/end
POST /api/fleet/sentinels/conversations/{conversation_id}/invocations
POST /api/fleet/sentinels/conversations/{conversation_id}/renewals
POST /api/fleet/sentinels/conversations/{conversation_id}/turns
POST /api/fleet/sentinels/conversations/{conversation_id}/wakes/{wake_id}/closed
POST /api/fleet/sentinels/conversations/{conversation_id}/wakes/{wake_id}/started
POST /api/fleet/sentinels/take
POST /api/fleet/transcripts
POST /api/hosts
POST /api/fleet/chunks/{chunk_id}/artifact-check
POST /api/fleet/chunks/{chunk_id}/check-plan
""".splitlines()
    for method, _, path in [line.partition(" ")]
}

HTTP_HANDLER = "winter_fleet.hub.api.problem_exceptions.problem_http_exception"
PROBLEM_EXCEPTION = "winter_fleet.hub.api.problem_exceptions.ProblemHTTPException"
DIRECT_ENDPOINTS = {
    ("POST", "/api/fleet/chunks/{chunk_id}/check-plan"): ("check_plan", PROBLEM_EXCEPTION),
    ("POST", "/api/fleet/chunks/{chunk_id}/artifact-check"): ("check_artifact", PROBLEM_EXCEPTION),
    ("POST", "/api/fleet/chunks/{chunk_id}/hub-advance"): ("hub_advance", PROBLEM_EXCEPTION),
    ("GET", "/api/fleet/chunks/{chunk_id}/findings/{finding_id}"): ("get_chunk_finding", PROBLEM_EXCEPTION),
    ("POST", "/api/fleet/chunks/{chunk_id}/decisions"): ("submit_decision", PROBLEM_EXCEPTION),
    ("GET", "/api/fleet/runners/{runner_id}"): ("get_runner", PROBLEM_EXCEPTION),
    ("PUT", "/api/fleet/runners/{runner_id}/mark/icon"): ("upload_runner_mark_icon", PROBLEM_EXCEPTION),
    ("GET", "/api/fleet/chunks/{chunk_id}/transcript-segments"): (
        "get_lease_transcript_segments",
        "fastapi.exceptions.HTTPException",
    ),
    ("GET", "/api/fleet/chunks/{chunk_id}/garden/proposals/page"): ("get_garden_proposals_page", PROBLEM_EXCEPTION),
    ("GET", "/api/fleet/questions/{question_id}"): ("get_question", PROBLEM_EXCEPTION),
    ("GET", "/api/fleet/chunks/{chunk_id}/artifacts"): ("get_chunk_artifacts", PROBLEM_EXCEPTION),
    ("GET", "/api/fleet/chunks/{chunk_id}/envelope"): ("get_envelope", PROBLEM_EXCEPTION),
    ("POST", "/api/fleet/chunks/{chunk_id}/completions"): ("submit_completion", PROBLEM_EXCEPTION),
}
DIRECT_DISPATCH: dict[tuple[str, str], dict[str, set[str]]] = {
    operation: {HTTP_HANDLER: {f"winter_fleet.hub.api.fleet.{name} raises {exception}"}}
    for operation, (name, exception) in DIRECT_ENDPOINTS.items()
}
DIRECT_DISPATCH.update(
    {
        operation: {HTTP_HANDLER: {f"winter_fleet.hub.api.idp.idp_enabled raises {PROBLEM_EXCEPTION}"}}
        for operation in (("GET", "/api/auth/authorize"), ("GET", "/api/auth/jwks.json"))
    }
)
#: A host's runner placement is reached by a runner's host, and its gate refuses a machine credential directly.
DIRECT_DISPATCH[("POST", "/api/hosts")] = {
    HTTP_HANDLER: {f"winter_fleet.hub.api.access.request_access raises {PROBLEM_EXCEPTION}"}
}
#: A runner's pause and resume locate the chunk to judge the person they name before the route runs.
DIRECT_DISPATCH.update(
    {
        ("POST", f"/api/fleet/chunks/{{chunk_id}}/{verb}"): {
            HTTP_HANDLER: {f"winter_fleet.hub.api.fleet_named_person.runner_controls_chunk raises {PROBLEM_EXCEPTION}"}
        }
        for verb in ("pause", "resume")
    }
)
