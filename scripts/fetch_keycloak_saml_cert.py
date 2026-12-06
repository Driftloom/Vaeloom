"""Print the SAML signing certificate of a Keycloak realm as PEM.

Keycloak generates its realm signing key on first boot, so the certificate
cannot be committed. This helper reads the realm's SAML descriptor and prints
the certificate in the PEM form ``SAML_IDP_CERTIFICATE`` expects.

Usage:
    python scripts/fetch_keycloak_saml_cert.py
    $env:SAML_IDP_CERTIFICATE = python scripts/fetch_keycloak_saml_cert.py
    python scripts/fetch_keycloak_saml_cert.py --write .keycloak-saml-cert.pem
"""

from __future__ import annotations

import argparse
import re
import sys
import textwrap
import urllib.request
from pathlib import Path

DEFAULT_URL = "http://localhost:8080/realms/vaeloom/protocol/saml/descriptor"


def fetch_pem(url: str) -> str:
    with urllib.request.urlopen(url, timeout=10) as response:  # noqa: S310 - explicit local URL
        xml = response.read().decode("utf-8")
    match = re.search(
        r"<ds:X509Certificate>\s*([^<]+?)\s*</ds:X509Certificate>", xml
    )
    if not match:
        raise SystemExit(
            "No ds:X509Certificate found in the descriptor. Check that the "
            "realm name in --url matches the imported realm."
        )
    body = "".join(match.group(1).split())
    return (
        "-----BEGIN CERTIFICATE-----\n"
        + "\n".join(textwrap.wrap(body, 64))
        + "\n-----END CERTIFICATE-----\n"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=DEFAULT_URL)
    parser.add_argument(
        "--write",
        type=Path,
        help="Write the PEM to this path instead of stdout.",
    )
    args = parser.parse_args()

    pem = fetch_pem(args.url)
    if args.write:
        args.write.write_text(pem, encoding="utf-8")
        print(f"Wrote {args.write}")
    else:
        sys.stdout.write(pem)


if __name__ == "__main__":
    main()
