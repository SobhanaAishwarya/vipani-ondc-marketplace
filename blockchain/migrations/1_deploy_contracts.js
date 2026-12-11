/**
 * Deploys TrustRegistry, then MarketplaceEscrow wired to it, then authorises
 * the escrow's arbiter and the backend oracle.
 *
 * After migrating, the ABI + address land in blockchain/build/contracts/*.json,
 * which is exactly where the Python backend reads them from
 * (see backend/app/blockchain/client.py) - no address is ever hard-coded.
 */
const fs = require("fs");
const path = require("path");

const TrustRegistry = artifacts.require("TrustRegistry");
const MarketplaceEscrow = artifacts.require("MarketplaceEscrow");

module.exports = async function (deployer, network, accounts) {
  const deployerAccount = accounts[0];

  // Fail fast on a malformed BACKEND_SIGNER_ADDRESS. Discovering this after
  // two contracts are already paid for on a public testnet is needlessly
  // expensive, and the resulting revert message is unhelpful.
  const declaredSigner = (process.env.BACKEND_SIGNER_ADDRESS || "").trim();
  if (declaredSigner && !/^0x[0-9a-fA-F]{40}$/.test(declaredSigner)) {
    throw new Error(
      "BACKEND_SIGNER_ADDRESS in .env is not a valid Ethereum address.\n" +
        "  Expected 0x followed by 40 hexadecimal characters.\n" +
        "  Leave it blank to use the deploying account as oracle and arbiter."
    );
  }

  await deployer.deploy(TrustRegistry, { from: deployerAccount });
  const registry = await TrustRegistry.deployed();

  await deployer.deploy(MarketplaceEscrow, registry.address, { from: deployerAccount });
  const escrow = await MarketplaceEscrow.deployed();

  // The backend signer acts as an oracle (writes trust data) and as an arbiter
  // (executes dispute outcomes). On a local chain this is accounts[0]; on
  // Sepolia set BACKEND_SIGNER_ADDRESS in .env to a separate account.
  const backendSigner = declaredSigner || deployerAccount;
  if (backendSigner.toLowerCase() !== deployerAccount.toLowerCase()) {
    console.log(`  authorising ${backendSigner} as oracle + arbiter...`);
    await registry.setOracle(backendSigner, true, { from: deployerAccount });
    await escrow.setArbiter(backendSigner, true, { from: deployerAccount });
  }

  const chainId = Number(await web3.eth.getChainId());
  const explorer = chainId === 11155111 ? "https://sepolia.etherscan.io/address/" : null;

  const summary = {
    network,
    chainId,
    deployedAt: new Date().toISOString(),
    deployer: deployerAccount,
    backendSigner,
    backendSignerIsDeployer: backendSigner.toLowerCase() === deployerAccount.toLowerCase(),
    contracts: {
      TrustRegistry: registry.address,
      MarketplaceEscrow: escrow.address,
    },
    ...(explorer
      ? {
          explorer: {
            TrustRegistry: explorer + registry.address,
            MarketplaceEscrow: explorer + escrow.address,
          },
        }
      : {}),
  };

  const buildDir = path.resolve(__dirname, "..", "build");
  fs.mkdirSync(buildDir, { recursive: true });
  // deployment.json is the "most recent deployment"; the per-network copy
  // survives a later migration to a different network, so a Sepolia record is
  // not silently overwritten the next time someone runs Ganache.
  fs.writeFileSync(path.join(buildDir, "deployment.json"), JSON.stringify(summary, null, 2));
  fs.writeFileSync(
    path.join(buildDir, `deployment-${network}.json`),
    JSON.stringify(summary, null, 2)
  );

  console.log("\n=== Deployment summary ===");
  console.log(JSON.stringify(summary, null, 2));
  console.log(`Written to blockchain/build/deployment.json and deployment-${network}.json`);
  if (explorer) {
    console.log("\nVerify on Etherscan:");
    console.log(`  TrustRegistry     ${summary.explorer.TrustRegistry}`);
    console.log(`  MarketplaceEscrow ${summary.explorer.MarketplaceEscrow}`);
  }
  console.log(
    "\nThe backend reads these addresses from build/contracts/*.json automatically.\n" +
      "No address needs to be copied into .env.\n"
  );
};
