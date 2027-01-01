# zatrun

Buy AI answers from the terminal, paid in shielded ZEC (Zcash).

```bash
uv tool install git+https://github.com/i-oeng/zatrun-cli    # or: pipx install git+https://github.com/i-oeng/zatrun-cli
zatrun deposit 1                        # QR code for $1 of ZEC, waits for the payment
zatrun ask "why is the sky blue?"       # about $0.005, taken from the deposit
cat notes.txt | zatrun ask "summarise this" -
zatrun balance
zatrun models
zatrun refund <your address>            # unused credit back, sent by hand
zatrun gpu rent "RTX 4090" @me          # GPU rental is not open yet: joins the waitlist (or: gpu offer)
zatrun terms                            # what is stored, refunds, what is not allowed
```

The QR code is 24 columns wide in Windows Terminal, kitty, WezTerm and Ghostty, and 47 columns in other terminals. You get your own deposit address, so no memo is needed: pay from any Zcash wallet that can send to a `u1` address, by QR code or by copying the address.

## For AI agents

Put `--json` before the command: `zatrun --json ask "..."`. The agent needs no wallet. It can only spend what was deposited, and this command does not let it ask for a refund, which needs a person at a terminal. `zatrun --json deposit 1` returns a payment link to hand to a person.

## Good to know

- This is a small trial service. Deposits are at most $5: only deposit what you can afford to lose.
- `~/.zatrun-key` holds your credit. Whoever has it can spend it, and a lost key cannot be replaced: back it up.
- Your text is not private from the seller. Answers come from models we buy through Overpay, so we, Overpay and the company behind the model can read it. The payment is what is shielded.
- A lost connection never charges twice, and a failed answer is credited back.
- The program trusts the server, over HTTPS, for the address to pay. `ZATRUN_URL` and `ZATRUN_KEY_FILE` change the server and the key file.

This repository holds the program you install. The server's code is not public. License: MIT.
