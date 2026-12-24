"""A3 — SAML request binding, replay cache, and JIT tenant binding.

The pre-A3 callback accepted any signed assertion until ``NotOnOrAfter``:
``InResponseTo`` was never checked, so a captured response could be replayed,
and an unknown address created a ``User`` with no tenant at all.

These tests pin the three behaviours that close that hole:

* the request id is persisted at login and consumed exactly once — a replay is
  ``401 saml_replay_detected``;
* ``InResponseTo`` comes from the signed ``SubjectConfirmationData`` and must
  agree with the unsigned response attribute; ``Destination`` must be this SP;
* a JIT identity is created inside the configured tenant with a workspace and
  membership, and an address that already exists in another tenant is refused.

Signature verification itself is covered by ``tests/test_saml.py`` (positive and
tampered fixtures). The JIT tests patch only ``validate_assertion`` so they can
drive the binding and tenant logic without re-signing XML; the signed-path test
at the end exercises the full stack.
"""

from __future__ import annotations

import base64
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from httpx import AsyncClient
from lxml import etree as ET
from sqlalchemy import select, text

from api.config import settings
from api.models.schema import Tenant, User, Workspace, WorkspaceUser
from api.services.saml import (
    SAMLProvider,
    SAMLValidationError,
    parse_response_envelope,
    validate_request_binding,
)

ISSUER = "https://idp.vaeloom.test"
IDP_SSO_URL = "https://idp.vaeloom.test/sso"
BASE_URL = "http://test"
ACS_URL = f"{BASE_URL}/api/v1/auth/saml/callback"
SAML_PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
SAML_ASSERTION = "urn:oasis:names:tc:SAML:2.0:assertion"


def _response_xml(
    *,
    request_id: str,
    destination: str = ACS_URL,
    email: str = "jit@acme.test",
    display_name: str = "JIT User",
    response_in_response_to: str | None = None,
    subject_in_response_to: str | None = None,
    include_subject_confirmation: bool = True,
    include_destination: bool = True,
) -> str:
    """Build a well-formed SAML Response (unsigned unless later signed)."""
    now = datetime.now(UTC)
    response_irt = response_in_response_to if response_in_response_to is not None else request_id
    subject_irt = subject_in_response_to if subject_in_response_to is not None else request_id
    destination_attr = f' Destination="{destination}"' if include_destination else ""
    confirmation = ""
    if include_subject_confirmation:
        confirmation = (
            '<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
            f'<saml:SubjectConfirmationData InResponseTo="{subject_irt}" '
            f'NotOnOrAfter="{(now + timedelta(minutes=5)).isoformat()}"/>'
            "</saml:SubjectConfirmation>"
        )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<samlp:Response xmlns:samlp="{SAML_PROTOCOL}" xmlns:saml="{SAML_ASSERTION}"
    ID="resp_{uuid.uuid4().hex}" Version="2.0"
    IssueInstant="{now.isoformat()}"
    InResponseTo="{response_irt}"{destination_attr}>
  <saml:Issuer>{ISSUER}</saml:Issuer>
  <samlp:Status>
    <samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/>
  </samlp:Status>
  <saml:Assertion ID="assertion_{uuid.uuid4().hex}" Version="2.0"
      IssueInstant="{now.isoformat()}">
    <saml:Issuer>{ISSUER}</saml:Issuer>
    <saml:Subject>
      <saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">{email}</saml:NameID>
      {confirmation}
    </saml:Subject>
    <saml:Conditions NotBefore="{(now - timedelta(minutes=5)).isoformat()}"
        NotOnOrAfter="{(now + timedelta(minutes=10)).isoformat()}">
      <saml:AudienceRestriction>
        <saml:Audience>{ACS_URL}</saml:Audience>
      </saml:AudienceRestriction>
    </saml:Conditions>
    <saml:AttributeStatement>
      <saml:Attribute Name="email" FriendlyName="email">
        <saml:AttributeValue>{email}</saml:AttributeValue>
      </saml:Attribute>
      <saml:Attribute Name="displayName" FriendlyName="displayName">
        <saml:AttributeValue>{display_name}</saml:AttributeValue>
      </saml:Attribute>
    </saml:AttributeStatement>
  </saml:Assertion>
