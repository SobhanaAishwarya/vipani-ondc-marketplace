# Cryptography in this project

Written for a final-year engineering viva: what each cryptographic idea is, why this
project needs it, and exactly where it appears in the code.

The guiding rule throughout: **no custom cryptography anywhere.** Every mechanism below is
either a standard primitive from a maintained library or Ethereum's own built-in scheme.
Inventing cryptography is how projects get broken, and a student project has no business
doing it.

---

## 1. Hash functions

A hash function takes input of any size and produces a fixed-size output, with three
properties that matter here:

- **Deterministic** — the same input always gives the same output.
- **One-way** — you cannot work backwards from the output to the input.
- **Collision-resistant** — you cannot realistically find two inputs with the same output.

Change one character of the input and roughly half the output bits flip. That is what makes
a hash useful as a *fingerprint*.

### Where this project uses hashing

#### keccak256 — Ethereum's hash function

`keccak256` is the 256-bit hash Ethereum uses everywhere. This project uses it in four
places:

**a) Order references.** `backend/app/blockchain/client.py`

```python
def order_reference(order_id: int) -> bytes:
    return Web3.keccak(text=f"ONDC-ORDER-{order_id}")
```

The chain stores `keccak256("ONDC-ORDER-42")`, not the number 42. This commits to a specific
order without publishing the marketplace's internal numbering, and because hashing is
deterministic the same order always maps to the same 32-byte reference — which is what lets
`TrustRegistry.recordTransaction` reject a replay of an order it has already recorded.

**b) Dispute evidence anchoring.** `backend/app/routes/misc_routes.py`

```python
evidence_hash = Web3.keccak(text=payload.evidence).hex()
```

The buyer's evidence text may contain private details, so it stays in the database. Only
its hash goes on chain (`MarketplaceEscrow.raiseDispute(orderId, evidenceHash)`). Later,
anyone can hash the stored text and compare: if the hashes match, the evidence is exactly
what was submitted at dispute time. If someone edited it afterwards, the hashes diverge.
This is a **commitment scheme** — commit to the content publicly, reveal it privately.

**c) Seller profile anchoring.** `TrustRegistry.registerSeller(seller, profileHash, score)`
stores a hash of the seller's canonical profile, so a later change to the business name or
category is detectable.

**d) Function selectors.** A Solidity function's 4-byte selector is the first four bytes of
`keccak256` of its signature — `keccak256("createOrder(address,bytes32)")[0:4]` =
`0x4d471e85`. This project derives them from the compiled ABI at runtime
(`ChainClient.escrow_selectors`) rather than hard-coding them, precisely because a signature
change would otherwise leave the browser calling a function that no longer exists.

#### bcrypt — password hashing

`backend/app/auth/security.py`

```python
salt = bcrypt.gensalt(rounds=12)
return bcrypt.hashpw(plain.encode(), salt).decode()
```

Passwords are **not** hashed with keccak256 or SHA-256, and this distinction matters in a viva:

- A general-purpose hash is *fast* — which is exactly what an attacker wants when trying
  billions of guesses against a stolen database.
- **bcrypt is deliberately slow.** The `rounds=12` cost factor means each hash takes roughly
  0.25 seconds. That is unnoticeable when one user logs in and ruinous for an attacker
  trying to brute-force.
- **bcrypt salts automatically.** A random salt is generated per password and stored inside
  the hash string. Two users with the same password get completely different hashes, which
  defeats rainbow tables and stops an attacker learning that two accounts share a password.

The test `test_password_hash_is_salted_and_verifiable` asserts exactly this: hashing the
same password twice produces two different strings, and both verify.

Because hashing is one-way, this server **cannot recover a user's password** — which is why
a real system offers a reset link rather than "here is your password".

---

## 2. Public-key cryptography and digital signatures

### Key pairs

An Ethereum account is a key pair:

- a **private key**: a 256-bit random number, kept secret;
- a **public key**: derived from the private key by elliptic-curve multiplication on the
  **secp256k1** curve;
- an **address**: the last 20 bytes of `keccak256(public key)`, written as
  `0x` + 40 hex characters.

The derivation goes one way only. You can compute the address from the private key in
microseconds; going backwards would take longer than the age of the universe with current
hardware. That asymmetry is the whole foundation.

### Signatures (ECDSA)

To send an Ethereum transaction you **sign** it with your private key, producing a signature
`(r, s, v)`. Anyone can then verify two things without ever seeing the private key:

- **Authenticity** — only the holder of that private key could have produced this signature.
- **Integrity** — the signature covers the transaction contents (recipient, value, calldata,
  nonce, chain id), so changing any byte invalidates it.

Ethereum goes one step further: from a signature and the signed message you can *recover*
the signer's address (`ecrecover`). That is why a transaction does not need to carry a
"from" field — the network derives it from the signature.

### Where this project uses it

**Buyers sign their own payments.** `frontend/js/wallet.js` calls
`window.ethereum.request({ method: "eth_sendTransaction", ... })`. MetaMask shows the buyer
what they are signing, they approve, MetaMask signs with their private key, and the network
receives a signed transaction.

The security consequence, stated plainly for the viva:

> This application never sees, asks for, transmits or stores a private key or seed phrase.
> There is no code path that could, because MetaMask does not expose them to a web page at
> all. The server only ever learns the public address and, afterwards, the transaction hash.

