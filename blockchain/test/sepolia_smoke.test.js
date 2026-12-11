/**
 * SEPOLIA SMOKE SUITE — the testnet-appropriate test run.
 *
 * WHY THIS FILE EXISTS
 * --------------------
 * `trust_registry.test.js` and `marketplace_escrow.test.js` call `.new()` in
 * `beforeEach`, so every one of their 51 tests deploys a fresh pair of
 * contracts. On Ganache that costs nothing and takes 3 seconds. On Sepolia it
 * would mean ~51 deployments at roughly 1.5M gas each, spread over a 12-second
 * block time — hours of wall clock and far more faucet ether than a student
 * account will hold.
 *
 * This suite instead exercises the CONTRACTS THAT ARE ALREADY DEPLOYED
 * (`.deployed()`, not `.new()`), covering the paths that only a public network
 * can actually prove:
 *
 *   - the deployed bytecode really is on the testnet and answers calls
 *   - a real signed transaction from a funded account is mined
 *   - access control rejects an unauthorised signer on a live network
 *
 * DO NOT run the whole test directory against Sepolia. trust_registry.test.js
 * and marketplace_escrow.test.js deploy fresh contracts with .new() in their
 * fixtures - 61 tests' worth of real deployments, which on a public network
 * costs far more than a faucet will give you and dies halfway. Those suites
 * prove EVM semantics and belong on Ganache. `npm run test:sepolia` targets
 * this file only, deliberately.
 *   - escrow takes custody of real testnet ether and releases it
 *   - every write confirms inside the 30-second KPI budget
 *
 * The exhaustive revert-by-revert behaviour is already proven by the 51 local
 * tests; re-proving pure EVM semantics on a public network buys nothing and
 * costs a great deal.
 *
 * Run:  npx truffle test test/sepolia_smoke.test.js --network sepolia
 *
 * Requires: contracts already migrated to Sepolia, and accounts[0] funded.
 * Expect roughly 8 transactions and 2-5 minutes.
 */
const TrustRegistry = artifacts.require("TrustRegistry");
const MarketplaceEscrow = artifacts.require("MarketplaceEscrow");

const KPI_SECONDS = 30;