</samlp:Response>"""
    return base64.b64encode(xml.encode("utf-8")).decode("ascii")


def _configure_saml(monkeypatch, *, tenant_slug: str | None = "acme", certificate: str = "") -> None:
    config: dict = {
        "idp_sso_url": IDP_SSO_URL,
        "issuer": ISSUER,
        "sp_base_url": BASE_URL,
    }
    if tenant_slug is not None:
        config["tenant_slug"] = tenant_slug
    if certificate:
        config["idp_certificate"] = certificate
    monkeypatch.setattr(settings, "sso_providers", {"saml": config})
    # The JIT tests patch validate_assertion; this only bypasses the
    # "certificate missing -> 503" provisioning check.
    monkeypatch.setenv("SAML_ALLOW_UNSIGNED", "true")


def _decode_authn_request(location: str) -> tuple[str, str | None]:
    query = parse_qs(urlparse(location).query)
    assert "SAMLRequest" in query, location
    raw = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15)
    root = ET.fromstring(raw)
    request_id = root.get("ID")
    assert request_id
    relay_state = query.get("RelayState", [None])[0]
    return request_id, relay_state


async def _start_login(client: AsyncClient, redirect_url: str = "/dashboard") -> tuple[str, str | None]:
    res = await client.get(
        f"/api/v1/auth/saml/login?redirect_url={redirect_url}",
        follow_redirects=False,
    )
    assert res.status_code == 302, res.text
    return _decode_authn_request(res.headers["location"])


async def _seed_tenant(
    db_session,
    *,
    slug: str = "acme",
    domain: str = "acme.test",
    verified: bool = True,
) -> Tenant:
    tenant = Tenant(
        name=slug.title(),
        slug=slug,
        domain=domain,
        kind="organization",
        status="ACTIVE",
        plan="enterprise",
        features=["sso"],
        domain_verified_at=datetime.now(UTC) if verified else None,
    )
    db_session.add(tenant)
    await db_session.flush()
    return tenant


def _patch_assertion(monkeypatch, *, email: str, name: str = "JIT User") -> None:
    def fake_validate(self, assertion, expected_issuer=None, raw_response=None):
        return {"email": email, "name": name, "name_id": email}

    monkeypatch.setattr(SAMLProvider, "validate_assertion", fake_validate)


class TestRequestBinding:
    def test_valid_binding_returns_the_signed_request_id(self):
        envelope = parse_response_envelope(
            _response_xml(request_id="id_abc123")
        )
        assert (
            validate_request_binding(envelope, expected_destination=ACS_URL)
            == "id_abc123"
        )

    def test_missing_subject_confirmation_is_rejected(self):
        envelope = parse_response_envelope(
            _response_xml(request_id="id_abc123", include_subject_confirmation=False)
        )
        with pytest.raises(SAMLValidationError, match="SubjectConfirmationData"):
            validate_request_binding(envelope, expected_destination=ACS_URL)

    def test_unsigned_response_cannot_reroute_a_signed_assertion(self):
        """The signed SCD id wins; a different response InResponseTo fails."""
        envelope = parse_response_envelope(
            _response_xml(
                request_id="id_signed",
                response_in_response_to="id_attacker_chosen",
            )
        )
        with pytest.raises(SAMLValidationError, match="does not match the signed assertion"):
            validate_request_binding(envelope, expected_destination=ACS_URL)

    def test_subject_confirmation_must_agree_with_response(self):
        envelope = parse_response_envelope(
            _response_xml(
                request_id="id_outer",
                subject_in_response_to="id_inner",
            )
        )
        with pytest.raises(SAMLValidationError, match="signed assertion"):
            validate_request_binding(envelope, expected_destination=ACS_URL)

    def test_destination_must_be_this_sp(self):
        envelope = parse_response_envelope(
            _response_xml(request_id="id_abc123", destination="https://evil.test/acs")
        )
        with pytest.raises(SAMLValidationError, match="Destination"):
            validate_request_binding(envelope, expected_destination=ACS_URL)

    def test_missing_destination_is_rejected(self):
        envelope = parse_response_envelope(
            _response_xml(request_id="id_abc123", include_destination=False)
        )
        with pytest.raises(SAMLValidationError, match="Destination"):
            validate_request_binding(envelope, expected_destination=ACS_URL)


class TestLoginCache:
    async def test_login_persists_the_request_id_and_relay_state(self, client, db_session):
        # No IdP round-trip here: the login endpoint only needs the SSO URL.
        import os

        from api.models.schema import SamlRequestCache

        os.environ["SAML_IDP_SSO_URL"] = IDP_SSO_URL
        try:
            request_id, relay_state = await _start_login(client, "/dashboard")
        finally:
            os.environ.pop("SAML_IDP_SSO_URL", None)

        assert relay_state == "/dashboard"
        row = (
            await db_session.execute(
                select(SamlRequestCache).where(SamlRequestCache.request_id == request_id)
            )
        ).scalar_one()
        assert row.consumed_at is None
        assert row.relay_state == "/dashboard"
        assert row.expires_at is not None

    @pytest.mark.parametrize("value", ["//evil.test/steal", "/\\evil.test", "javascript:alert(1)"])
    async def test_unsafe_relay_state_is_rejected(self, client, monkeypatch, value):
        import os

        os.environ["SAML_IDP_SSO_URL"] = IDP_SSO_URL
        try:
            res = await client.get(
                "/api/v1/auth/saml/login", params={"redirect_url": value}, follow_redirects=False
            )
        finally:
            os.environ.pop("SAML_IDP_SSO_URL", None)

        assert res.status_code == 400
        assert res.json()["error"]["code"] == "saml_request_invalid"


class TestSamlJitProvisioning:
    async def test_new_identity_is_created_inside_the_configured_tenant(
        self, client, db_session, monkeypatch
    ):
        tenant = await _seed_tenant(db_session)
        _configure_saml(monkeypatch)
        _patch_assertion(monkeypatch, email="newhire@acme.test", name="New Hire")
        request_id, _relay = await _start_login(client)

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={"SAMLResponse": _response_xml(request_id=request_id, email="newhire@acme.test")},
        )
        assert res.status_code == 200, res.text
        assert res.json()["access_token"]

        db_session.expunge_all()
        user = (
            await db_session.execute(
                select(User).where(User.email == "newhire@acme.test")
            )
        ).scalar_one()
        assert str(user.tenant_id) == str(tenant.id)
        assert user.auth_provider == "saml"
        assert user.email_verified is True

        workspace = (
            await db_session.execute(
                select(Workspace).where(Workspace.user_id == user.id)
            )
        ).scalar_one()
        membership = (
            await db_session.execute(
                select(WorkspaceUser).where(
                    WorkspaceUser.workspace_id == workspace.id,
                    WorkspaceUser.user_id == user.id,
                )
            )
        ).scalar_one()
        assert membership.role == "owner"

        actions = (
            await db_session.execute(
                text("SELECT action FROM audit_events WHERE action = 'sso_jit_provisioned'")
            )
        ).scalars().all()
        assert actions == ["sso_jit_provisioned"]

    async def test_replayed_response_is_rejected_and_consumed_once(
        self, client, db_session, monkeypatch
    ):
        await _seed_tenant(db_session)
        _configure_saml(monkeypatch)
        _patch_assertion(monkeypatch, email="replay@acme.test")
        request_id, _relay = await _start_login(client)
        payload = {"SAMLResponse": _response_xml(request_id=request_id, email="replay@acme.test")}

        first = await client.post("/api/v1/auth/saml/callback", data=payload)
        assert first.status_code == 200, first.text

        replay = await client.post("/api/v1/auth/saml/callback", data=payload)
        assert replay.status_code == 401
        assert replay.json()["error"]["code"] == "saml_replay_detected"

    async def test_response_for_an_unissued_request_is_400(self, client, db_session, monkeypatch):
        await _seed_tenant(db_session)
        _configure_saml(monkeypatch)
        _patch_assertion(monkeypatch, email="forged@acme.test")

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={"SAMLResponse": _response_xml(request_id="id_never_issued")},
        )
        assert res.status_code == 400
        assert res.json()["error"]["code"] == "saml_request_invalid"

    async def test_existing_address_in_another_tenant_is_refused(
        self, client, db_session, monkeypatch
    ):
        tenant = await _seed_tenant(db_session)
        other = await _seed_tenant(db_session, slug="beta", domain="beta.test")
        db_session.add(
            User(
                email="shared@acme.test",
                display_name="Shared",
                tenant_id=other.id,
                status="ACTIVE",
            )
        )
        await db_session.flush()

        _configure_saml(monkeypatch)
        _patch_assertion(monkeypatch, email="shared@acme.test")
        request_id, _relay = await _start_login(client)

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={"SAMLResponse": _response_xml(request_id=request_id, email="shared@acme.test")},
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "identity_belongs_to_another_tenant"

        db_session.expunge_all()
        users = (
            await db_session.execute(
                select(User).where(User.email == "shared@acme.test")
            )
        ).scalars().all()
        assert len(users) == 1
        assert str(users[0].tenant_id) == str(other.id)
        assert str(users[0].tenant_id) != str(tenant.id)

    async def test_unverified_domain_is_refused(self, client, db_session, monkeypatch):
        await _seed_tenant(db_session, verified=False)
        _configure_saml(monkeypatch)
        _patch_assertion(monkeypatch, email="newhire@acme.test")
        request_id, _relay = await _start_login(client)

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={"SAMLResponse": _response_xml(request_id=request_id, email="newhire@acme.test")},
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "sso_domain_not_verified"

        users = (
            await db_session.execute(
                select(User).where(User.email == "newhire@acme.test")
            )
        ).scalars().all()
        assert users == []

    async def test_address_outside_the_tenant_domain_is_refused(
        self, client, db_session, monkeypatch
    ):
        await _seed_tenant(db_session)
        _configure_saml(monkeypatch)
        _patch_assertion(monkeypatch, email="outsider@elsewhere.test")
        request_id, _relay = await _start_login(client)

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={
                "SAMLResponse": _response_xml(
                    request_id=request_id, email="outsider@elsewhere.test"
                )
            },
        )
        assert res.status_code == 403
        assert res.json()["error"]["code"] == "sso_domain_not_verified"

    async def test_missing_tenant_binding_is_503(self, client, db_session, monkeypatch):
        _configure_saml(monkeypatch, tenant_slug=None)
        _patch_assertion(monkeypatch, email="newhire@acme.test")
        request_id, _relay = await _start_login(client)

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={"SAMLResponse": _response_xml(request_id=request_id)},
        )
        assert res.status_code == 503
        assert res.json()["error"]["code"] == "sso_not_provisioned"

        users = (
            await db_session.execute(
                select(User).where(User.email == "newhire@acme.test")
            )
        ).scalars().all()
        assert users == []

    async def test_existing_same_tenant_user_logs_in_without_a_new_workspace(
        self, client, db_session, monkeypatch
    ):
        tenant = await _seed_tenant(db_session)
        user = User(
            email="returning@acme.test",
            display_name="Returning",
            tenant_id=tenant.id,
            status="ACTIVE",
        )
        db_session.add(user)
        await db_session.flush()
        db_session.add(Workspace(user_id=user.id, name="Existing"))
        await db_session.flush()

        _configure_saml(monkeypatch)
        _patch_assertion(monkeypatch, email="returning@acme.test")
        request_id, _relay = await _start_login(client)

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={"SAMLResponse": _response_xml(request_id=request_id, email="returning@acme.test")},
        )
        assert res.status_code == 200, res.text

        db_session.expunge_all()
        workspaces = (
            await db_session.execute(
                select(Workspace).where(Workspace.user_id == user.id)
            )
        ).scalars().all()
        assert len(workspaces) == 1
        assert workspaces[0].name == "Existing"

    async def test_unsigned_assertion_is_rejected_before_consumption(
        self, client, db_session, monkeypatch
    ):
        """Negative control: a correct binding cannot rescue an unsigned assertion."""
        from api.models.schema import SamlRequestCache

        await _seed_tenant(db_session)
        _configure_saml(monkeypatch)  # no validate_assertion patch
        request_id, _relay = await _start_login(client)

        res = await client.post(
            "/api/v1/auth/saml/callback",
            data={"SAMLResponse": _response_xml(request_id=request_id)},
        )
        assert res.status_code == 401

        db_session.expunge_all()
        row = (
            await db_session.execute(
                select(SamlRequestCache).where(SamlRequestCache.request_id == request_id)
            )
        ).scalar_one()
        assert row.consumed_at is None


class TestSignedSamlEndToEnd:
    @staticmethod
    def _make_idp():
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509 import (
            CertificateBuilder,
            Name,
            NameAttribute,
            random_serial_number,
        )
        from cryptography.x509.oid import NameOID

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = Name([NameAttribute(NameOID.COMMON_NAME, "vaeloom-a3-idp")])
        now = datetime.now(UTC)
        cert = (
            CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(random_serial_number())
            .not_valid_before(now - timedelta(days=1))
            .not_valid_after(now + timedelta(days=365))
            .sign(key, hashes.SHA256())
        )
        pem = cert.public_bytes(serialization.Encoding.PEM).decode()
        return key, pem

    @staticmethod
    def _sign(key, pem: str, *, request_id: str, email: str) -> str:
        pytest.importorskip("signxml")
        import signxml
        from signxml import XMLSigner

        now = datetime.now(UTC)
        assertion_xml = (
            f'<saml:Assertion xmlns:saml="{SAML_ASSERTION}" ID="assertion_signed" '
            f'Version="2.0" IssueInstant="{now.isoformat()}">'
            f"<saml:Issuer>{ISSUER}</saml:Issuer>"
            "<saml:Subject>"
            '<saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress">'
            f"{email}</saml:NameID>"
            '<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
            f'<saml:SubjectConfirmationData InResponseTo="{request_id}" '
            f'NotOnOrAfter="{(now + timedelta(minutes=5)).isoformat()}"/>'
            "</saml:SubjectConfirmation></saml:Subject>"
            f'<saml:Conditions NotBefore="{(now - timedelta(minutes=5)).isoformat()}" '
            f'NotOnOrAfter="{(now + timedelta(minutes=10)).isoformat()}">'
            "<saml:AudienceRestriction>"
            f"<saml:Audience>{ACS_URL}</saml:Audience>"
            "</saml:AudienceRestriction></saml:Conditions>"
            "<saml:AttributeStatement>"
            '<saml:Attribute Name="email" FriendlyName="email">'
            f"<saml:AttributeValue>{email}</saml:AttributeValue></saml:Attribute>"
            '<saml:Attribute Name="displayName" FriendlyName="displayName">'
            "<saml:AttributeValue>Signed User</saml:AttributeValue></saml:Attribute>"
            "</saml:AttributeStatement></saml:Assertion>"
        )
        root = ET.fromstring(assertion_xml.encode())
        signed = XMLSigner(
            method=signxml.methods.enveloped,
            signature_algorithm="rsa-sha256",
            c14n_algorithm="http://www.w3.org/2001/10/xml-exc-c14n#",
        ).sign(root, key=key, cert=pem.encode())
        wrapper = (
            f'<samlp:Response xmlns:samlp="{SAML_PROTOCOL}" xmlns:saml="{SAML_ASSERTION}" '
            f'ID="resp_signed" Version="2.0" IssueInstant="{now.isoformat()}" '
            f'InResponseTo="{request_id}" Destination="{ACS_URL}">'
            f"<saml:Issuer>{ISSUER}</saml:Issuer>"
            f"{ET.tostring(signed).decode()}"
            "</samlp:Response>"
        )
        return base64.b64encode(wrapper.encode()).decode()

    async def test_signed_assertion_provisions_and_returns_relay_state(
        self, client, db_session, monkeypatch
    ):
        pytest.importorskip("signxml")
        tenant = await _seed_tenant(db_session)
        key, pem = self._make_idp()
        _configure_saml(monkeypatch, certificate=pem)

        request_id, _relay = await _start_login(client, "/welcome")
        response = self._sign(key, pem, request_id=request_id, email="signed@acme.test")

        res = await client.post(
            "/api/v1/auth/saml/callback", data={"SAMLResponse": response}
        )
        assert res.status_code == 200, res.text
        assert res.headers.get("x-saml-relay-state") == "/welcome"

        db_session.expunge_all()
        user = (
            await db_session.execute(
                select(User).where(User.email == "signed@acme.test")
            )
        ).scalar_one()
        assert str(user.tenant_id) == str(tenant.id)


class TestTenantLookupIsScopedBeforeItReads:
    """The tenant lookup must name the tenant before it reads it.

    ``p_tenants_select`` admits a tenant row only when the session scopes to
    it -- ``app.tenant_id`` (by id) or ``app.lookup_slug`` (by slug). The
    slug branch of ``resolve_tenant`` set its lookup GUC before reading, so
    it worked. The id branch did not: it read the row by primary key with no
    scope set, so on PostgreSQL the read returned zero rows and a correctly
    configured IdP was reported as ``503 sso_not_provisioned``.

    SQLite has no RLS, so a behavioural test on SQLite passes either way.
    These tests therefore pin the *ordering* -- the scope is set before the
    read happens -- which is the thing that is actually wrong. The live
    PostgreSQL suite proves the end-to-end effect.
    """

    @staticmethod
    def _record_statements(session):
        """Record every statement the session's engine executes, in order.

        Returns the list and the listener, because ``event.remove`` needs the
        very same function object that was registered.
        """
        from sqlalchemy import event

        statements: list[str] = []

        def _before(conn, cursor, statement, parameters, context, executemany):
            statements.append(str(statement))

        event.listen(session.get_bind(), "before_cursor_execute", _before)
        return statements, _before

    async def test_binding_by_tenant_id_sets_the_scope_before_the_read(
        self, db_session
    ):
        from api.services.saml_identity import resolve_tenant

        tenant = await _seed_tenant(db_session)
        # Detach the seeded row so the lookup below issues a real SELECT
        # rather than serving it from the identity map.
        db_session.expunge_all()

        statements, listener = self._record_statements(db_session)
        try:
            resolved = await resolve_tenant(
                db_session,
                {"tenant_id": str(tenant.id)},
                "someone@acme.test",
            )
        finally:
            from sqlalchemy import event

            event.remove(db_session.get_bind(), "before_cursor_execute", listener)

        assert resolved is not None, "the tenant could not be resolved by id"
        assert str(resolved.id) == str(tenant.id)

        scope_index = next(
            (
                i
                for i, sql in enumerate(statements)
                if "set_config" in sql and "app.tenant_id" in sql
            ),
            None,
        )
        read_index = next(
            (i for i, sql in enumerate(statements) if "FROM tenants" in sql),
            None,
        )
        assert scope_index is not None, (
            "the tenant scope was never set, so the read cannot see the row "
            "under RLS: "
            + " | ".join(statements)
        )
        assert read_index is not None, "the tenant was never read"
        assert scope_index < read_index, (
            "the tenant was read before its scope was set: "
            + " | ".join(statements)
        )

    async def test_binding_by_tenant_slug_sets_its_own_lookup_scope(
        self, db_session
    ):
        """The slug branch was already correct; this pins that it stays so.

        A refactor that unified both branches onto one helper could easily
        have dropped the slug lookup GUC. Both bindings have to work, because
        both are documented in the local enterprise profile.
        """
        from api.services.saml_identity import resolve_tenant

        tenant = await _seed_tenant(db_session)
        db_session.expunge_all()

        statements, listener = self._record_statements(db_session)
        try:
            resolved = await resolve_tenant(
                db_session,
                {"tenant_slug": tenant.slug},
                "someone@acme.test",
            )
        finally:
            from sqlalchemy import event

            event.remove(db_session.get_bind(), "before_cursor_execute", listener)

        assert resolved is not None
        assert str(resolved.id) == str(tenant.id)
        assert any(
            "set_config" in sql and "app.lookup_slug" in sql for sql in statements
        ), (
            "the slug lookup scope was not set: " + " | ".join(statements)
        )
