/**
 * TrustRegistry contract tests.
 *
 * Run locally:   npx truffle test --network development
 * Run on Sepolia: npx truffle test --network sepolia   (needs a funded account)
 */
const TrustRegistry = artifacts.require("TrustRegistry");
const { expectRevert } = require("./helpers");

contract("TrustRegistry", (accounts) => {
  const [owner, oracle, seller, buyer, stranger] = accounts;
  const profileHash = web3.utils.keccak256("seller-profile-v1");

  let registry;

  beforeEach(async () => {
    registry = await TrustRegistry.new({ from: owner });
  });

  // ------------------------------------------------------------ deployment
  it("sets the deployer as owner and as an oracle", async () => {
    assert.equal(await registry.owner(), owner);
    assert.isTrue(await registry.oracles(owner));
    assert.equal((await registry.MAX_SCORE()).toString(), "100");
  });

  // --------------------------------------------------- seller registration
  it("registers a seller and emits SellerRegistered", async () => {
    const receipt = await registry.registerSeller(seller, profileHash, 50, { from: owner });

    const log = receipt.logs.find((l) => l.event === "SellerRegistered");
    assert.isOk(log, "SellerRegistered not emitted");
    assert.equal(log.args.seller, seller);
    assert.equal(log.args.profileHash, profileHash);

    assert.isTrue(await registry.isRegistered(seller));
    assert.equal((await registry.getTrustScore(seller)).toString(), "50");
    assert.equal((await registry.sellerCount()).toString(), "1");
    assert.equal(await registry.sellerAt(0), seller);
  });

  it("rejects duplicate registration", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    await expectRevert(
      registry.registerSeller(seller, profileHash, 50, { from: owner }),
      "seller already registered"
    );
  });

  it("rejects the zero address", async () => {
    await expectRevert(
      registry.registerSeller(
        "0x0000000000000000000000000000000000000000",
        profileHash,
        50,
        { from: owner }
      ),
      "zero address"
    );
  });

  it("rejects an out-of-range initial score", async () => {
    await expectRevert(
      registry.registerSeller(seller, profileHash, 101, { from: owner }),
      "score out of range"
    );
  });

  // ------------------------------------------------------- access control
  it("blocks a non-oracle from registering a seller", async () => {
    await expectRevert(
      registry.registerSeller(seller, profileHash, 50, { from: stranger }),
      "not an authorised oracle"
    );
  });

  it("blocks a seller from writing their own trust score", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    await expectRevert(
      registry.updateTrustScore(seller, 100, { from: seller }),
      "not an authorised oracle"
    );
  });

  it("lets the owner add and remove an oracle", async () => {
    await registry.setOracle(oracle, true, { from: owner });
    assert.isTrue(await registry.oracles(oracle));

    await registry.registerSeller(seller, profileHash, 50, { from: oracle });
    assert.isTrue(await registry.isRegistered(seller));

    await registry.setOracle(oracle, false, { from: owner });
    await expectRevert(
      registry.updateTrustScore(seller, 80, { from: oracle }),
      "not an authorised oracle"
    );
  });

  it("blocks a non-owner from managing oracles", async () => {
    await expectRevert(
      registry.setOracle(stranger, true, { from: stranger }),
      "caller is not the owner"
    );
  });

  // --------------------------------------------------- transaction records
  it("records a transaction and updates the counters", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const orderRef = web3.utils.keccak256("ORDER-1001");

    const receipt = await registry.recordTransaction(
      seller,
      buyer,
      orderRef,
      web3.utils.toWei("0.01", "ether"),
      true,
      { from: owner }
    );

    const log = receipt.logs.find((l) => l.event === "TransactionRecorded");
    assert.isOk(log);
    assert.equal(log.args.successful, true);

    const s = await registry.getSeller(seller);
    assert.equal(s.successfulTransactions.toString(), "1");
    assert.equal(s.cancelledTransactions.toString(), "0");
  });

  it("counts an unsuccessful transaction as cancelled", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    await registry.recordTransaction(
      seller, buyer, web3.utils.keccak256("ORDER-X"), 100, false, { from: owner }
    );
    const s = await registry.getSeller(seller);
    assert.equal(s.cancelledTransactions.toString(), "1");
  });

  it("prevents replaying the same order reference", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const orderRef = web3.utils.keccak256("ORDER-1001");
    await registry.recordTransaction(seller, buyer, orderRef, 100, true, { from: owner });
    await expectRevert(
      registry.recordTransaction(seller, buyer, orderRef, 100, true, { from: owner }),
      "transaction already recorded"
    );
  });

  it("rejects recording for an unregistered seller", async () => {
    await expectRevert(
      registry.recordTransaction(
        seller, buyer, web3.utils.keccak256("ORDER-9"), 100, true, { from: owner }
      ),
      "seller not registered"
    );
  });

  // -------------------------------------------------------- trust updates
  it("updates the trust score and reports the previous value", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const receipt = await registry.updateTrustScore(seller, 87, { from: owner });

    const log = receipt.logs.find((l) => l.event === "TrustScoreUpdated");
    assert.equal(log.args.previousScore.toString(), "50");
    assert.equal(log.args.newScore.toString(), "87");
    assert.equal((await registry.getTrustScore(seller)).toString(), "87");
  });

  it("rejects a score above 100", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    await expectRevert(
      registry.updateTrustScore(seller, 255, { from: owner }),
      "score out of range"
    );
  });

  // ------------------------------------------------------------- disputes
  it("records a dispute and increments the counter only on open", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const orderRef = web3.utils.keccak256("ORDER-D1");

    await registry.recordDispute(seller, orderRef, 0, { from: owner }); // opened
    let s = await registry.getSeller(seller);
    assert.equal(s.disputes.toString(), "1");

    await registry.recordDispute(seller, orderRef, 1, { from: owner }); // resolved
    s = await registry.getSeller(seller);
    assert.equal(s.disputes.toString(), "1", "resolution must not double count");
  });

  it("rejects an invalid dispute outcome code", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    await expectRevert(
      registry.recordDispute(seller, web3.utils.keccak256("O"), 9, { from: owner }),
      "invalid outcome code"
    );
  });

  // ---------------------------------------------------------- fraud events
  it("records a fraud event in basis points", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const receipt = await registry.recordFraudEvent(
      seller, web3.utils.keccak256("ORDER-F1"), 9123, { from: owner }
    );
    const log = receipt.logs.find((l) => l.event === "FraudEventRecorded");
    assert.equal(log.args.fraudProbabilityBps.toString(), "9123");

    const s = await registry.getSeller(seller);
    assert.equal(s.fraudEvents.toString(), "1");
  });

  it("rejects a probability above 10000 bps", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    await expectRevert(
      registry.recordFraudEvent(seller, web3.utils.keccak256("O"), 10001, { from: owner }),
      "probability out of range"
    );
  });

  // --------------------------------------------------- replay protection
  // A compromised or buggy oracle must not be able to inflate a seller's
  // counters by resubmitting the same order reference.
  it("rejects a replayed dispute record for the same order and outcome", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const ref = web3.utils.keccak256("dispute-replay");

    await registry.recordDispute(seller, ref, 0, { from: owner });
    const after = await registry.getSeller(seller);

    await expectRevert(
      registry.recordDispute(seller, ref, 0, { from: owner }),
      "dispute outcome already recorded"
    );

    const unchanged = await registry.getSeller(seller);
    assert.equal(unchanged.disputes.toString(), after.disputes.toString());
  });

  it("still allows a later outcome for the same dispute", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const ref = web3.utils.keccak256("dispute-lifecycle");
    await registry.recordDispute(seller, ref, 0, { from: owner }); // opened
    await registry.recordDispute(seller, ref, 1, { from: owner }); // refunded
    const s = await registry.getSeller(seller);
    assert.equal(s.disputes.toString(), "1", "only the opening increments the counter");
  });

  it("rejects a replayed fraud event for the same order", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    const ref = web3.utils.keccak256("fraud-replay");

    await registry.recordFraudEvent(seller, ref, 2500, { from: owner });
    await expectRevert(
      registry.recordFraudEvent(seller, ref, 2500, { from: owner }),
      "fraud event already recorded"
    );

    const s = await registry.getSeller(seller);
    assert.equal(s.fraudEvents.toString(), "1");
  });

  it("rejects a fraud event with an empty order reference", async () => {
    await registry.registerSeller(seller, profileHash, 50, { from: owner });
    await expectRevert(
      registry.recordFraudEvent(seller, "0x" + "00".repeat(32), 100, { from: owner }),
      "invalid order reference"
    );
  });

  // ------------------------------------------------------------- ownership
  it("transfers ownership", async () => {
    await registry.transferOwnership(oracle, { from: owner });
    assert.equal(await registry.owner(), oracle);
    assert.isTrue(await registry.oracles(oracle));
  });

  it("reverts getTrustScore for an unknown seller", async () => {
    await expectRevert(registry.getTrustScore(stranger), "seller not registered");
  });
});
