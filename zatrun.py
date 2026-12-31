"""zatrun: buy AI answers from the terminal, paid in shielded ZEC. No account, no email.

You pay a deposit once from any Zcash wallet, then each answer is taken from it. An AI agent can use the same command:
it needs no wallet and can only spend what you deposited. Answers go to stdout, everything else to stderr.
"""
import argparse
import base64
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request

URL = os.environ.get("ZATRUN_URL", "https://forteveriti.tail8331b7.ts.net:10000").rstrip("/")
KEY_FILE = os.environ.get("ZATRUN_KEY_FILE", os.path.join(os.path.expanduser("~"), ".zatrun-key"))
MAX_DEPOSIT_USD = 5  # the provider holds deposits, so keep them small


def say(*text):
    print(*text, file=sys.stderr, flush=True)


def call(path, body=None, timeout=60):
    req = urllib.request.Request(URL + path, None if body is None else json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.load(e)
        except ValueError:  # the proxy answered, not the provider
            return e.code, {"error": f"the service answered {e.code}"}


def ok(answer):
    status, body = answer
    if status != 200:
        sys.exit(f"zatrun: {body.get('error', status)}")
    return body


def key(create=False):
    """The secret that owns the credit. Whoever has it can spend it."""
    if os.path.exists(KEY_FILE):
        with open(KEY_FILE) as f:
            found = f.read().strip()
        if not re.fullmatch(r"[0-9a-f]{32}", found):
            sys.exit(f"zatrun: {KEY_FILE} does not hold a zatrun key")
        return found
    if not create:
        sys.exit("zatrun: no credit yet, run: zatrun deposit")
    new = secrets.token_hex(16)
    with os.fdopen(os.open(KEY_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        f.write(new)
    return new


def info():
    got = ok(call("/info"))
    if not got["available"]:
        sys.exit(f"zatrun: not taking jobs now: {got.get('reason')}")
    return got


def balance():
    return ok(call("/credit", {"account": key()}, timeout=150))["balance_zats"]


def show(args, data, text):
    print(json.dumps(data) if args.json else text)


def models(args):
    prices = info()["prices"]
    show(args, prices, "\n".join(f"{m:<44} {p['zats']:>7} zats" + (f"  ${p['usd']}" if p["usd"] else "")
                                 for m, p in prices.items()))


def deposit(args):
    if not 0 < args.usd <= MAX_DEPOSIT_USD:
        sys.exit(f"zatrun: deposit between $0 and ${MAX_DEPOSIT_USD}")
    offer = info()
    price = next(iter(offer["prices"].values()))
    if not price["usd"]:
        sys.exit("zatrun: this provider has no dollar prices")
    zats = round(args.usd / price["usd"] * price["zats"])
    secret = key(create=True)
    memo = base64.urlsafe_b64encode(f"credit-{secret}".encode()).decode().rstrip("=")
    link = f"zcash:{offer['payTo']}?amount={zats // 10**8}.{zats % 10**8:08d}&memo={memo}"
    if args.json:  # for agents: hand the link to the person, then ask for the balance
        return print(json.dumps({"pay_link": link, "zats": zats, "then": "zatrun balance"}))
    before = balance()
    import segno
    segno.make(link, error="l").terminal(out=sys.stderr, compact=True)
    say(f"Scan with a Zcash wallet to deposit ${args.usd:g} ({zats / 10**8:.8f} ZEC). Keep the memo: it is your secret key.")
    say(f"On this device: {link}")
    say(f"Your key is in {KEY_FILE}: back it up, a lost key cannot be replaced. Terms: zatrun terms")
    say("Waiting for the payment (usually under 2 minutes). Ctrl+C is safe: 'zatrun balance' finds it later.")
    deadline = time.time() + 900
    while time.time() < deadline:
        time.sleep(5)
        now = balance()
        if now > before:
            return print(f"Received. Credit: {now} zats")
    sys.exit("zatrun: nothing arrived yet, check later with: zatrun balance")


def ask(args):
    text = " ".join(t for t in args.text if t != "-")
    if "-" in args.text:  # only when asked: an agent's stdin is often open and silent, and reading it would hang
        text = "\n\n".join(t for t in (text, sys.stdin.read().strip()) if t)
    if not text:
        sys.exit('zatrun: nothing to ask. Example: zatrun ask "why is the sky blue?"')
    secret, prices = key(), info()["prices"]
    model = args.model or next(iter(prices))
    if model not in prices:
        sys.exit(f"zatrun: no model {model}, choose from: {', '.join(prices)}")
    # the same request id on every try, so a lost answer is never charged twice; the cap is the price just shown
    body = {"model": model, "input": text, "account": secret, "request_id": secrets.token_hex(16),
            "max_price_zats": int(prices[model]["zats"] * 1.05) + 1}
    deadline, failures = time.time() + 330, 0
    while True:
        try:
            status, got = call("/jobs", body, timeout=330)
        except OSError as e:
            failures += 1
            if failures > 3:
                sys.exit(f"zatrun: no connection ({e})")
            status = 202
        if status != 202:
            break
        if time.time() > deadline:
            sys.exit("zatrun: no answer in time")
        time.sleep(3)
    if status == 402:
        sys.exit("zatrun: not enough credit, run: zatrun deposit")
    ok((status, got))
    # no control characters: a model's answer must not be able to drive the terminal
    show(args, got, re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", got["output"]))
    if not args.json:
        say(f"[{got['price_zats']} zats, {got['balance_zats']} left]")


def show_balance(args):
    zats = balance()
    show(args, {"balance_zats": zats}, f"{zats} zats ({zats / 10**8:.8f} ZEC)")


def refund(args):
    secret = key()
    if not sys.stdin.isatty():  # an agent that was tricked must not send the credit to someone else
        sys.exit("zatrun: a person has to run refund in a terminal")
    say(f"All unused credit, minus the network fee, will be sent to:\n{args.address}")
    if input("Type yes to continue: ") != "yes":
        sys.exit("zatrun: cancelled")
    got = ok(call("/refund", {"account": secret, "address": args.address}))
    show(args, got, f"{got['refund_zats']} zats: {got['status']}" + (f", tx {got['txid']}" if got["txid"] else ""))


def gpu(args):
    got = ok(call("/waitlist", {"side": args.side, "gpu": args.card, "contact": args.contact}))
    show(args, got, "GPU rental is not open yet. You are on the waitlist, we will contact you.")


def terms(args):
    got = ok(call("/terms"))
    show(args, got, f"{got['terms']}\nOperator: {got['contact']}")


def main():
    for stream in sys.stdin, sys.stdout, sys.stderr:
        stream.reconfigure(encoding="utf8")
    p = argparse.ArgumentParser(prog="zatrun", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", help="machine readable output (put it before the command)")
    sub = p.add_subparsers(required=True, metavar="command")

    def command(name, run, text):
        c = sub.add_parser(name, help=text, description=text)
        c.set_defaults(run=run)
        return c
    c = command("ask", ask, 'ask a model; - adds piped text: cat file | zatrun ask "summarise this" -')
    c.add_argument("text", nargs="*")
    c.add_argument("-m", "--model")
    command("deposit", deposit, "add credit with a QR code").add_argument("usd", nargs="?", type=float, default=1)
    command("balance", show_balance, "show unused credit")
    command("models", models, "list models and prices")
    command("refund", refund, "get unused credit back").add_argument("address", help="your unified address")
    c = command("gpu", gpu, "join the GPU rental waitlist (not open yet)")
    c.add_argument("side", choices=["rent", "offer"])
    c.add_argument("card", help='for example "RTX 4090"')
    c.add_argument("contact", help="Telegram, email or similar; the operator can read it")
    command("terms", terms, "what is stored, refunds, and what is not allowed")
    args = p.parse_args()
    try:
        args.run(args)
    except KeyboardInterrupt:
        sys.exit(130)
    except OSError as e:
        sys.exit(f"zatrun: no connection to the service ({e})")


if __name__ == "__main__":
    main()
