"""The hub identity area's registrations: every identity repository and service, the OAuth provider registry over its
HTTP client, the IdP signing keys, the login throttle and the trusted-proxy set, and each tenant's invitation service.

Every registration is at the process lifetime but the invitation service, which is the tenant's own over its invitation
writer. Configured inputs are read from the boot :class:`HubConfig`: the OAuth providers and the signing keys exist only
under ``oauth`` auth, as the hosted app has always gated them. The HTTP client is a process resource that closes only
the client it opened; a caller-supplied client enters as a borrowed value and is never closed. The store-free graph
declares the whole area absent."""

from __future__ import annotations

from collections.abc import Generator, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, cast

import httpx2

from winter_fleet.foundation.clock import IClock
from winter_fleet.foundation.flags import Flags
from winter_fleet.foundation.forwarded import TrustedProxies
from winter_fleet.foundation.logging import get_logger
from winter_fleet.foundation.platform_tracing.handle import IInstrumentClient
from winter_fleet.foundation.registry.interface import Lifetime, Ref, Registry, port
from winter_fleet.hub.auth.automation import AutomationIdentities, IdentityDirectory, IdentityUses, IReadIdentityUses
from winter_fleet.hub.auth.credential_reads import SnapshotCredentials
from winter_fleet.hub.auth.devices import Devices
from winter_fleet.hub.auth.errors import RepoErrorFactory
from winter_fleet.hub.auth.facts import AuthFactsService
from winter_fleet.hub.auth.grants import IReachListener, IReadTenantGrants
from winter_fleet.hub.auth.held import HeldWork
from winter_fleet.hub.auth.hub_admins import HubAdministrators
from winter_fleet.hub.auth.identities import IReadIdentityRepository
from winter_fleet.hub.auth.identity_transaction import IIdentityTransactions
from winter_fleet.hub.auth.internal.auth_facts_repository import AuthFactsRepository
from winter_fleet.hub.auth.internal.auth_state_repository import AuthStateRepository
from winter_fleet.hub.auth.internal.automation_repository import AutomationRepository
from winter_fleet.hub.auth.internal.grant_repository import TenantGrants
from winter_fleet.hub.auth.internal.hub_admin_repository import HubAdminRepository
from winter_fleet.hub.auth.internal.identity_repository import IdentityRepository
from winter_fleet.hub.auth.internal.identity_transaction import IdentityTransactions
from winter_fleet.hub.auth.internal.key_standing import KeyStanding
from winter_fleet.hub.auth.internal.membership_repository import MembershipRepository
from winter_fleet.hub.auth.internal.role_repository import RoleRepository
from winter_fleet.hub.auth.internal.session_repository import SessionRepository
from winter_fleet.hub.auth.internal.superuser_bootstrap_repository import SuperuserBootstrapRepository
from winter_fleet.hub.auth.internal.tenant_identity_repository import TenantIdentityRepository
from winter_fleet.hub.auth.internal.tenant_member_repository import TenantMemberRepository
from winter_fleet.hub.auth.internal.user_repository import UserRepository
from winter_fleet.hub.auth.invitations import InvitationService, InvitationWriters, IWriteInvitationRepository
from winter_fleet.hub.auth.key_admission import KeyAdmission, KeyReads
from winter_fleet.hub.auth.key_management import KeyListing, KeyManagement, KeyStores
from winter_fleet.hub.auth.memberships import IReadMembershipRepository, TenantMembers
from winter_fleet.hub.auth.oauth.providers import configured_providers
from winter_fleet.hub.auth.oauth.registry import IOAuthProviderRegistry
from winter_fleet.hub.auth.reach import AutomationIdentity
from winter_fleet.hub.auth.roles import TenantRoles
from winter_fleet.hub.auth.service import AuthService
from winter_fleet.hub.auth.sessions import IReadSessionRepository
from winter_fleet.hub.auth.sign_in import SignIn
from winter_fleet.hub.auth.signing import SigningKeyService
from winter_fleet.hub.auth.throttle import LiveIpThrottle
from winter_fleet.hub.auth.users import IReadUserRepository
from winter_fleet.hub.config import AUTH_MODE_NONE, AUTH_MODE_OAUTH, HubConfig
from winter_fleet.hub.domain.accountability.enforcement import LiveStartEnforcement
from winter_fleet.hub.domain.accountability.people import AccountablePeople, SignInMode
from winter_fleet.hub.domain.chunk.model import Chunk
from winter_fleet.hub.domain.chunk.ports.facts import IReadChunkFactsRepository
from winter_fleet.hub.domain.execution.facts import RunnerNoteAccess
from winter_fleet.hub.domain.graph.model import IReadGraphRepository
from winter_fleet.hub.domain.graph.reach import acts
from winter_fleet.hub.domain.kernel.transactions import LockedTransaction, ReadTransaction
from winter_fleet.hub.domain.projects.model import ProjectId
from winter_fleet.hub.layout import SIGNING_KEYS_PARTS
from winter_fleet.hub.scopes.environ import HubEnviron
from winter_fleet.hub.settings.source import HubConfigSource
from winter_fleet.hub.store.errors import HubStoreConnections
from winter_fleet.hub.tenancy import STORE_UNAVAILABLE, StoreScope, TenantId

