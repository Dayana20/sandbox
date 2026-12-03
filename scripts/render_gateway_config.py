"""Render the committed Nginx files for one host: its address, its domain name and its certificate names.

The committed files name the production address (129.80.227.209), the production domain (syncflow.duckdns.org) and their
Certbot names (docstore-ip, docstore-domain). A lab VM has another address and domain, and its Certbot names may differ.
This script changes exactly those values and nothing else, so what runs on the lab is the committed gateway, not a
hand-edited copy. It refuses to run if a value it must replace is not in the file (the files changed), and it never reads
or writes a certificate, key or password.

    python scripts/render_gateway_config.py --domain syncflow-m2-lab-61202.duckdns.org --domain-cert-name <name> \\
        --address <public IPv4> --address-cert-name <name> --out ./rendered

    --domain-only    for a host with a certificate for the domain and none for its address: the address server is left
                     out and the port 80 server answers for the domain. Then --address and --address-cert-name are not used.

The output is two files, `document-storage.conf` and `document-storage-domain.conf`, to be installed next to each other
(docs/HW3-M2-GATEWAY-AUTH.md). Check them with `nginx -t` on the host before reloading.
"""

import argparse
import ipaddress
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NGINX = ROOT / "infra" / "nginx"
PRODUCTION_ADDRESS = "129.80.227.209"
PRODUCTION_DOMAIN = "syncflow.duckdns.org"
HTTPS_SERVER = "server {\n    listen 443 ssl;"
NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{0,251}[a-z0-9]$")
CERT_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class RenderError(Exception):
    pass


def replace_exactly(text: str, old: str, new: str, count: int, what: str) -> str:
    if text.count(old) != count:
        raise RenderError(f"{what}: expected {count} of {old!r} in the committed file, found {text.count(old)}")
    return text.replace(old, new)


def render(*, domain: str, domain_cert_name: str, address: str | None = None, address_cert_name: str | None = None,
           domain_only: bool = False) -> tuple[str, str]:
    """Return the main file and the domain file for this host."""
    labels = domain.split(".")
    if not NAME.fullmatch(domain) or len(labels) < 2 or not re.search(r"[a-z]", labels[-1]) or any(not x or x.startswith("-") or x.endswith("-") for x in labels):
        raise RenderError("--domain must be a lower-case host name, such as lab.example.org")
    if not CERT_NAME.fullmatch(domain_cert_name):
        raise RenderError("--domain-cert-name is not a Certbot certificate name")
    main = (NGINX / "document-storage.conf").read_text(encoding="utf-8")
    domain_file = (NGINX / "document-storage-domain.conf").read_text(encoding="utf-8")

    domain_file = replace_exactly(domain_file, f"server_name {PRODUCTION_DOMAIN};", f"server_name {domain};", 1, "domain file")
    domain_file = replace_exactly(domain_file, "/live/docstore-domain/", f"/live/{domain_cert_name}/", 2, "domain file")

    if domain_only:
        if address or address_cert_name:
            raise RenderError("--domain-only leaves the address server out: do not pass --address or --address-cert-name")
        cut = main.index(HTTPS_SERVER)
        main = main[:cut].rstrip("\n") + "\n"
        main = replace_exactly(main, f"server_name {PRODUCTION_ADDRESS};", f"server_name {domain};", 1, "main file")
        return main, domain_file

    if not address or not address_cert_name:
        raise RenderError("give --address and --address-cert-name, or --domain-only")
    try:
        parsed = ipaddress.IPv4Address(address)
    except ValueError:
        raise RenderError("--address must be an IPv4 address") from None
    if not parsed.is_global:
        raise RenderError("--address must be a public IPv4 address")
    if not CERT_NAME.fullmatch(address_cert_name):
        raise RenderError("--address-cert-name is not a Certbot certificate name")
    main = replace_exactly(main, f"server_name {PRODUCTION_ADDRESS};", f"server_name {address};", 2, "main file")
    main = replace_exactly(main, "/live/docstore-ip/", f"/live/{address_cert_name}/", 2, "main file")
    return main, domain_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--domain", required=True)
    parser.add_argument("--domain-cert-name", required=True)
    parser.add_argument("--address")
    parser.add_argument("--address-cert-name")
    parser.add_argument("--domain-only", action="store_true")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        main_text, domain_text = render(
            domain=args.domain, domain_cert_name=args.domain_cert_name, address=args.address,
            address_cert_name=args.address_cert_name, domain_only=args.domain_only,
        )
    except RenderError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "document-storage.conf").write_text(main_text, encoding="utf-8", newline="\n")
    (args.out / "document-storage-domain.conf").write_text(domain_text, encoding="utf-8", newline="\n")
    print(f"wrote {args.out / 'document-storage.conf'} and {args.out / 'document-storage-domain.conf'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
