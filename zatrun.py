"""AI answers paid in shielded ZEC. Answers go to stdout, everything else to stderr."""
import argparse
import base64
import contextlib
import itertools
import json
import os
import re
import secrets
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request

URL = os.environ.get("ZATRUN_URL", "https://forteveriti.tail8331b7.ts.net:10000").rstrip("/")
KEY_FILE = os.environ.get("ZATRUN_KEY_FILE", os.path.join(os.path.expanduser("~"), ".zatrun-key"))
MAX_DEPOSIT_USD = 5  # the provider holds deposits, so keep them small


LOGO = """\
▀█ ▄▀█ ▀█▀ █▀█ █ █ █▄ █
█▄ █▀█  █  █▀▄ █▄█ █ ▀█"""
BRIGHT, DIM = "38;5;114", "38;5;65"  # one colour, bright and dim, like an old green monitor


def fancy(stream):
    """Colour and motion only for a person at a terminal; pipes and agents get plain text."""
    return stream.isatty() and "NO_COLOR" not in os.environ


def paint(text, colour=BRIGHT, stream=None):
    return f"\x1b[{colour}m{text}\x1b[0m" if fancy(stream or sys.stdout) else text


def say(text="", colour=DIM):
    print(paint(text, colour, sys.stderr), file=sys.stderr, flush=True)


@contextlib.contextmanager
def busy(label, indent=0):
    """A small animation with a clock while we wait."""
    if not fancy(sys.stderr):
        yield
        return
    done, start = threading.Event(), time.time()
    label = label[:max(0, shutil.get_terminal_size().columns - 10 - indent)]  # a wrapped line could not be redrawn

    def spin():
        for frame in itertools.cycle("█▓▒░▒▓"):
            clock = "{}:{:02d}".format(*divmod(int(time.time() - start), 60))
            print(f"\r{' ' * indent}{paint(frame, BRIGHT, sys.stderr)} {paint(f'{label} {clock}', DIM, sys.stderr)}", end="",
                  file=sys.stderr, flush=True)
            if done.wait(0.12):
                break
        print("\r\x1b[K", end="", file=sys.stderr, flush=True)
    t = threading.Thread(target=spin, daemon=True)
    t.start()
    try:
        yield
    finally:
        done.set()
        t.join()


def small_blocks():
    """Whether the terminal can draw six pixels in a character. Others get two, which every terminal can draw.
    shortcut: knows these terminals only, and not their version; add others when someone has checked them."""
    return "WT_SESSION" in os.environ or "KITTY_WINDOW_ID" in os.environ or \
        os.environ.get("TERM_PROGRAM") in ("WezTerm", "ghostty")


