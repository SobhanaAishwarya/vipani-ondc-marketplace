# Research paper mapping

**Reference:** "Blockchain Meets AI: Future of Decentralized Digital Commerce with ONDC",
IEEE, <https://ieeexplore.ieee.org/document/11011287>

## A note on access

The paper sits behind IEEE Xplore's paywall and was **not accessible from the environment in
which this project was built**, so this mapping is derived from the assignment sheet's own
summary of the paper's themes (decentralized trust scoring, blockchain transaction
verification, AI fraud detection, intelligent matching, smart-contract dispute resolution)
rather than from the full text.

This is stated plainly because the alternative — writing a confident mapping to a paper one
has not read — would be fabrication. **No claim is made that this project reproduces the
paper's specific architecture, algorithms, parameters or results.** If you can obtain the
full text through your institution, the correct next step is to re-read this table against
it and correct anything that does not match; the structure below is designed to make that
easy.

## Concept → implementation → technology

| # | Concept (per the assignment's description of the paper) | This implementation | Technology | Fidelity |
|---|---|---|---|---|
| 1 | Decentralized trust scoring for network participants | 0–100 five-component formula computed off chain, published to a contract; both values shown to buyers with a match indicator | Python, Solidity, web3.py | **Directly implemented** |
| 2 | Blockchain-based transaction verification | Escrow payment signed in MetaMask; backend independently fetches and validates the receipt; hash, block, contract and gas displayed | Solidity, MetaMask, web3.py | **Directly implemented** |
| 3 | AI fraud detection | LR / RF / XGBoost compared; PR-AUC selection; isotonic calibration; three risk bands; blocks HIGH-risk orders pre-payment | scikit-learn, XGBoost, imbalanced-learn | **Directly implemented** (real data for benchmarking; simulated data for the served model) |
| 4 | Intelligent product/service matching | Hybrid content + item–item CF + popularity, re-ranked by trust, rating, price fit, availability and fraud risk | scikit-learn TF-IDF, NumPy | **Directly implemented** |
| 5 | Smart contracts for automated dispute resolution | Escrow locks funds; a 7-factor weighted decision engine returns refund / release / escalate; the contract executes it | Solidity, Python | **Simplified** — the decision engine runs off chain; only the outcome is enforced on chain |
| 6 | Decentralized identity for participants | Ethereum addresses as identity; profile hash anchored at registration | MetaMask, keccak256 | **Simplified** — no DID standard, no verifiable credentials |
| 7 | ONDC network participation | ONDC-inspired marketplace roles and order lifecycle | FastAPI | **Simulated** — no Beckn protocol, no ONDC registry |
| 8 | Consensus / network-level decentralization | Runs on Ethereum's existing consensus | Ganache / Sepolia | **Inherited**, not implemented |
| 9 | Cross-participant reputation portability | A single shared registry contract that any participant could read | Solidity | **Conceptually demonstrated** with one marketplace |

## Honest classification

**Directly implemented** — trust scoring, transaction verification, fraud detection,
matching, escrow, contract-level access control and dispute execution.

**Simplified relative to what a paper would propose** — dispute *reasoning* is off chain
(on-chain ML is impractical); identity is a plain address rather than a DID; the oracle set
is a small trusted list rather than a decentralized oracle network; a single admin key
resolves escalated disputes.

**Simulated** — ONDC network participation; the marketplace fraud training data; the CTR
user study; the marketplace catalog and transaction history.

**Not attempted** — Beckn protocol adapters; real INR settlement; Layer-2 deployment;
zero-knowledge privacy for trust data; cross-chain interoperability; graph-based collusion
detection.

## Where this project may go beyond a typical paper implementation

- **Probability calibration.** Most student implementations serve raw model output. This one
  demonstrates that uncalibrated output blocked every new customer, and fixes it with a
  dedicated calibration fold (Brier 0.090 → 0.023).
- **An explicit escalation band.** The dispute engine abstains when evidence is balanced
  rather than always producing an answer.
- **Measurement discipline.** Every KPI is produced by a re-runnable script, simulated
  results are labelled at the point of use, and there is no code path that can synthesise a
  transaction hash.

## Future work

1. Move dispute adjudication to a multi-signature or DAO-based arbitration panel.
2. Implement Beckn protocol adapters and register as an ONDC network participant.
3. Deploy to a Layer-2 rollup to make per-transaction on-chain writes economically sensible.
4. Replace the simulated fraud dataset with real network transaction outcomes and retrain
   online as confirmed fraud arrives.
5. Add graph features (shared devices, addresses, payment instruments) to detect collusion
   rings, which single-transaction features cannot see.
6. Run a genuine holdout experiment to *measure* dispute reduction rather than describing
   the mechanism.
7. Use zero-knowledge proofs so a seller can prove "my trust score exceeds 80" without
   publishing their full transaction history.
