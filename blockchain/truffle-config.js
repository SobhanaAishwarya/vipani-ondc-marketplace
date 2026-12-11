/**
 * Truffle configuration for the Blockchain-AI Enhanced ONDC project.
 *
 * Two networks are configured:
 *
 *   development / ganache - a local chain (no credentials needed). Use this for
 *                           everyday development, `truffle test` and the
 *                           offline demo.
 *   sepolia               - the public Ethereum Sepolia testnet. Requires a
 *                           funded test account and an RPC endpoint, both
 *                           supplied through .env.
 *
 * NOTHING SECRET IS STORED IN THIS FILE. The private key / mnemonic and the RPC
 * URL are read from environment variables at runtime, and this file never
 * prints them. See `.env.example`.
 */

const fs = require("fs");
const path = require("path");

require("dotenv").config({ path: path.resolve(__dirname, "..", ".env") });

const HDWalletProvider = require("@truffle/hdwallet-provider");

const SEPOLIA_RPC_URL = (process.env.SEPOLIA_RPC_URL || "").trim();
const DEPLOYER_MNEMONIC = (process.env.DEPLOYER_MNEMONIC || "").trim();
const DEPLOYER_PRIVATE_KEY = (process.env.DEPLOYER_PRIVATE_KEY || "").trim();

/**
 * Validate the private key's SHAPE without ever printing it.
 * A malformed key otherwise surfaces deep inside HDWalletProvider as an
 * unreadable error, which is a miserable thing to debug on a deadline.
 */
function validatePrivateKey(key) {
  const bare = key.replace(/^0x/, "");
  if (!/^[0-9a-fA-F]{64}$/.test(bare)) {
    throw new Error(
      "DEPLOYER_PRIVATE_KEY is not a valid Ethereum private key.\n" +
        "  Expected 64 hexadecimal characters (optionally prefixed with 0x).\n" +
        `  Got a value ${bare.length} characters long.\n` +
        "  In MetaMask: Account menu -> Account details -> Show private key.\n" +
        "  (The key itself is never printed by this project.)"
    );
  }
  return bare;
}

/**
 * Memoised provider.
 *
 * Truffle invokes `provider` as a function on every network access. Creating a
 * fresh HDWalletProvider each time opens a new set of HTTP keep-alive sockets,
 * which is the usual reason `truffle migrate` appears to succeed and then hangs
 * forever instead of exiting. Building it once and reusing it avoids that.
 */
let cachedProvider = null;

function sepoliaProvider() {
  if (cachedProvider) return cachedProvider;

  if (!SEPOLIA_RPC_URL) {
    throw new Error(
      "SEPOLIA_RPC_URL is not set.\n" +
        "  Copy .env.example to .env and add your Sepolia RPC endpoint before\n" +
        "  running `truffle migrate --network sepolia`."
    );
  }
  if (!/^https?:\/\//i.test(SEPOLIA_RPC_URL)) {
    throw new Error(
      "SEPOLIA_RPC_URL must start with http:// or https://\n" +
        "  Example: https://sepolia.infura.io/v3/YOUR_PROJECT_ID"
    );
  }

  if (DEPLOYER_PRIVATE_KEY) {
    cachedProvider = new HDWalletProvider({
      privateKeys: [validatePrivateKey(DEPLOYER_PRIVATE_KEY)],
      providerOrUrl: SEPOLIA_RPC_URL,
      // Free RPC tiers rate-limit aggressively. Polling every 15s instead of
      // the 4s default keeps a long migration well inside the quota.
      pollingInterval: 15000,
    });
    return cachedProvider;
  }

  if (DEPLOYER_MNEMONIC) {
    if (DEPLOYER_MNEMONIC.split(/\s+/).length < 12) {
      throw new Error(
        "DEPLOYER_MNEMONIC does not look like a seed phrase (expected 12 or 24 words)."
      );
    }
    cachedProvider = new HDWalletProvider({
      mnemonic: { phrase: DEPLOYER_MNEMONIC },
      providerOrUrl: SEPOLIA_RPC_URL,
      addressIndex: 0,
      numberOfAddresses: 1,
      pollingInterval: 15000,
    });
    return cachedProvider;
  }

  throw new Error(
    "No deployment credentials found.\n" +
      "  Set DEPLOYER_PRIVATE_KEY (preferred) or DEPLOYER_MNEMONIC in .env.\n" +
      "  Use a FRESH test account that has never held real funds."
  );
}

