"""``biq`` command line: catalog, free reads, challenges, signing, paying, ledger.

The commands are deliberately dumb and pipe-friendly (``--json`` everywhere) so
both a person following the README and an agent inside a skill can use the same
path to a paid call.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import resources
from .client import BiqClient
from .config import NETWORKS, USDC, load_settings
from .errors import (
    BudgetExceeded,
    ChallengeParseError,
    ConfigError,
    HttpError,
    NoSignerConfigured,
    PaymentRejected,
    PriceTooHigh,
    TransportError,
    UnexpectedPaymentRequired,
    UpstreamUnavailable,
    UnsupportedAsset,
    UnsupportedNetwork,
    X402Error,
)
from .payment import build_payment, describe_rails, select_requirement
from .preflight import verify_payload
from .spend import SpendGuard

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_REJECTED = 3
EXIT_BUDGET = 4
EXIT_TRANSPORT = 5


def _params(pairs: Optional[List[str]]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for item in pairs or []:
        key, sep, value = item.partition("=")
        if not sep:
            raise ConfigError(f"--param expects key=value, got {item!r}")
        out[key.strip()] = value.strip()
    return out


def _write_json(path: str, document: Any) -> None:
    """Write JSON to ``path``, creating the folder if the user named one."""
    target = Path(path)
    if target.parent and str(target.parent) not in ("", "."):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(document, indent=2, ensure_ascii=False), encoding="utf-8")


def _emit_json(document: Any) -> None:
    json.dump(document, sys.stdout, indent=2, ensure_ascii=False)
    sys.stdout.write("\n")


def _client(args) -> BiqClient:
    overrides = {}
    if getattr(args, "network", None):
        overrides["network"] = args.network
    if getattr(args, "max_spend_usd", None) is not None:
        overrides["max_spend_usd"] = args.max_spend_usd
    if getattr(args, "max_price_usd", None) is not None:
        overrides["max_price_usd"] = args.max_price_usd
    settings = load_settings(overrides=overrides)
    return BiqClient(settings)


# --------------------------------------------------------------------- commands
def cmd_catalog(args) -> int:
    client = _client(args)
    result = client.get_free("catalog")
    entries = result.data.get("data", []) if isinstance(result.data, dict) else []
    if args.search:
        needle = args.search.lower()
        entries = [
            entry for entry in entries
            if needle in json.dumps(entry, ensure_ascii=False).lower()
        ]
    if args.json:
        _emit_json({"count": len(entries), "resources": entries})
        return EXIT_OK
    print(f"{len(entries)} resources at {client.settings.api_root}")
    print(f"{'id':26} {'price':>7}  path")
    for entry in entries:
        print(f"{entry.get('id', ''):26} {str(entry.get('price', '')):>7}  {entry.get('path', '')}")
    return EXIT_OK


def cmd_free(args) -> int:
    client = _client(args)
    path = resources.resolve(args.resource)
    result = client.get_free(path, _params(args.param))
    if args.out:
        _write_json(args.out, result.data)
        print(f"saved {args.out} ({result.status})")
    if args.json or not args.out:
        _emit_json(result.data)
    return EXIT_OK


def cmd_probe(args) -> int:
    client = _client(args)
    path = resources.resolve(args.resource)
    result = client.probe(path, _params(args.param))
    if result.status == 200:
        print(f"{path} answered 200 without asking for payment (free).")
        if args.json:
            _emit_json(result.data)
        return EXIT_OK
    challenge = result.challenge
    rails = describe_rails(challenge)
    if args.json:
        _emit_json({
            "path": path,
            "price": challenge.cheapest().price_text if challenge.cheapest() else "",
            "error": challenge.error,
            "resource": challenge.resource,
            "rails": rails,
        })
        return EXIT_OK
    print(f"402 Payment Required — {path}")
    if challenge.resource.get("serviceName"):
        print(f"service : {challenge.resource['serviceName']}")
    print(f"price   : {challenge.cheapest().price_text if challenge.cheapest() else '?'}")
    print("rails   :")
    for rail in rails:
        signable = "signable" if rail["signable"] else "not signable by this client"
        print(f"  - {rail['network']:<44} {rail['price']:>12}  payTo {rail['pay_to']}  [{signable}]")
    return EXIT_OK


def cmd_plan(args) -> int:
    """Build and print the PAYMENT-SIGNATURE payload without sending it."""
    client = _client(args)
    path = resources.resolve(args.resource)
    probe = client.probe(path, _params(args.param))
    if probe.status == 200:
        print(f"{path} is free — there is no payment to sign.")
        return EXIT_OK
    if client.settings.private_key is None:
        raise NoSignerConfigured()
    challenge = probe.challenge
    requirement = select_requirement(challenge, network=client.settings.network,
                                     max_price_usd=args.max_price_usd or client.settings.max_price_usd)
    plan = build_payment(challenge, requirement, private_key=client.settings.private_key)
    if args.json:
        _emit_json({"plan": plan.summary(), "payload": plan.payload, "header": plan.header_value})
        return EXIT_OK
    print(f"price   : {plan.price_text}")
    print(f"payer   : {plan.from_address}")
    print(f"payTo   : {plan.to_address}")
    print(f"valid   : {plan.valid_after} .. {plan.valid_before}")
    print(f"nonce   : {plan.nonce}")
    print(f"digest  : {plan.digest}")
    print(f"header  : {len(plan.header_value)} base64 chars (not sent; no money moves)")
    if args.show_header:
        print(plan.header_value)
    return EXIT_OK


def cmd_pay(args) -> int:
    client = _client(args)
    path = resources.resolve(args.resource)
    result = client.get(
        path,
        _params(args.param),
        max_price_usd=args.max_price_usd,
        dry_run=args.dry_run,
    )
    if args.out and result.data is not None:
        _write_json(args.out, result.data)
    if args.json:
        _emit_json({"result": result.summary(), "data": result.data})
        return EXIT_OK
    summary = result.summary()
    if result.paid:
        print(f"PAID {summary['price']} on {summary['network'] or 'unknown'}")
        print(f"tx      : {summary['transaction'] or 'not reported by the server'}")
        print(f"payer   : {summary['payer']}")
        print(f"price   : {summary['price']}")
    elif result.dry_run:
        print(f"DRY RUN — signed, not sent: {summary['price']} ({path})")
        plan = result.plan
        if plan:
            print(f"payer   : {plan.from_address}")
            print(f"payTo   : {plan.to_address}")
            print(f"header  : {len(plan.header_value)} base64 chars")
    else:
        print(f"free — {path}")
    if args.out:
        print(f"saved {args.out}")
    elif not args.quiet:
        print(json.dumps(result.data, indent=2, ensure_ascii=False))
    if not args.quiet:
        spend = client.spend_summary()
        print(
            f"spend   : ${spend['session_spent_usd']} this run of ${spend['session_cap_usd']} cap; "
            f"${spend['spent_total_usd']} settled all time",
            file=sys.stderr,
        )
    return EXIT_OK


def cmd_verify_payload(args) -> int:
    client = _client(args)
    path = resources.resolve(args.resource)
    report = verify_payload(client, path, _params(args.param), network=args.network)
    if args.json:
        _emit_json(report.summary())
    else:
        print(f"preflight {path}")
        print(f"price      : {report.price}")
        print(f"rail       : {report.network}")
        print(f"throwaway  : {report.ephemeral_payer} (holds no USDC)")
        print(f"server said: HTTP {report.response_status} {report.reason or ''}".rstrip())
        print(f"verdict    : {report.verdict.upper()} — {report.note}")
        if report.details.get("body"):
            print(f"body       : {report.details['body']}")
    return EXIT_OK if report.ok else EXIT_REJECTED


def cmd_wallet(args) -> int:
    settings = load_settings()
    if settings.private_key is None:
        print("no wallet configured (BIQ_PRIVATE_KEY / BIQ_KEY_FILE)")
        print("free resources and `probe` work without one.")
        return EXIT_OK
    document = {
        "address": settings.payer_address,
        "network": settings.network,
        "caip2": settings.caip2,
        "token": USDC[settings.caip2]["symbol"],
        "token_address": USDC[settings.caip2]["address"],
        "key_source": settings.key_source,
        "max_spend_usd": settings.max_spend_usd,
        "max_price_usd": settings.max_price_usd,
    }
    if args.json:
        _emit_json(document)
        return EXIT_OK
    print(f"payer   : {document['address']}")
    print(f"network : {document['network']} ({document['caip2']})")
    print(f"token   : {document['token']} {document['token_address']}")
    print(f"key from: {document['key_source']} (never printed)")
    print(f"caps    : ${document['max_spend_usd']} per run, ${document['max_price_usd']} per call")
    return EXIT_OK


def cmd_ledger(args) -> int:
    settings = load_settings()
    guard = SpendGuard(cap_usd=settings.max_spend_usd, max_price_usd=settings.max_price_usd,
                       ledger_path=settings.ledger_path)
    summary = guard.summary()
    if args.json:
        _emit_json({"summary": summary, "entries": [entry.__dict__ for entry in guard.entries(args.limit)]})
        return EXIT_OK
    print(f"ledger   : {summary['ledger']}")
    print(f"settled  : {summary['calls_settled']} calls, ${summary['spent_total_usd']} "
          f"(${summary['spent_today_usd']} today)")
    for entry in guard.entries(args.limit):
        print(f"  {entry.ts}  {entry.status:<9} {entry.price_usd or '?':>6}  {entry.path}  "
              f"{entry.transaction or '-'}")
    return EXIT_OK


def cmd_doctor(args) -> int:
    """Check everything the first paid call depends on, spending nothing."""
    settings = load_settings()
    checks = []

    print("1. settings")
    print(f"   base url : {settings.base_url}")
    print(f"   network  : {settings.network} ({settings.caip2})")
    print(f"   wallet   : {settings.payer_address or 'not configured (free commands still work)'}")
    print(f"   caps     : ${settings.max_spend_usd} per run / ${settings.max_price_usd} per call")
    checks.append(("settings", True))

    client = BiqClient(settings)
    print("2. free catalog")
    try:
        catalog = client.get_free("catalog")
        count = len(catalog.data.get("data", []))
        print(f"   ok — {count} resources")
        checks.append(("catalog", True))
    except X402Error as exc:
        print(f"   FAILED — {exc}")
        checks.append(("catalog", False))

    print("3. free sample (Bitcoin network activity)")
    try:
        sample = client.get_free("sample")
        as_of = sample.data_payload.get("asOf") if isinstance(sample.data_payload, dict) else None
        print(f"   ok — day {as_of}")
        checks.append(("sample", True))
    except UpstreamUnavailable as exc:
        print(f"   data stale right now (503) — the integration is fine: {exc}")
        checks.append(("sample", None))
    except X402Error as exc:
        print(f"   FAILED — {exc}")
        checks.append(("sample", False))

    print("4. payment challenge on /brief ($0.01)")
    try:
        probe = client.probe("brief")
        challenge = probe.challenge
        rails = challenge.networks() if challenge else []
        price = challenge.cheapest().price_text if challenge and challenge.cheapest() else "?"
        print(f"   ok — {price}, rails: {', '.join(rails)}")
        checks.append(("challenge", True))
    except X402Error as exc:
        print(f"   FAILED — {exc}")
        checks.append(("challenge", False))

    if settings.private_key is None:
        print("5. signing — skipped (no wallet configured)")
    else:
        print("5. signing a challenge with your wallet (not sent)")
        try:
            probe = client.probe("brief")
            requirement = select_requirement(probe.challenge, network=settings.network,
                                            max_price_usd=None)
            plan = build_payment(probe.challenge, requirement, private_key=settings.private_key)
            print(f"   ok — payload {len(plan.header_value)} base64 chars, "
                  f"paying {plan.price_text} to {plan.to_address}")
            checks.append(("signing", True))
        except X402Error as exc:
            print(f"   FAILED — {exc}")
            checks.append(("signing", False))

    failed = [name for name, state in checks if state is False]
    print("")
    if failed:
        print(f"RESULT: {len(failed)} check(s) failed: {', '.join(failed)}")
        return EXIT_ERROR
    print("RESULT: ready for a paid call (nothing has been spent).")
    return EXIT_OK


def cmd_rails(args) -> int:
    print("networks this client can sign:")
    for name, caip2 in sorted(NETWORKS.items()):
        token = USDC[caip2]
        print(f"  {name:<12} {caip2:<14} {token['symbol']} {token['address']}")
    print("Solana rails are listed by the API but not signed by this client "
          "(they need ed25519 and a different payload).")
    return EXIT_OK


# ------------------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="biq",
        description="Blockchain IQ x402 v2 client: free reads, signed payments, spend caps.",
        epilog="Examples: biq catalog | biq sample | biq probe brief | biq pay brief --max-price-usd 0.01",
    )
    parser.add_argument("--network", choices=sorted(NETWORKS), default=None,
                        help="EVM rail to pay on (default: BIQ_NETWORK or base)")
    parser.add_argument("--max-spend-usd", type=float, default=None, help="per-run spend cap")
    parser.add_argument("--max-price-usd", type=float, default=None, help="per-call price ceiling")
    sub = parser.add_subparsers(dest="command", required=True)

    catalog = sub.add_parser("catalog", help="list the x402 catalog (free)")
    catalog.add_argument("--search", default="", help="filter on any field")
    catalog.add_argument("--json", action="store_true")
    catalog.set_defaults(func=cmd_catalog)

    free = sub.add_parser("free", help="GET a free resource")
    free.add_argument("resource")
    free.add_argument("--param", action="append", metavar="KEY=VALUE")
    free.add_argument("--json", action="store_true")
    free.add_argument("--out", default="", help="write the JSON body here")
    free.set_defaults(func=cmd_free)

    probe = sub.add_parser("probe", help="read a resource's 402 challenge (no key, no spend)")
    probe.add_argument("resource")
    probe.add_argument("--param", action="append", metavar="KEY=VALUE")
    probe.add_argument("--json", action="store_true")
    probe.set_defaults(func=cmd_probe)

    plan = sub.add_parser("plan", help="build the PAYMENT-SIGNATURE payload without sending it")
    plan.add_argument("resource")
    plan.add_argument("--param", action="append", metavar="KEY=VALUE")
    plan.add_argument("--json", action="store_true")
    plan.add_argument("--show-header", action="store_true")
    plan.set_defaults(func=cmd_plan)

    pay = sub.add_parser("pay", help="GET a resource, paying via x402 when asked")
    pay.add_argument("resource")
    pay.add_argument("--param", action="append", metavar="KEY=VALUE")
    pay.add_argument("--json", action="store_true")
    pay.add_argument("--out", default="", help="write the JSON body here")
    pay.add_argument("--dry-run", action="store_true", help="sign but never send")
    pay.add_argument("--quiet", action="store_true")
    pay.set_defaults(func=cmd_pay)

    verify = sub.add_parser("verify-payload",
                            help="prove the handshake with a throwaway key (cannot spend)")
    verify.add_argument("resource")
    verify.add_argument("--param", action="append", metavar="KEY=VALUE")
    verify.add_argument("--json", action="store_true")
    verify.set_defaults(func=cmd_verify_payload)

    wallet = sub.add_parser("wallet", help="show the payer address and caps (never the key)")
    wallet.add_argument("--json", action="store_true")
    wallet.set_defaults(func=cmd_wallet)

    ledger = sub.add_parser("ledger", help="spend ledger and totals")
    ledger.add_argument("--limit", type=int, default=10)
    ledger.add_argument("--json", action="store_true")
    ledger.set_defaults(func=cmd_ledger)

    doctor = sub.add_parser("doctor", help="check settings, free endpoints, 402 and signing")
    doctor.set_defaults(func=cmd_doctor)

    rails = sub.add_parser("rails", help="list signable networks and tokens")
    rails.set_defaults(func=cmd_rails)

    sample = sub.add_parser("sample", help="shortcut for `free sample`")
    sample.add_argument("--json", action="store_true")
    sample.set_defaults(func=cmd_free, resource="sample", param=None, out="")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except NoSignerConfigured as exc:
        print(f"no wallet: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (PriceTooHigh, BudgetExceeded, UnsupportedNetwork, UnsupportedAsset, ConfigError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        if exc.hint:
            print(f"hint   : {exc.hint}", file=sys.stderr)
        return EXIT_BUDGET if isinstance(exc, (PriceTooHigh, BudgetExceeded)) else EXIT_USAGE
    except PaymentRejected as exc:
        print(f"payment rejected: {exc}", file=sys.stderr)
        if exc.details.get("settlement"):
            print(f"settlement: {json.dumps(exc.details['settlement'])}", file=sys.stderr)
        if exc.details.get("body"):
            print(f"body      : {exc.details['body']}", file=sys.stderr)
        return EXIT_REJECTED
    except UpstreamUnavailable as exc:
        print(f"upstream: {exc}", file=sys.stderr)
        print("nothing was charged.", file=sys.stderr)
        return EXIT_ERROR
    except UnexpectedPaymentRequired as exc:
        print(f"unexpected 402: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except ChallengeParseError as exc:
        print(f"challenge: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except TransportError as exc:
        print(f"network: {exc}", file=sys.stderr)
        print("a payment may have been sent; check `biq ledger` and the payer address before retrying.",
              file=sys.stderr)
        return EXIT_TRANSPORT
    except HttpError as exc:
        print(f"http {exc.status}: {exc.message}", file=sys.stderr)
        if exc.body:
            print(f"body: {exc.body}", file=sys.stderr)
        return EXIT_ERROR
    except X402Error as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:  # pragma: no cover
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