#: The timeout of the HTTP client the hub opens for its OAuth providers.
_OAUTH_TIMEOUT_SECONDS = 15.0


class BorrowedOAuthClient:
    """The OAuth HTTP client a caller supplied, or ``None`` when the hub opens its own; the hub never closes it."""

    def __init__(self, client: httpx2.Client | None) -> None:
        self._client = client

    def lent(self) -> httpx2.Client | None:
        """The lent client, or ``None`` when the hub is to open its own."""
        return self._client


def repo_errors() -> RepoErrorFactory:
    """The identity adapters' one error factory."""
    return RepoErrorFactory(get_logger("winter_fleet.hub.auth"))


def identity_transactions(connections: HubStoreConnections, errors: RepoErrorFactory) -> IdentityTransactions:
    """The identity unit-of-work opener."""
    return IdentityTransactions(connections, errors, connections.errors)


def adopt_operator_work(transactions: IIdentityTransactions, tenant: TenantId, *, at: datetime) -> None:
    """Bind the boot-time membership choice and its tenant write to one identity transaction."""
    with transactions.begin() as writes:
        store = writes.tenant_connections(StoreScope(tenant))
        user_id = MembershipRepository(store).carry_over_person(tenant)
        if user_id is not None:
            writes.adopt_operator_work(tenant, user_id, at)


def auth_facts(repository: AuthFactsRepository, clock: IClock) -> AuthFactsService:
    """The auth/security fact log's recorder."""
    return AuthFactsService(facts=repository, clock=clock)


def auth_service(
    flags: Flags,
    snapshot_credentials: SnapshotCredentials,
    errors: RepoErrorFactory,
    store: HubStoreConnections,
    users: UserRepository,
    identities: IdentityRepository,
    sessions: SessionRepository,
    auth_state: AuthStateRepository,
    clock: IClock,
    superuser_bootstrap: SuperuserBootstrapRepository,
    facts: AuthFactsService,
    memberships: MembershipRepository,
    hub_admins: HubAdminRepository,
    transactions: IdentityTransactions,
    invitations: InvitationWriters,
    source: HubConfigSource,
    reach: IReachListener,
) -> AuthService:
    """Mint, resolve and slide sessions over the identity repositories, their lengths read live through ``source``."""

    @contextmanager
    def snapshot() -> Generator[KeyReads, None, None]:
        with store.read_transaction("admit_access_key") as borrowed:
            yield KeyReads(
                snapshot_credentials(borrowed),
                KeyStanding(borrowed),
                TenantGrants(borrowed),
                MembershipRepository(borrowed),
                UserRepository(borrowed, errors),
            )

    return AuthService(
        keys=KeyAdmission(snapshot, KeyStanding(store).touch, clock)
        if "access-keys" in flags.known and flags.on("access-keys")
        else None,
        users=users,
        identities=identities,
        sessions=sessions,
        auth_state=auth_state,
        clock=clock,
        superuser_bootstrap=superuser_bootstrap,
        auth_facts=facts,
        memberships=memberships,
        hub_admins=hub_admins,
        transactions=transactions,
        invitations=invitations,
        idle_ttl=lambda: source.current().auth.session_idle,
        absolute_max_age=lambda: source.current().auth.session_max_age,
        reach=reach,
    )


def identity_uses(sentinels: IReadIdentityUses) -> IdentityUses:
    """The register of everything that acts as an identity."""
    uses = IdentityUses()
    uses.register(sentinels.uses)
    return uses


