"""
SAML 2.0 service-provider helpers.

The router (`routers/auth.py` ``/auth/saml/*``) is the runtime path: the SP
mints a one-time request id, the callback verifies the signed assertion, checks
``Destination`` and ``InResponseTo``, consumes the request id, and binds JIT
users to a verified tenant. This module does the XML parsing, signature
verification, and attribute extraction; it makes no database calls.

``services/sso.py`` remains the OAuth/OIDC factory and does not include SAML.
"""
import base64
import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from lxml import etree as ET

logger = logging.getLogger(__name__)

SAML_XMLNS = "urn:oasis:names:tc:SAML:2.0:assertion"
SAML_PROTOCOL = "urn:oasis:names:tc:SAML:2.0:protocol"
DSIG_NS = "http://www.w3.org/2000/09/xmldsig#"


def _safe_xml_fromstring(raw: bytes) -> ET.Element:
    parser = ET.XMLParser(resolve_entities=False, no_network=True, huge_tree=False)
    return ET.fromstring(raw, parser=parser)


class SAMLValidationError(Exception):
    pass


@dataclass(frozen=True)
class SAMLResponseEnvelope:
    """The parts of a SAML ``Response`` the SP must check besides the assertion.

    ``InResponseTo`` and ``Destination`` live on the protocol response, not the
    assertion, so ``parse_saml_response`` alone cannot enforce them.
    """

    response: ET.Element
    assertion: ET.Element

    @property
    def in_response_to(self) -> str | None:
        value = self.response.get("InResponseTo")
        return value.strip() if value else None

    @property
    def destination(self) -> str | None:
        value = self.response.get("Destination")
        return value.strip() if value else None

    def subject_confirmation_in_response_to(self) -> list[str]:
        """Every ``SubjectConfirmationData/@InResponseTo`` in the assertion.

        When present these are inside the signed assertion, so they are the
        strongest form of the binding. The SP requires agreement with the
        response-level value rather than choosing one.
        """
        return [
            el.get("InResponseTo").strip()
            for el in self.assertion.findall(
                f".//{{{SAML_XMLNS}}}SubjectConfirmationData"
            )
            if el.get("InResponseTo")
        ]


def parse_response_envelope(saml_response: str) -> SAMLResponseEnvelope:
    """Decode a base64 SAML response into its response and assertion elements."""
    try:
        raw = base64.b64decode(saml_response, validate=True)
        root = _safe_xml_fromstring(raw)
    except Exception as exc:  # base64, XML, and encoding failures alike
        raise SAMLValidationError(f"Failed to parse SAML response: {exc}") from exc

    if root.tag != f"{{{SAML_PROTOCOL}}}Response":
        raise SAMLValidationError("Root element is not a SAML Response")
    assertion = root.find(f".//{{{SAML_XMLNS}}}Assertion")
    if assertion is None:
        raise SAMLValidationError("No Assertion found in SAML Response")
    return SAMLResponseEnvelope(response=root, assertion=assertion)


def validate_request_binding(
    envelope: SAMLResponseEnvelope,
    *,
    expected_destination: str,
) -> str:
    """Enforce ``InResponseTo`` and ``Destination`` and return the bound id.

    The canonical request id is the one inside ``SubjectConfirmationData`` —
    that element is covered by the assertion signature. The response-level
    ``InResponseTo`` is not signed, so on its own an attacker could point a
    captured assertion at a different request id. Requiring agreement closes
    that gap. A response without SubjectConfirmation is rejected: this SP only
    accepts the Web SSO profile.
    """
    confirmation_values = envelope.subject_confirmation_in_response_to()
    if not confirmation_values:
        raise SAMLValidationError(
            "SAML assertion is missing SubjectConfirmationData InResponseTo"
        )
    unique_values = set(confirmation_values)
    if len(unique_values) != 1:
        raise SAMLValidationError("SAML SubjectConfirmation carries conflicting request ids")
    signed_request_id = unique_values.pop()

    in_response_to = envelope.in_response_to
    if not in_response_to:
        raise SAMLValidationError("SAML Response is missing InResponseTo")
    if in_response_to != signed_request_id:
        raise SAMLValidationError(
            "SAML Response InResponseTo does not match the signed assertion"
        )

    destination = envelope.destination
    if not destination:
        raise SAMLValidationError("SAML Response is missing Destination")
    if destination != expected_destination:
        raise SAMLValidationError("SAML Response Destination does not match this SP")

    return signed_request_id


def _signxml_available() -> bool:
    try:
        import signxml  # noqa: F401
        return True
    except ImportError:
        return False


def _verify_signature_with_signxml(
    assertion_element: ET.Element,
    idp_certificate: str,
) -> ET.Element:
    """Verify XML digital signature using the signxml library.

    Args:
        assertion_element: The SAML Assertion XML element containing the Signature.
        idp_certificate: The IdP's public certificate (PEM format) for verification.

    Returns:
        True if signature is valid.

    Raises:
        SAMLValidationError: If signature is invalid or verification fails.
    """
    try:
        from signxml import XMLVerifier

        # signxml expects the element that contains the Signature
        # It will find and verify the ds:Signature element within it.
        # The assertion must have an Id attribute for URI reference.
        assertion_id = assertion_element.get("ID") or assertion_element.get("Id")
        if not assertion_id:
            # Some IdPs use lowercase 'id' or no ID attribute at all.
            # signxml requires the signed element to be referenceable.
            raise SAMLValidationError(
                "Assertion element missing 'ID' attribute required for signature verification"
            )

        # signxml verifies the signature and returns the verified element tree
        # It handles canonicalization (C14N) and digest verification internally.
        verifier = XMLVerifier()
        verified = verifier.verify(
            assertion_element,
            x509_cert=idp_certificate,
            require_x509=True,
        )
        signed_xml = getattr(verified, "signed_xml", None)
        if signed_xml is None:
            raise SAMLValidationError("Signature verification returned no signed XML element")
        logger.info("SAML signature verified successfully for assertion ID=%s", assertion_id)
        return signed_xml

    except SAMLValidationError:
        raise
    except Exception as exc:
        raise SAMLValidationError(f"Signature verification failed: {exc}") from exc


