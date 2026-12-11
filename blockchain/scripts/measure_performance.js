/**
 * KPI 4 - "Blockchain transaction processing under 30 seconds".
 *
 * Measures real wall-clock time from transaction submission to mined receipt
 * for every contract write the marketplace performs. Nothing here is estimated:
 * each number comes from Date.now() around an actual on-chain call.
 *
 * Usage:
 *   npx truffle exec scripts/measure_performance.js --network development
 *   npx truffle exec scripts/measure_performance.js --network sepolia
 *
 * Writes blockchain/build/performance.json, which docs/kpi-results.md quotes.
 */
const fs = require("fs");
const path = require("path");

const TrustRegistry = artifacts.require("TrustRegistry");
const MarketplaceEscrow = artifacts.require("MarketplaceEscrow");

module.exports = async function (callback) {
  try {
    const accounts = await web3.eth.getAccounts();
    const [owner, buyer, seller] = accounts;
    const argvNetwork = (() => {
      const i = process.argv.indexOf("--network");
      return i !== -1 ? process.argv[i + 1] : null;
    })();
    const networkName =
      argvNetwork ||
      (typeof config !== "undefined" && config.network) ||
      process.env.NETWORK ||
      "development";
    const chainId = await web3.eth.getChainId();

    const registry = await TrustRegistry.deployed();
    const escrow = await MarketplaceEscrow.deployed();

    const samples = [];

    async function timed(label, fn) {
      const start = Date.now();
      const receipt = await fn();
      const elapsed = (Date.now() - start) / 1000;
      const txHash = receipt.tx || receipt.transactionHash;
      const gasUsed = receipt.receipt ? receipt.receipt.gasUsed : receipt.gasUsed;
      const blockNumber = receipt.receipt ? receipt.receipt.blockNumber : receipt.blockNumber;
      samples.push({
        operation: label,
        seconds: Number(elapsed.toFixed(3)),
        txHash,
        blockNumber,
        gasUsed,
        underThirtySeconds: elapsed < 30,
      });
      console.log(
        `${label.padEnd(28)} ${String(elapsed.toFixed(3)).padStart(8)} s   ` +
          `gas=${String(gasUsed).padStart(7)}  ${txHash}`
      );
      return receipt;
    }

    const unique = Date.now();
    const sellerRef = web3.utils.keccak256(`perf-seller-${unique}`);

    console.log(`\nMeasuring on network "${networkName}" (chainId ${chainId})`);
    console.log("-".repeat(96));

    const alreadyRegistered = await registry.isRegistered(seller);
    if (!alreadyRegistered) {
      await timed("registerSeller", () =>
        registry.registerSeller(seller, sellerRef, 50, { from: owner })
      );
    }

    await timed("recordTransaction", () =>
      registry.recordTransaction(
        seller,
        buyer,
        web3.utils.keccak256(`perf-order-${unique}`),
        web3.utils.toWei("0.001", "ether"),
        true,
        { from: owner }
      )
    );

    await timed("updateTrustScore", () =>
      registry.updateTrustScore(seller, 77, { from: owner })
    );

    await timed("recordFraudEvent", () =>
      registry.recordFraudEvent(
        seller, web3.utils.keccak256(`perf-fraud-${unique}`), 1500, { from: owner }
      )
    );

    const createReceipt = await timed("escrow.createOrder", () =>
      escrow.createOrder(seller, web3.utils.keccak256(`perf-escrow-${unique}`), {
        from: buyer,
        value: web3.utils.toWei("0.001", "ether"),
      })
    );
    const escrowOrderId = createReceipt.logs.find((l) => l.event === "OrderCreated")
      .args.orderId;

    await timed("escrow.raiseDispute", () =>
      escrow.raiseDispute(escrowOrderId, web3.utils.keccak256("perf-evidence"), {
        from: buyer,
      })
    );

    await timed("escrow.resolveDispute", () =>
      escrow.resolveDispute(escrowOrderId, 1, 0, { from: owner })
    );

    await timed("recordDispute", () =>
      registry.recordDispute(
        seller, web3.utils.keccak256(`perf-order-${unique}`), 2, { from: owner }
      )
    );

    const times = samples.map((s) => s.seconds);
    const summary = {
      network: networkName,
      chainId: Number(chainId),
      measuredAt: new Date().toISOString(),
      contracts: {
        TrustRegistry: registry.address,
        MarketplaceEscrow: escrow.address,
      },
      sampleCount: samples.length,
      minSeconds: Number(Math.min(...times).toFixed(3)),
      maxSeconds: Number(Math.max(...times).toFixed(3)),
      meanSeconds: Number((times.reduce((a, b) => a + b, 0) / times.length).toFixed(3)),
      kpiThresholdSeconds: 30,
      allUnderThreshold: samples.every((s) => s.underThirtySeconds),
      samples,
    };

    console.log("-".repeat(96));
    console.log(
      `min ${summary.minSeconds}s  mean ${summary.meanSeconds}s  max ${summary.maxSeconds}s  ` +
        `| all under 30 s: ${summary.allUnderThreshold}`
    );

    const outPath = path.resolve(__dirname, "..", "build", `performance-${networkName}.json`);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, JSON.stringify(summary, null, 2));
    // also write the generic name the docs read
    fs.writeFileSync(
      path.resolve(__dirname, "..", "build", "performance.json"),
      JSON.stringify(summary, null, 2)
    );
    console.log(`\nWritten to blockchain/build/performance-${networkName}.json\n`);

    callback();
  } catch (error) {
    callback(error);
  }
};