def key_management(
    access_key_store: KeyStores,
    transactions: IdentityTransactions,
    clock: IClock,
    reach: IReachListener,
    connections: HubStoreConnections,
) -> KeyManagement:
    def read(tenant: TenantId, owner: str | None, now: datetime, key_id: str | None) -> KeyListing:
        with connections.read_transaction("list_keys") as snapshot:
            store = snapshot.scoped(StoreScope(tenant))
            rows = access_key_store(store).recent(now - timedelta(days=90), owner, key_id)
            return KeyListing(AutomationRepository(store).grant_directory(), now, rows)

    def choices(tenant: TenantId) -> tuple[IdentityDirectory, int]:
        with connections.read_transaction("key_choices") as snapshot:
            store = snapshot.scoped(StoreScope(tenant))
            return AutomationRepository(store).grant_directory(), access_key_store(store).limit()

    return KeyManagement(
        transactions,
        clock,
        reach,
        access_key_store,
        lambda store: AutomationRepository(store).grant_directory(),
        read,
        choices,
    )


def automation_identities(
    transactions: IdentityTransactions,
    uses: IdentityUses,
    clock: IClock,
    reach: IReachListener,
) -> AutomationIdentities:
    def read_directory(
        tenant: TenantId, projects: frozenset[ProjectId] | None, transaction: ReadTransaction | None
    ) -> IdentityDirectory:
        with transactions.authority_snapshot(tenant, "list_automation_identities", transaction) as snapshot:
            return AutomationRepository(snapshot.scoped(StoreScope(tenant))).directory(clock.now(), projects)

    def read_identity(
        tenant: TenantId, identity_id: str, transaction: ReadTransaction | None
    ) -> AutomationIdentity | None:
        with transactions.authority_snapshot(tenant, "find_automation_identity", transaction) as snapshot:
            return AutomationRepository(snapshot.scoped(StoreScope(tenant))).find(identity_id)

    return AutomationIdentities(
        transactions,
        AutomationRepository,
        uses,
        clock,
        reach,
        read_directory,
        read_identity,
    )


def tenant_roles(
    transactions: IdentityTransactions, clock: IClock, reach: IReachListener, keys: KeyManagement
) -> TenantRoles:
    return TenantRoles(transactions, clock, reach, keys, RoleRepository)


def tenant_members(
    access_key_store: KeyStores,
    memberships: MembershipRepository,
    grants: TenantGrants,
    hub_admins: HubAdminRepository,
    transactions: IdentityTransactions,
    facts: AuthFactsService,
    clock: IClock,
    reach: IReachListener,
    enforcement: LiveStartEnforcement,
    flags: Flags,
) -> TenantMembers:
    """Change a tenant's memberships in one identity unit of work."""
    return TenantMembers(
        keys=access_key_store,
        enforcement=enforcement,
        flags=flags,
        memberships=memberships,
        grants=grants,
        hub_admins=hub_admins,
        snapshot=transactions.member_snapshot,
        transactions=transactions,
        auth_facts=facts,
        clock=clock,
        reach=reach,
    )


def hub_administrators(
    hub_admins: HubAdminRepository, users: UserRepository, transactions: IdentityTransactions, clock: IClock
) -> HubAdministrators:
    """List, grant and revoke the hub administrator role."""
    return HubAdministrators(hub_admins=hub_admins, users=users, transactions=transactions, clock=clock)


def open_oauth_client(borrowed: BorrowedOAuthClient, instrument: IInstrumentClient) -> Iterator[httpx2.Client]:
    """The one HTTP client the OAuth providers share, instrumented. Closes only the client it opened."""
    lent = borrowed.lent()
    client = lent if lent is not None else httpx2.Client(timeout=_OAUTH_TIMEOUT_SECONDS)
    try:
        instrument(client)
        yield client
    finally:
        if lent is None:
            client.close()


def oauth_registry(config: HubConfig, environ: HubEnviron, client: httpx2.Client) -> IOAuthProviderRegistry:
    """The configured OAuth providers — none outside ``oauth`` auth, where there is no login mechanism to serve."""
    providers = config.auth.oauth_providers if config.auth.mode == AUTH_MODE_OAUTH else ()
    return configured_providers(providers, environ=environ.values, http_client=client)