/**
 * Prefer the locally installed solc (node_modules/solc) so that `truffle
 * compile` works with no outbound access to solc-bin. Falls back to the plain
 * version string, which makes Truffle download the compiler as usual.
 */
function resolveSolc() {
  if (process.env.SOLC_VERSION) return process.env.SOLC_VERSION;
  try {
    const soljson = require.resolve("solc/soljson.js");
    if (fs.existsSync(soljson)) return soljson;
  } catch (e) {
    /* fall through to the downloadable version */
  }
  return "0.8.19";
}

const LOCAL_NETWORK = {
  host: process.env.GANACHE_HOST || "127.0.0.1",
  port: Number(process.env.GANACHE_PORT || 8545),
  network_id: "*",
  gas: 6721975,
  gasPrice: 20000000000,
};

module.exports = {
  contracts_directory: "./contracts",
  contracts_build_directory: "./build/contracts",
  migrations_directory: "./migrations",
  test_directory: "./test",

  networks: {
    // ------------------------------------------------ LOCAL DEVELOPMENT
    development: LOCAL_NETWORK,
    ganache: LOCAL_NETWORK, // alias, so `--network ganache` also works

    // --------------------------------------------- ETHEREUM TESTNET
    sepolia: {
      provider: sepoliaProvider,
      network_id: 11155111,
      chain_id: 11155111,
      // NO HARD GAS CAP. A fixed ceiling here was wrong twice over: it was a
      // guess that had never been checked against real Sepolia, and when a
      // guess is too low the transaction does not just fail - it burns the
      // ENTIRE cap before failing, because an out-of-gas transaction still
      // pays for everything it consumed. Letting the node estimate costs one
      // free eth_estimateGas call and pays only for gas actually used.
      // Override only if an estimate is rejected: SEPOLIA_GAS_LIMIT=8000000
      // An explicit CEILING, not a budget. Gas you do not use is not charged,
      // so a high limit is free; running out charges the whole limit, so a low
      // one is expensive. The measured costs here are 9.47M and 12.07M for the
      // two deployments and under 1M for every method call, so 15M covers
      // everything with room to spare and is well under Sepolia's ~200M block
      // limit.
      //
      // Why not let Truffle estimate? It does estimate, then multiplies by
      // only 1.25. On a public network the estimate is computed against the
      // latest mined state while the transaction executes against a later one,
      // and that margin is not always enough: updateTrustScore estimated at
      // 35,244, got a 44,055 limit, and ran out of gas twice. `gasMultiplier`
      // is not honoured per-network in Truffle 5.11.5, so the ceiling is set
      // here directly.
      gas: Number(process.env.SEPOLIA_GAS_LIMIT || 15000000),
      // Let the node quote the gas price rather than hard-coding one that goes
      // stale. Override with SEPOLIA_GAS_PRICE_GWEI if a transaction is stuck.
      ...(process.env.SEPOLIA_GAS_PRICE_GWEI
        ? { gasPrice: Number(process.env.SEPOLIA_GAS_PRICE_GWEI) * 1e9 }
        : {}),
      confirmations: 1, // wait for 1 block before treating a deploy as final
      timeoutBlocks: 200, // give a slow transaction 200 blocks before failing
      skipDryRun: true, // a dry run against a public testnet wastes time
      networkCheckTimeout: 120000,
      deploymentPollingInterval: 10000,
      disableConfirmationListener: true, // avoids the post-migrate hang
    },
  },

  mocha: {
    // A Sepolia block is ~12s; a test that sends several transactions needs
    // far longer than Mocha's 2s default.
    timeout: 600000,
  },

  compilers: {
    solc: {
      // By default Truffle downloads solc 0.8.19 from solc-bin. If the machine
      // is offline or behind a proxy that blocks binaries.soliditylang.org, the
      // solc compiler installed locally from npm (devDependency "solc@0.8.19")
      // is used instead - same compiler, fetched through npm.
      version: resolveSolc(),
      settings: {
        optimizer: { enabled: true, runs: 200 },
        evmVersion: "paris",
      },
    },
  },

  db: { enabled: false },
};