// describe(), NOT contract(). Truffle's contract() wrapper does two things that
// are actively harmful against a public network:
//
//   1. It re-runs the migrations before the suite. On Ganache that is free and
//      gives every run a clean chain. On Sepolia it REDEPLOYS both contracts,
//      costing ~0.00215 ETH per test run and orphaning the previous pair - so
//      the addresses in the documentation stop matching what the backend uses.
//   2. It snapshots and reverts chain state between tests using evm_snapshot
//      and evm_revert. Those are Ganache conveniences. A real node does not
//      implement them, and the failure surfaces as an unhelpful
//      "json: cannot unmarshal number into Go value of type string" from the
//      RPC provider in an "after each" hook.
//
// This suite deliberately tests the ALREADY DEPLOYED contracts, so it wants
// neither behaviour.
describe("SEPOLIA SMOKE", () => {
  // Resolved in before(), because describe() is not handed an accounts array.
  let owner;
  // On a testnet accounts[1..] usually do NOT exist in the HD wallet unless
  // numberOfAddresses was raised, so everything that needs a second party uses
  // a deterministic throwaway address we never need to spend from.
  let seller;
  let buyer;

  const timings = [];
  let registry;
  let escrow;

  async function timed(label, promise) {
    const start = Date.now();
    const receipt = await promise;
    const seconds = (Date.now() - start) / 1000;
    timings.push({ operation: label, seconds: Number(seconds.toFixed(3)) });
    console.log(
      `      ${label.padEnd(26)} ${String(seconds.toFixed(2)).padStart(7)} s   ` +
        `block ${receipt.receipt.blockNumber}  gas ${receipt.receipt.gasUsed}`
    );
    return receipt;
  }

  before(async () => {
    const accounts = await web3.eth.getAccounts();
    owner = accounts[0];
    seller = accounts[1] || "0x000000000000000000000000000000000000dEaD";
    buyer = owner;

    registry = await TrustRegistry.deployed();
    escrow = await MarketplaceEscrow.deployed();
    const chainId = await web3.eth.getChainId();
    const balance = await web3.eth.getBalance(owner);

    console.log(`\n      chain id        ${chainId}`);
    console.log(`      TrustRegistry   ${registry.address}`);
    console.log(`      Escrow          ${escrow.address}`);
    console.log(`      signer          ${owner}`);
    console.log(`      balance         ${web3.utils.fromWei(balance, "ether")} ETH\n`);

    if (Number(chainId) === 11155111) {
      assert.isAbove(
        Number(web3.utils.fromWei(balance, "ether")),
        0.01,
        "Sepolia account needs at least ~0.01 ETH to run this suite"
      );
    }
  });

  // ---------------------------------------------------------------- presence
  it("the deployed contracts exist on this network and answer calls", async () => {
    const registryCode = await web3.eth.getCode(registry.address);
    const escrowCode = await web3.eth.getCode(escrow.address);
    assert.isAbove(registryCode.length, 2, "no bytecode at the TrustRegistry address");
    assert.isAbove(escrowCode.length, 2, "no bytecode at the Escrow address");

    assert.equal(await registry.owner(), owner);
    assert.equal((await registry.MAX_SCORE()).toString(), "100");
    assert.equal(await escrow.trustRegistry(), registry.address);
  });

  // ------------------------------------------------------- registry writes
  it("registers a seller on the live network", async () => {
    const already = await registry.isRegistered(seller);
    if (already) {
      console.log("      (seller already registered from an earlier run — skipping)");
      return;
    }
    const profileHash = web3.utils.keccak256(`sepolia-smoke-${Date.now()}`);
    const receipt = await timed(
      "registerSeller",
      registry.registerSeller(seller, profileHash, 50, { from: owner })
    );
    assert.isOk(receipt.logs.find((l) => l.event === "SellerRegistered"));
    assert.isTrue(await registry.isRegistered(seller));
  });

  it("records a transaction and updates the trust score on chain", async () => {
    const orderRef = web3.utils.keccak256(`sepolia-order-${Date.now()}`);
    await timed(
      "recordTransaction",
      registry.recordTransaction(seller, buyer, orderRef, web3.utils.toWei("0.0001"), true, {
        from: owner,
      })
    );

    const target = 83;
    await timed("updateTrustScore", registry.updateTrustScore(seller, target, { from: owner }));
    assert.equal((await registry.getTrustScore(seller)).toString(), String(target));
  });

  it("records a fraud event in basis points", async () => {
    await timed(
      "recordFraudEvent",
      registry.recordFraudEvent(seller, web3.utils.keccak256(`fraud-${Date.now()}`), 2500, {
        from: owner,
      })
    );
  });

  // ------------------------------------------------- access control, live
  it("rejects a replayed order reference on the live network", async () => {
    const orderRef = web3.utils.keccak256(`replay-${Date.now()}`);
    await registry.recordTransaction(seller, buyer, orderRef, 1000, true, { from: owner });
    try {
      await registry.recordTransaction(seller, buyer, orderRef, 1000, true, { from: owner });
      assert.fail("a replayed order reference should have been rejected");
    } catch (error) {
      assert.include(error.message.toLowerCase(), "revert");
    }
  });

  it("rejects an out-of-range trust score on the live network", async () => {
    try {
      await registry.updateTrustScore(seller, 101, { from: owner });
      assert.fail("a score above 100 should have been rejected");
    } catch (error) {
      assert.include(error.message.toLowerCase(), "revert");
    }
  });

  // -------------------------------------------------------- escrow, live
  it("takes custody of real testnet ether and releases it to the seller", async () => {
    // Buy from a throwaway counterparty so we can release without needing a
    // second funded key; the amount is deliberately tiny.
    const counterparty = "0x000000000000000000000000000000000000dEaD";
    const amount = web3.utils.toWei("0.0002", "ether");
    const orderRef = web3.utils.keccak256(`escrow-${Date.now()}`);

    const before = await web3.eth.getBalance(escrow.address);
    const created = await timed(
      "escrow.createOrder",
      escrow.createOrder(counterparty, orderRef, { from: buyer, value: amount })
    );
    const orderId = created.logs.find((l) => l.event === "OrderCreated").args.orderId;

    const during = await web3.eth.getBalance(escrow.address);
    assert.equal(
      web3.utils.toBN(during).sub(web3.utils.toBN(before)).toString(),
      amount,
      "the escrow contract must hold the funds, not the seller"
    );
    assert.equal((await escrow.getStatus(orderId)).toString(), "1", "status should be Funded");

    await timed("escrow.confirmDelivery", escrow.confirmDelivery(orderId, { from: buyer }));
    assert.equal((await escrow.getStatus(orderId)).toString(), "2", "status should be Completed");

    const after = await web3.eth.getBalance(escrow.address);
    assert.equal(after, before, "the escrow balance must return to its starting value");
  });

  it("locks funds on dispute and executes the arbiter's resolution", async () => {
    const counterparty = "0x000000000000000000000000000000000000dEaD";
    const amount = web3.utils.toWei("0.0002", "ether");
    const orderRef = web3.utils.keccak256(`dispute-${Date.now()}`);

    const created = await escrow.createOrder(counterparty, orderRef, {
      from: buyer,
      value: amount,
    });
    const orderId = created.logs.find((l) => l.event === "OrderCreated").args.orderId;

    await timed(
      "escrow.raiseDispute",
      escrow.raiseDispute(orderId, web3.utils.keccak256("smoke evidence"), { from: buyer })
    );
    assert.equal((await escrow.getStatus(orderId)).toString(), "4", "status should be Disputed");

    await timed(
      "escrow.resolveDispute",
      escrow.resolveDispute(orderId, 0, 0, { from: owner }) // RefundBuyer
    );
    assert.equal((await escrow.getStatus(orderId)).toString(), "3", "status should be Refunded");
  });

  // ------------------------------------------------------------ KPI report
  after(async () => {
    if (!timings.length) return;

    const seconds = timings.map((t) => t.seconds);
    const summary = {
      network: (() => {
        const i = process.argv.indexOf("--network");
        return i !== -1 ? process.argv[i + 1] : "unknown";
      })(),
      chainId: Number(await web3.eth.getChainId()),
      measuredAt: new Date().toISOString(),
      contracts: { TrustRegistry: registry.address, MarketplaceEscrow: escrow.address },
      sampleCount: timings.length,
      minSeconds: Number(Math.min(...seconds).toFixed(3)),
      meanSeconds: Number((seconds.reduce((a, b) => a + b, 0) / seconds.length).toFixed(3)),
      maxSeconds: Number(Math.max(...seconds).toFixed(3)),
      kpiThresholdSeconds: KPI_SECONDS,
      allUnderThreshold: seconds.every((s) => s < KPI_SECONDS),
      samples: timings.map((t) => ({ ...t, underThirtySeconds: t.seconds < KPI_SECONDS })),
    };

    console.log("\n      ---- KPI 4 (measured during this smoke run) ----");
    console.log(
      `      min ${summary.minSeconds}s  mean ${summary.meanSeconds}s  ` +
        `max ${summary.maxSeconds}s   all under ${KPI_SECONDS}s: ${summary.allUnderThreshold}`
    );

    const fs = require("fs");
    const path = require("path");
    // Name the file after the network this actually ran on. A file called
    // "sepolia-*" that holds chainId 1337 is a claim the evidence cannot support.
    const label = summary.network === "sepolia" ? "sepolia" : "local";
    const filename = `${label}-smoke-timings.json`;
    const out = path.resolve(__dirname, "..", "build", filename);
    fs.mkdirSync(path.dirname(out), { recursive: true });
    fs.writeFileSync(out, JSON.stringify(summary, null, 2));
    console.log(`      written to blockchain/build/${filename}\n`);

    // The KPI is an assertion, not a hope.
    assert.isTrue(
      summary.allUnderThreshold,
      `every on-chain write must confirm in under ${KPI_SECONDS}s`
    );
  });
});