def signing_keys(config: HubConfig) -> SigningKeyService | None:
    """The IdP signing-key lifecycle, built only under ``oauth`` auth: any other deployment never touches disk for a
    keypair it will never mint or publish."""
    if config.auth.mode != AUTH_MODE_OAUTH:
        return None
    return SigningKeyService(config.data_dir.joinpath(*SIGNING_KEYS_PARTS))


def sign_in_mode(config: HubConfig) -> SignInMode:
    """Whether people sign in: always, but under ``none`` auth."""
    return SignInMode(on=config.auth.mode != AUTH_MODE_NONE)


def login_throttle(clock: IClock, config: HubConfig) -> LiveIpThrottle:
    """The per-IP login throttle, whose limits are read from the live config on each request."""
    if not config.auth.login_throttle.enabled:
        get_logger("winter_fleet.hub").warning("sign-ins are unthrottled", key="auth.login_throttle.enabled")
    return LiveIpThrottle(clock=clock)


def trusted_proxies(config: HubConfig) -> TrustedProxies:
    """The configured reverse-proxy trust set."""
    return TrustedProxies.parse(config.trusted_proxies)


def runner_note_access(
    scope: StoreScope,
    flags: Flags,
    service: AutomationIdentities,
    members: TenantMembers,
    accountable: AccountablePeople,
    graphs: IReadGraphRepository,
    facts: IReadChunkFactsRepository,
) -> RunnerNoteAccess:
    held = HeldWork(scope.tenant, service, members, accountable)

    def refuses(chunk: Chunk, author: str | None, transaction: LockedTransaction) -> bool:
        if not flags.on("agent-access") or not chunk.can_receive_grants():
            return False
        standing = facts.load_facts(chunk.chunk_id, transaction=transaction)
        if standing is None or not standing.promoted:
            return False
        graph = graphs.get_many([chunk.graph_id], transaction=transaction).get(chunk.graph_id)
        if graph is None or not acts(graph, lambda name: graphs.get_enabled_by_name(name, transaction=transaction)):
            return False
        return (
            not author
            or held.chunk_refusal(held.person(author, transaction=transaction), chunk, transaction=transaction)
            is not None
        )

    return RunnerNoteAccess(refuses)


def invitation_service(
    scope: StoreScope,
    invitations: IWriteInvitationRepository,
    writers: InvitationWriters,
    transactions: IdentityTransactions,
    clock: IClock,
) -> InvitationService:
    """The tenant's invitation service: it reads through ``invitations`` and writes inside identity units."""
    return InvitationService(
        tenant=lambda: scope.tenant,
        invitations=invitations,
        writers=writers,
        transactions=transactions,
        clock=clock,
    )


#: The process keys the area registers, for the store-free graph to declare absent.
_PROCESS_KEYS: tuple[Any, ...] = (
    RepoErrorFactory,
    UserRepository,
    IdentityRepository,
    SessionRepository,
    AuthStateRepository,
    SuperuserBootstrapRepository,
    AuthFactsRepository,
    HubAdminRepository,
    MembershipRepository,
    TenantGrants,
    IdentityTransactions,
    AuthFactsService,
    AuthService,
    TenantMembers,
    TenantRoles,
    IdentityUses,
    IReadIdentityUses,
    AutomationIdentities,
    KeyManagement,
    Devices,
    HubAdministrators,
    SignIn,
    httpx2.Client,
    IOAuthProviderRegistry,
    cast("Any", SigningKeyService | None),
    LiveIpThrottle,
    TrustedProxies,
    SignInMode,
    IReadUserRepository,
    IReadMembershipRepository,
    IReadTenantGrants,
    IIdentityTransactions,
    IReadSessionRepository,
    IReadIdentityRepository,
)