**The backend has its own signer for administrative writes.** Publishing a trust score or
executing a dispute outcome is done by the marketplace, not the buyer, so the backend signs
those with a key supplied through `BACKEND_SIGNER_PRIVATE_KEY` in `.env`. That key is
never committed, never logged, and on a local Ganache chain it is not needed at all (the
node's first account is already unlocked).

**Nonces prevent replay.** Every transaction carries the sender's account nonce, and the
network rejects a nonce it has already processed. So a signed transaction cannot be
captured and re-broadcast to move the money twice. The chain id is signed too (EIP-155),
so a transaction signed for Sepolia cannot be replayed on mainnet.

---

## 3. Blockchain immutability — what it does and does not guarantee

Each block contains the hash of the previous block, so the chain is a hash chain. Altering
a past transaction changes that block's hash, which invalidates every block after it, which
would require redoing all of their proof-of-work or proof-of-stake faster than the rest of
the network is producing new blocks. In practice, past blocks are settled.

Transactions within a block are summarised by a **Merkle root** in the block header, so a
single 32-byte value commits to every transaction in the block and any one of them can be
proven to be included with a short proof rather than the whole block.

**What this buys the project:** once
`TrustScoreUpdated(seller, 50, 87, 1719408000)` is in a block, the marketplace operator
cannot quietly rewrite that seller's history. Buyers can read the score straight from the
contract rather than trusting the marketplace's API.

**What it does not buy — the honest limitation:** immutability guarantees that *the recorded
data has not changed*, not that *the recorded data was true*. The trust score is computed
off chain from the marketplace's own database. A dishonest operator could publish a wrong
score; the chain would faithfully preserve the wrong score forever. What the chain actually
provides is **tamper-evidence and an audit trail**, not truth. Closing that gap would need
an oracle network or on-chain computation over verifiable inputs, which is listed under
future work.

---

## 4. Cryptographic verification in the transaction flow

The important property of the payment flow is that **the backend never trusts the browser**.

1. The browser reports "I paid, here is hash `0xabc…`".
2. `POST /api/blockchain/record-transaction` does **not** believe it. It calls
   `eth_getTransactionReceipt` against the Ethereum node and checks:
   - a receipt exists for that hash;
   - `receipt.status == 1` (the transaction succeeded rather than reverting);
   - `receipt.to` is one of *our* deployed contract addresses.
3. Only then is the order confirmed, and the block number, gas used and contract address
   are read **from the receipt**, not from the client.

A client that sends a well-formed but fictional hash gets a 404; a client that sends a hash
from some unrelated transaction gets a 400. Both are covered by tests
(`test_fabricated_transaction_hash_is_rejected`) and by an explicit end-to-end check.

**There is no code path in this project that generates a transaction hash.** Every hash in
the database came out of a real receipt. An unpaid order deliberately carries
`blockchain_hash = None` rather than a plausible-looking fake.

---

## 5. Transport and session security

- **JWT session tokens** (`backend/app/auth/security.py`) are signed with **HMAC-SHA256**.
  HMAC is a keyed hash: only someone holding `JWT_SECRET` can produce a valid signature, so
  a user cannot edit their own token to claim `"role": "ADMIN"`. The test
  `test_tampered_token_is_rejected` replaces the signature and asserts the token is refused.
  Note a JWT is *signed, not encrypted* — anyone can read its claims — so it carries only a
  user id, a role and an expiry, never anything secret.
- **Token storage.** The token lives in `sessionStorage`, not a cookie. It is therefore not
  attached automatically to cross-site requests, which removes the CSRF attack surface
  entirely, and it is discarded when the tab closes.
- **HTTPS in production.** The development server runs plain HTTP on localhost. Any real
  deployment must terminate TLS, because a JWT sent over plain HTTP can be read in transit.

---

## 6. What a viva examiner might ask

**"Why not just store the trust score in your database?"**
You could, and the database *is* the working copy. The chain adds tamper-evidence: an
append-only, timestamped, signed record that the marketplace operator cannot silently
rewrite, and that a buyer can verify without trusting the operator.

**"Why hash the dispute evidence instead of storing it on chain?"**
Cost and privacy. On-chain storage is expensive, and the evidence may contain personal
details that must not be published permanently and publicly. The hash is 32 bytes, costs
almost nothing, reveals nothing, and still proves the evidence was not altered later.

**"Why bcrypt instead of SHA-256 for passwords?"**
SHA-256 is fast by design, which helps an attacker brute-forcing a stolen database. bcrypt
is deliberately slow and salted per password.

**"Could someone steal a user's funds through your site?"**
Not through key theft — the site never has the key. A user still has to read what MetaMask
shows them before approving, which is why the checkout screen states the escrow address and
the exact amount before the popup opens.

**"What stops a seller inflating their own trust score?"**
`TrustRegistry` access control. `updateTrustScore`, `recordTransaction`, `recordDispute` and
`recordFraudEvent` all carry `onlyOracle`. A seller's own address is not an oracle, so the
call reverts — covered by the test
`blocks a seller from writing their own trust score`.

**"What stops the same successful order being recorded twice to pad a seller's history?"**
`recordedTransactions[orderRef]` in `TrustRegistry`. Each order reference can be recorded
once; a replay reverts.

---

## References

- Bitcoin/Ethereum hash chains and Merkle trees — Ethereum Yellow Paper
- secp256k1 and ECDSA — SEC 2: Recommended Elliptic Curve Domain Parameters
- bcrypt — Provos & Mazières, *A Future-Adaptable Password Scheme*, USENIX 1999
- JWT — RFC 7519; HMAC — RFC 2104
- EIP-155 (replay protection across chains)