def qr(link):
    """The QR code as text, lit green on black whatever the terminal's own colours are.
    The lit border is what scanners need to find the code. 2 pixels (4 is standard) read well in our tests as long as
    black follows, so white terminals get a black frame."""
    import segno
    rows = [[not dark for dark in row] for row in segno.make(link, error="l").matrix_iter(border=2)]
    wide, tall = (2, 3) if small_blocks() else (1, 2)
    width = len(rows) + 2
    width += width % wide
    rows = [[False] * width, *([False, *row, *[False] * (width - 1 - len(row))] for row in rows), [False] * width]
    rows += [[False] * width] * (-len(rows) % tall)

    def block(x, y):
        bits = sum(rows[y + i // wide][x + i % wide] << i for i in range(wide * tall))
        if tall == 2:
            return " ▀▄█"[bits]
        # Unicode leaves out the four of the 64 patterns that older characters already cover
        return {0: " ", 21: "▌", 42: "▐", 63: "█"}.get(bits) or chr(0x1FB00 + bits - 1 - (bits > 21) - (bits > 42))
    return [f"\x1b[{BRIGHT};48;5;16m" + "".join(block(x, y) for x in range(0, width, wide)) + "\x1b[0m"
            for y in range(0, len(rows), tall)]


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
    show(args, prices, "\n".join(f"{paint(f'{m:<36}')} {p['zats']:>6} zats" + paint(f"  ${p['usd']}" if p["usd"] else "", DIM)
                                 for m, p in prices.items()))


def deposit(args):
    if not 0 < args.usd <= MAX_DEPOSIT_USD:
        sys.exit(f"zatrun: deposit between $0 and ${MAX_DEPOSIT_USD}")
    with busy("connecting"):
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
    with busy("reading your credit"):
        before = balance()
    code, columns = qr(link), shutil.get_terminal_size().columns
    width = len(re.sub(r"\x1b\[[0-9;]*m", "", code[0]))
    if columns < width:
        say(f"Window too narrow for the QR code: {width} columns needed.", BRIGHT)
    else:
        print("", *(" " * ((columns - width) // 2) + line for line in code), sep="\n", file=sys.stderr)
    say()
    for text, colour in (f"${args.usd:g} = {zats / 10**8:.8f} ZEC", BRIGHT), ("keep the memo, it is your key", DIM):
        say(" " * ((columns - len(text)) // 2) + text, colour)
    say("\nOr fill in these three. Without the memo the payment is not credited.")
    for name, value in ("address", offer["payTo"]), ("amount", f"{zats / 10**8:.8f}"), ("memo", f"credit-{secret}"):
        say(name)
        say(value, BRIGHT)  # on its own line, so it can be copied whole
    say(f"\nPayment link, for wallets that open one:\n{link}\n")
    deadline = time.time() + 900
    with busy("waiting", (columns - 14) // 2):
        while time.time() < deadline:
            time.sleep(5)
            now = balance()
            if now > before:
                break
    if now > before:
        return print(paint("PAID") + f"  {now} zats\n" + paint(f"back up {KEY_FILE}", DIM))
    sys.exit("zatrun: nothing arrived yet, check later with: zatrun balance")


def run_job(body):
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
            return status, got
        if time.time() > deadline:
            sys.exit("zatrun: no answer in time")
        time.sleep(3)


def ask(args):
    text = " ".join(t for t in args.text if t != "-")
    if "-" in args.text:  # only when asked: an agent's stdin is often open and silent, and reading it would hang
        text = "\n\n".join(t for t in (text, sys.stdin.read().strip()) if t)
    if not text:
        sys.exit('zatrun: nothing to ask. Example: zatrun ask "why is the sky blue?"')
    secret = key()
    with busy("connecting"):
        prices = info()["prices"]
    model = args.model or next(iter(prices))
    if model not in prices:
        sys.exit(f"zatrun: no model {model}, choose from: {', '.join(prices)}")
    # the same request id on every try, so a lost answer is never charged twice; the cap is the price just shown
    body = {"model": model, "input": text, "account": secret, "request_id": secrets.token_hex(16),
            "max_price_zats": int(prices[model]["zats"] * 1.05) + 1}
    with busy(model.split("/")[-1]):
        status, got = run_job(body)
    if status == 402:
        sys.exit("zatrun: not enough credit, run: zatrun deposit")
    ok((status, got))
    # no control characters: a model's answer must not be able to drive the terminal
    show(args, got, re.sub(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", "", got["output"]))
    if not args.json:
        say(f"\n{got['price_zats']} zats, {got['balance_zats']} left")


def show_balance(args):
    with busy("checking the chain"):
        zats = balance()
    show(args, {"balance_zats": zats}, paint(f"{zats} zats") + paint(f"  {zats / 10**8:.8f} ZEC", DIM))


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
    show(args, got, "On the waitlist. GPU rental is not open yet.")


def terms(args):
    got = ok(call("/terms"))
    show(args, got, f"{got['terms']}\nOperator: {got['contact']}")


def home(args):
    print("\n" + paint(LOGO) + "\n")
    for command, text in (("deposit 1", "add $1"), ('ask "..."', "ask a model"), ("balance", "credit left"),
                          ("models", "prices"), ("refund <address>", "credit back"),
                          ('gpu rent "RTX 4090" @me', "GPU waitlist"), ("terms", "")):
        print(f"  {paint(f'{command:<26}')}{paint(text, DIM)}".rstrip())
    print()


def main():
    for stream in sys.stdin, sys.stdout, sys.stderr:
        stream.reconfigure(encoding="utf8")
    if os.name == "nt":
        os.system("")  # turns on colour codes in the old Windows console
    p = argparse.ArgumentParser(prog="zatrun", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--json", action="store_true", help="machine readable output (put it before the command)")
    sub = p.add_subparsers(metavar="command")
    p.set_defaults(run=home)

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