def register(
    registry: Registry, *, invitations: Ref[IWriteInvitationRepository], sentinel_uses: Ref[IReadIdentityUses]
) -> None:
    """Declare the identity area: its repositories and services at the process, and each tenant's invitation service
    over the tenant's ``invitations`` store, which its write port aliases. ``sentinel_uses`` answers which sentinels
    act as an identity."""
    registry.context(port(BorrowedOAuthClient), lifetime=Lifetime.PROCESS)
    registry.factory(repo_errors, lifetime=Lifetime.PROCESS)
    users = registry.service(UserRepository, lifetime=Lifetime.PROCESS)
    identities = registry.service(IdentityRepository, lifetime=Lifetime.PROCESS)
    sessions = registry.service(SessionRepository, lifetime=Lifetime.PROCESS)
    registry.service(AuthStateRepository, lifetime=Lifetime.PROCESS)
    registry.service(SuperuserBootstrapRepository, lifetime=Lifetime.PROCESS)
    registry.service(AuthFactsRepository, lifetime=Lifetime.PROCESS)
    registry.service(HubAdminRepository, lifetime=Lifetime.PROCESS)
    memberships = registry.service(MembershipRepository, lifetime=Lifetime.PROCESS)
    tenant_grants = registry.service(TenantGrants, lifetime=Lifetime.PROCESS)
    transactions = registry.factory(identity_transactions, lifetime=Lifetime.PROCESS)
    registry.factory(auth_facts, lifetime=Lifetime.PROCESS)
    auth = registry.factory(auth_service, lifetime=Lifetime.PROCESS)
    registry.factory(tenant_members, lifetime=Lifetime.PROCESS)
    registry.alias(port(IReadIdentityUses), sentinel_uses)
    registry.factory(identity_uses, lifetime=Lifetime.PROCESS)
    registry.factory(automation_identities, lifetime=Lifetime.PROCESS)
    registry.factory(key_management, lifetime=Lifetime.PROCESS)
    registry.service(Devices, lifetime=Lifetime.PROCESS)
    registry.factory(tenant_roles, lifetime=Lifetime.PROCESS)
    registry.factory(hub_administrators, lifetime=Lifetime.PROCESS)
    registry.service(SignIn, lifetime=Lifetime.PROCESS)
    registry.resource(open_oauth_client, lifetime=Lifetime.PROCESS)
    providers = registry.factory(oauth_registry, lifetime=Lifetime.PROCESS)
    registry.factory(signing_keys, lifetime=Lifetime.PROCESS)
    throttle = registry.factory(login_throttle, lifetime=Lifetime.PROCESS)
    registry.factory(trusted_proxies, lifetime=Lifetime.PROCESS)
    registry.factory(sign_in_mode, lifetime=Lifetime.PROCESS)
    for key, ref in (
        (AuthService, auth),
        (LiveIpThrottle, throttle),
        (IOAuthProviderRegistry, providers),
        (IReadMembershipRepository, memberships),
        (IReadTenantGrants, tenant_grants),
        (IReadSessionRepository, sessions),
        (IReadUserRepository, users),
    ):
        registry.optional(port(key), ref, lifetime=Lifetime.PROCESS)
    registry.alias(port(IReadUserRepository), users)
    registry.alias(port(IReadMembershipRepository), memberships)
    registry.alias(port(IReadTenantGrants), tenant_grants)
    registry.alias(port(IIdentityTransactions), transactions)
    registry.alias(port(IReadSessionRepository), sessions)
    registry.alias(port(IReadIdentityRepository), identities)
    registry.alias(port(IWriteInvitationRepository), invitations)
    registry.factory(invitation_service, lifetime=Lifetime.TENANT)
    registry.factory(runner_note_access, lifetime=Lifetime.TENANT)


def register_members(registry: Registry) -> Ref[TenantMemberRepository]:
    """Declare the reader of each tenant's members, handing back the ``Ref`` the accountability area aliases."""
    return registry.service(TenantMemberRepository, lifetime=Lifetime.TENANT)


def register_identities(registry: Registry) -> Ref[TenantIdentityRepository]:
    """Declare the reader of each tenant's live automation identities, handing back the ``Ref`` the sentinels area
    aliases."""
    return registry.service(TenantIdentityRepository, lifetime=Lifetime.TENANT)


def register_absent(registry: Registry) -> None:
    """Declare the identity area absent, for the store-free graph."""
    for missing in _PROCESS_KEYS:
        registry.absent(port(missing), lifetime=Lifetime.PROCESS, label=STORE_UNAVAILABLE)
    for missing in (
        AuthService,
        LiveIpThrottle,
        IOAuthProviderRegistry,
        IReadMembershipRepository,
        IReadTenantGrants,
        IReadSessionRepository,
        IReadUserRepository,
    ):
        registry.optional(port(missing), None, lifetime=Lifetime.PROCESS)
    for missing in (
        InvitationService,
        IWriteInvitationRepository,
        TenantMemberRepository,
        TenantIdentityRepository,
        RunnerNoteAccess,
    ):
        registry.absent(port(missing), lifetime=Lifetime.TENANT, label=STORE_UNAVAILABLE)
