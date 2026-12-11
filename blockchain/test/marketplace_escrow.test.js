/**
 * MarketplaceEscrow contract tests: happy path, dispute outcomes, access
 * control, double-spend/double-refund protection and reentrancy.
 */
const TrustRegistry = artifacts.require("TrustRegistry");
const MarketplaceEscrow = artifacts.require("MarketplaceEscrow");
const ReentrancyAttacker = artifacts.require("ReentrancyAttacker");
const GasBurner = artifacts.require("GasBurner");
const { expectRevert } = require("./helpers");

const ZERO = "0x0000000000000000000000000000000000000000";

contract("MarketplaceEscrow", (accounts) => {
  const [owner, buyer, seller, arbiter, stranger] = accounts;
  const AMOUNT = web3.utils.toWei("0.05", "ether");

  let registry;
  let escrow;
  let orderRef;

  beforeEach(async () => {
    registry = await TrustRegistry.new({ from: owner });
    escrow = await MarketplaceEscrow.new(registry.address, { from: owner });
    orderRef = web3.utils.keccak256(`ORDER-${Date.now()}-${Math.random()}`);
  });

  const createOrder = () =>
    escrow.createOrder(seller, orderRef, { from: buyer, value: AMOUNT });

  // ------------------------------------------------------------ deployment
  it("wires the trust registry and sets the owner as arbiter", async () => {
    assert.equal(await escrow.owner(), owner);
    assert.equal(await escrow.trustRegistry(), registry.address);
    assert.isTrue(await escrow.arbiters(owner));
  });

  // ------------------------------------------------------------- funding
  it("creates a funded escrow order and locks the ether", async () => {
    const receipt = await createOrder();
    const log = receipt.logs.find((l) => l.event === "OrderCreated");

    assert.isOk(log);
    assert.equal(log.args.buyer, buyer);
    assert.equal(log.args.seller, seller);
    assert.equal(log.args.amount.toString(), AMOUNT);
    assert.equal(log.args.orderId.toString(), "1");

    const balance = await web3.eth.getBalance(escrow.address);
    assert.equal(balance, AMOUNT, "contract must hold the funds");
    assert.equal((await escrow.totalLocked()).toString(), AMOUNT);
    assert.equal((await escrow.getStatus(1)).toString(), "1"); // Funded
  });

  it("rejects a zero-value order", async () => {
    await expectRevert(
      escrow.createOrder(seller, orderRef, { from: buyer, value: 0 }),
      "amount must be greater than zero"
    );
  });

  it("rejects an invalid seller address", async () => {
    await expectRevert(
      escrow.createOrder(ZERO, orderRef, { from: buyer, value: AMOUNT }),
      "invalid seller address"
    );
  });

  it("rejects buying from yourself", async () => {
    await expectRevert(
      escrow.createOrder(buyer, orderRef, { from: buyer, value: AMOUNT }),
      "buyer and seller must differ"
    );
  });

  it("rejects an empty order reference", async () => {
    await expectRevert(
      escrow.createOrder(seller, web3.utils.padRight("0x0", 64), {
        from: buyer,
        value: AMOUNT,
      }),
      "invalid order reference"
    );
  });

  it("rejects stray ether sent directly to the contract", async () => {
    // A plain value transfer hits receive(), which reverts. web3 does not
    // decode the reason string for a raw eth_sendTransaction, so assert that
    // the transfer failed and that the contract balance stayed at zero.
    await expectRevert(
      web3.eth.sendTransaction({ from: buyer, to: escrow.address, value: AMOUNT })
    );
    assert.equal(
      await web3.eth.getBalance(escrow.address),
      "0",
      "no ether may enter the contract outside createOrder"
    );
  });

  // ------------------------------------------------------- happy path
  it("releases funds to the seller when the buyer confirms delivery", async () => {
    await createOrder();
    const before = web3.utils.toBN(await web3.eth.getBalance(seller));

    const receipt = await escrow.confirmDelivery(1, { from: buyer });
    assert.isOk(receipt.logs.find((l) => l.event === "FundsReleased"));

    const after = web3.utils.toBN(await web3.eth.getBalance(seller));
    assert.equal(after.sub(before).toString(), AMOUNT);
    assert.equal((await escrow.getStatus(1)).toString(), "2"); // Completed
    assert.equal((await escrow.totalLocked()).toString(), "0");
  });

  it("blocks anyone except the buyer from confirming delivery", async () => {
    await createOrder();
    await expectRevert(
      escrow.confirmDelivery(1, { from: seller }),
      "only the buyer can confirm"
    );
  });

  it("prevents double release (second confirmDelivery reverts)", async () => {
    await createOrder();
    await escrow.confirmDelivery(1, { from: buyer });
    await expectRevert(
      escrow.confirmDelivery(1, { from: buyer }),
      "not in a funded state"
    );
  });

  it("reverts for an order that does not exist", async () => {
    await expectRevert(escrow.confirmDelivery(999, { from: buyer }), "does not exist");
  });

  // ------------------------------------------------------- cancellation
  it("lets the seller cancel and refunds the buyer", async () => {
    await createOrder();
    const before = web3.utils.toBN(await web3.eth.getBalance(buyer));
    await escrow.cancelOrder(1, { from: seller });
    const after = web3.utils.toBN(await web3.eth.getBalance(buyer));

    assert.equal(after.sub(before).toString(), AMOUNT);
    assert.equal((await escrow.getStatus(1)).toString(), "5"); // Cancelled
  });

  it("blocks a stranger from cancelling", async () => {
    await createOrder();
    await expectRevert(escrow.cancelOrder(1, { from: stranger }), "not permitted to cancel");
  });

  it("prevents double refund via cancel", async () => {
    await createOrder();
    await escrow.cancelOrder(1, { from: seller });
    await expectRevert(escrow.cancelOrder(1, { from: seller }), "not cancellable");
  });

  // ------------------------------------------------------------ disputes
  it("locks the funds when the buyer raises a dispute", async () => {
    await createOrder();
    const evidenceHash = web3.utils.keccak256("item never arrived");
    const receipt = await escrow.raiseDispute(1, evidenceHash, { from: buyer });

    const log = receipt.logs.find((l) => l.event === "DisputeRaised");
    assert.equal(log.args.evidenceHash, evidenceHash);
    assert.equal((await escrow.getStatus(1)).toString(), "4"); // Disputed
    assert.equal(await web3.eth.getBalance(escrow.address), AMOUNT);
  });

  it("blocks the seller from raising a dispute", async () => {
    await createOrder();
    await expectRevert(
      escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: seller }),
      "only the buyer can dispute"
    );
  });

  it("blocks confirmDelivery once disputed", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });
    await expectRevert(
      escrow.confirmDelivery(1, { from: buyer }),
      "not in a funded state"
    );
  });

  it("refunds the buyer when the engine decides RefundBuyer", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });

    const before = web3.utils.toBN(await web3.eth.getBalance(buyer));
    const receipt = await escrow.resolveDispute(1, 0, 0, { from: owner });
    const after = web3.utils.toBN(await web3.eth.getBalance(buyer));

    assert.equal(after.sub(before).toString(), AMOUNT);
    assert.equal((await escrow.getStatus(1)).toString(), "3"); // Refunded
    const log = receipt.logs.find((l) => l.event === "DisputeResolved");
    assert.equal(log.args.buyerAmount.toString(), AMOUNT);
    assert.equal(log.args.sellerAmount.toString(), "0");
  });

  it("releases to the seller when the engine decides ReleaseSeller", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });

    const before = web3.utils.toBN(await web3.eth.getBalance(seller));
    await escrow.resolveDispute(1, 1, 0, { from: owner });
    const after = web3.utils.toBN(await web3.eth.getBalance(seller));

    assert.equal(after.sub(before).toString(), AMOUNT);
    assert.equal((await escrow.getStatus(1)).toString(), "2"); // Completed
  });

  it("splits the funds on a partial refund", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });

    const buyerBefore = web3.utils.toBN(await web3.eth.getBalance(buyer));
    const sellerBefore = web3.utils.toBN(await web3.eth.getBalance(seller));

    await escrow.resolveDispute(1, 2, 4000, { from: owner }); // 40% to buyer

    const buyerAfter = web3.utils.toBN(await web3.eth.getBalance(buyer));
    const sellerAfter = web3.utils.toBN(await web3.eth.getBalance(seller));
    const total = web3.utils.toBN(AMOUNT);

    assert.equal(
      buyerAfter.sub(buyerBefore).toString(),
      total.muln(4000).divn(10000).toString()
    );
    assert.equal(
      sellerAfter.sub(sellerBefore).toString(),
      total.sub(total.muln(4000).divn(10000)).toString()
    );
  });

  it("rejects an invalid partial-refund split", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });
    await expectRevert(escrow.resolveDispute(1, 2, 0, { from: owner }), "invalid split");
    await expectRevert(escrow.resolveDispute(1, 2, 10000, { from: owner }), "invalid split");
  });

  it("blocks an unauthorised account from resolving a dispute", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });
    await expectRevert(
      escrow.resolveDispute(1, 1, 0, { from: stranger }),
      "caller is not an arbiter"
    );
    await expectRevert(
      escrow.resolveDispute(1, 0, 0, { from: buyer }),
      "caller is not an arbiter"
    );
  });

  it("prevents duplicate resolution of the same dispute", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });
    await escrow.resolveDispute(1, 0, 0, { from: owner });
    await expectRevert(
      escrow.resolveDispute(1, 1, 0, { from: owner }),
      "order is not disputed"
    );
  });

  it("cannot resolve an order that was never disputed", async () => {
    await createOrder();
    await expectRevert(
      escrow.resolveDispute(1, 0, 0, { from: owner }),
      "order is not disputed"
    );
  });

  it("lets the owner appoint an arbiter who can then resolve", async () => {
    await escrow.setArbiter(arbiter, true, { from: owner });
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("x"), { from: buyer });
    await escrow.resolveDispute(1, 1, 0, { from: arbiter });
    assert.equal((await escrow.getStatus(1)).toString(), "2");
  });

  it("blocks a non-owner from appointing arbiters", async () => {
    await expectRevert(
      escrow.setArbiter(stranger, true, { from: stranger }),
      "caller is not the owner"
    );
  });

  // ----------------------------------------------------------- reentrancy
  it("resists a reentrancy attack on confirmDelivery", async () => {
    const attacker = await ReentrancyAttacker.new(escrow.address, { from: stranger });

    // The attacker contract is the SELLER, so escrow pays it and its fallback
    // immediately calls back into confirmDelivery.
    await escrow.createOrder(attacker.address, orderRef, { from: buyer, value: AMOUNT });
    await escrow.confirmDelivery(1, { from: buyer });

    // The order is terminal and the contract has not leaked more than the
    // single order amount.
    assert.equal((await escrow.getStatus(1)).toString(), "2");
    assert.equal(await web3.eth.getBalance(escrow.address), "0");
    assert.isTrue((await attacker.reentryFailed()) === true, "reentry should have failed");
  });

  // ------------------------------------------------------------ withdraw
  it("credits a pending withdrawal when a direct transfer fails", async () => {
    const attacker = await ReentrancyAttacker.new(escrow.address, { from: stranger });
    await attacker.setRejectPayments(true, { from: stranger });

    await escrow.createOrder(attacker.address, orderRef, { from: buyer, value: AMOUNT });
    await escrow.confirmDelivery(1, { from: buyer });

    assert.equal((await escrow.pendingWithdrawals(attacker.address)).toString(), AMOUNT);
    assert.equal(await web3.eth.getBalance(escrow.address), AMOUNT);
  });

  it("reverts withdraw when there is nothing to withdraw", async () => {
    await expectRevert(escrow.withdraw({ from: stranger }), "nothing to withdraw");
  });

  // ---------------------------------------------------------------- views
  it("returns full order details", async () => {
    await createOrder();
    const o = await escrow.getOrder(1);
    assert.equal(o.buyer, buyer);
    assert.equal(o.seller, seller);
    assert.equal(o.amount.toString(), AMOUNT);
    assert.equal(o.orderRef, orderRef);
  });

  // ------------------------------------------------- auto-release timeout
  // Before this existed, a seller who shipped goods had no way to ever be paid
  // if the buyer went silent: confirmDelivery is buyer-only and cancelOrder
  // refunds the buyer.
  const increaseTime = (seconds) =>
    new Promise((resolve, reject) => {
      web3.currentProvider.send(
        { jsonrpc: "2.0", method: "evm_increaseTime", params: [seconds], id: Date.now() },
        (err) => (err ? reject(err) : web3.currentProvider.send(
          { jsonrpc: "2.0", method: "evm_mine", params: [], id: Date.now() + 1 },
          (e2) => (e2 ? reject(e2) : resolve())
        ))
      );
    });

  it("refuses to auto-release before the window has elapsed", async () => {
    await createOrder();
    await expectRevert(
      escrow.releaseAfterTimeout(1, { from: seller }),
      "auto-release window has not elapsed"
    );
  });

  it("lets the seller claim a funded order once the window has elapsed", async () => {
    await createOrder();
    await increaseTime(15 * 24 * 60 * 60); // 15 days > the 14-day default

    const before = web3.utils.toBN(await web3.eth.getBalance(escrow.address));
    const receipt = await escrow.releaseAfterTimeout(1, { from: seller });
    const after = web3.utils.toBN(await web3.eth.getBalance(escrow.address));

    assert.isOk(receipt.logs.find((l) => l.event === "AutoReleased"));
    assert.equal(before.sub(after).toString(), AMOUNT, "the escrow paid the order out");
    assert.equal((await escrow.getStatus(1)).toString(), "2", "status should be Completed");
  });

  it("does not let a stranger claim an expired order", async () => {
    await createOrder();
    await increaseTime(15 * 24 * 60 * 60);
    await expectRevert(
      escrow.releaseAfterTimeout(1, { from: stranger }),
      "only the seller or an arbiter can claim"
    );
  });

  it("never auto-releases a disputed order", async () => {
    await createOrder();
    await escrow.raiseDispute(1, web3.utils.keccak256("evidence"), { from: buyer });
    await increaseTime(15 * 24 * 60 * 60);
    await expectRevert(
      escrow.releaseAfterTimeout(1, { from: seller }),
      "order is not in a funded state"
    );
  });

  it("bounds the auto-release delay and restricts who may change it", async () => {
    await expectRevert(escrow.setAutoReleaseDelay(60, { from: owner }), "delay out of range");
    await expectRevert(
      escrow.setAutoReleaseDelay(7 * 24 * 60 * 60, { from: stranger }),
      "caller is not the owner"
    );
    await escrow.setAutoReleaseDelay(7 * 24 * 60 * 60, { from: owner });
    assert.equal((await escrow.autoReleaseDelay()).toString(), String(7 * 24 * 60 * 60));
  });

  // --------------------------------------------------------- gas stipend
  it("credits a withdrawal instead of reverting when the payee burns gas", async () => {
    const burner = await GasBurner.new();
    const ref = web3.utils.keccak256(`GAS-${Date.now()}`);
    await escrow.createOrder(burner.address, ref, { from: buyer, value: AMOUNT });

    // The payout must SUCCEED overall, with the funds parked for collection.
    await escrow.confirmDelivery(1, { from: buyer });

    assert.equal((await escrow.getStatus(1)).toString(), "2", "order completed");
    assert.equal(
      (await escrow.pendingWithdrawals(burner.address)).toString(),
      AMOUNT,
      "the failed transfer fell through to the pull-over-push credit"
    );
  });
});