class SAMLProvider:
    def __init__(
        self,
        expected_issuer: str,
        allowed_audiences: list[str] | None = None,
        idp_certificate: str | None = None,
        require_signature: bool = True,
    ):
        self.expected_issuer = expected_issuer
        self.allowed_audiences = allowed_audiences or []
        self.idp_certificate = idp_certificate
        self.require_signature = require_signature

    def parse_saml_response(self, saml_response: str) -> ET.Element:
        try:
            raw = base64.b64decode(saml_response)
            root = _safe_xml_fromstring(raw)
        except ET.XMLSyntaxError as exc:
            raise SAMLValidationError(f"Failed to parse SAML response: {exc}") from exc
        if root.tag != f"{{{SAML_PROTOCOL}}}Response":
            raise SAMLValidationError("Root element is not a SAML Response")
        assertion = root.find(f".//{{{SAML_XMLNS}}}Assertion")
        if assertion is None:
            raise SAMLValidationError("No Assertion found in SAML Response")
        return assertion

    def validate_assertion(
        self,
        assertion: ET.Element,
        expected_issuer: str | None = None,
        raw_response: str | None = None,
    ) -> dict[str, Any]:
        issuer_el = assertion.find(f"{{{SAML_XMLNS}}}Issuer")
        if issuer_el is None or issuer_el.text != (expected_issuer or self.expected_issuer):
            raise SAMLValidationError("Issuer mismatch")

        conditions = assertion.find(f"{{{SAML_XMLNS}}}Conditions")
        if conditions is not None:
            now = datetime.now(UTC)
            not_before_str = conditions.get("NotBefore")
            not_on_or_after_str = conditions.get("NotOnOrAfter")
            if not_before_str:
                nb = datetime.fromisoformat(not_before_str.replace("Z", "+00:00"))
                if now < nb:
                    raise SAMLValidationError("Assertion not yet valid (NotBefore)")
            if not_on_or_after_str:
                noa = datetime.fromisoformat(not_on_or_after_str.replace("Z", "+00:00"))
                if now >= noa:
                    raise SAMLValidationError("Assertion expired (NotOnOrAfter)")

            audience_el = conditions.find(f".//{{{SAML_XMLNS}}}Audience")
            if audience_el is not None and self.allowed_audiences:
                if audience_el.text not in self.allowed_audiences:
                    raise SAMLValidationError(f"Audience '{audience_el.text}' not in allowed list")

        # Signature validation — extract identity ONLY from the verified XML
        # element returned by signxml to defend against XML Signature Wrapping.
        verified_assertion = self._validate_signature(assertion)

        return self.extract_user_info(verified_assertion)

    def _validate_signature(self, assertion: ET.Element) -> ET.Element:
        """Validate the XML digital signature on the SAML assertion.

        Uses signxml for cryptographic verification. Structural-only fallback
        is REMOVED (zero-trust): unsigned or unverifiable assertions fail
        closed. Set idp_certificate and install signxml>=4.0.4.

        Raises SAMLValidationError if validation fails or required config is missing.
        """
        sig_el = assertion.find(f".//{{{DSIG_NS}}}Signature")
        if sig_el is None:
            raise SAMLValidationError(
                "SAML assertion has no ds:Signature element — unsigned assertions are rejected"
            )

        if self.idp_certificate and _signxml_available():
            return _verify_signature_with_signxml(assertion, self.idp_certificate)
        else:
            raise SAMLValidationError(
                "SAML signature verification requires signxml library and idp_certificate. "
                "Install signxml>=4.0.4 and set idp_certificate on SAMLProvider."
            )

    def extract_user_info(self, assertion: ET.Element) -> dict[str, Any]:
        result: dict[str, Any] = {}

        subject = assertion.find(f".//{{{SAML_XMLNS}}}Subject/{{{SAML_XMLNS}}}NameID")
        if subject is not None:
            result["name_id"] = subject.text
            result["name_id_format"] = subject.get("Format")

        attr_stmt = assertion.find(f".//{{{SAML_XMLNS}}}AttributeStatement")
        if attr_stmt is not None:
            for attr in attr_stmt.findall(f"{{{SAML_XMLNS}}}Attribute"):
                name = attr.get("Name") or attr.get("FriendlyName")
                if not name:
                    continue
                values = []
                for val in attr.findall(f"{{{SAML_XMLNS}}}AttributeValue"):
                    if val.text:
                        values.append(val.text)
                if len(values) == 1:
                    result[name] = values[0]
                elif values:
                    result[name] = values

        if "email" not in result and "Email" not in result and "mail" not in result:
            result["email"] = result.get("name_id", "")

        result.setdefault("name", result.get("displayName", result.get("cn", "")))
        result.setdefault("groups", result.get("memberOf", result.get("groups", [])))
        if isinstance(result.get("groups"), str):
            result["groups"] = [result["groups"]]

        return result
