/* ==========================================================================
   MetaMask integration.

   SECURITY MODEL
   --------------
   This file only ever talks to `window.ethereum`, the provider MetaMask
   injects. It requests the user's PUBLIC address and asks MetaMask to sign
   transactions. It never asks for, reads, transmits or stores a private key
   or a seed phrase - there is no code path here that could, because MetaMask
   does not expose them to a web page at all. The user approves every single
   transaction inside the MetaMask popup.

   The escrow payment is sent as a raw `eth_sendTransaction` whose calldata is
   prepared by the backend from the compiled contract ABI, so this page needs
   no web3/ethers bundle and stays a single dependency-free script.
   ========================================================================== */

const Wallet = (() => {
  let address = null;
  let chainId = null;
  const listeners = [];

  const hasMetaMask = () => typeof window.ethereum !== "undefined";

  function onChange(fn) { listeners.push(fn); }
  function emit() { listeners.forEach((fn) => fn({ address, chainId })); }

  async function request(method, params = []) {
    return window.ethereum.request({ method, params });
  }

  /** Silently pick up an already-authorised account (no popup). */
  async function restore() {
    if (!hasMetaMask()) return null;
    try {
      const accounts = await request("eth_accounts");
      if (accounts && accounts.length) {
        address = accounts[0];
        chainId = await request("eth_chainId");
        emit();
      }
    } catch { /* ignore - the user simply has not connected yet */ }
    return address;
  }

  /** Explicit connect - this is what opens the MetaMask popup. */
  let linked = false;

  async function connect() {
    linked = false;
    if (!hasMetaMask()) {
      throw new Error(
        "MetaMask was not detected. Install the MetaMask browser extension, " +
        "then reload this page."
      );
    }
    const accounts = await request("eth_requestAccounts");
    if (!accounts || !accounts.length) throw new Error("No account was authorised in MetaMask.");
    address = accounts[0];
    chainId = await request("eth_chainId");
    emit();

    // Bind the address to the signed-in account, PROVING control of it.
    // The server issues a one-time challenge; MetaMask signs it with the
    // wallet's private key (the key never leaves the wallet) and the server
    // recovers the signer. Without this step any account could claim any
    // address - including a seller's - and receive its on-chain trust updates.
    if (Session.isAuthed) {
      try {
        const challenge = await api("/api/auth/wallet/challenge", { method: "POST", body: {} });
        const signature = await request("personal_sign", [challenge.message, address]);
        const updated = await api("/api/auth/wallet", {
          method: "PUT",
          body: { wallet_address: address, signature },
        });
        // Keep the signed-in session in step with the server, so the rest of
        // the interface knows the wallet is linked without a page reload.
        Session.save(Session.token, { ...Session.user, ...updated }, Session.user?.seller_id);
        linked = true;
      } catch (err) {
        // A refused signature is a normal user choice, not a failure worth a
        // red toast: the wallet simply stays unlinked.
        if (err && (err.code === 4001 || /user rejected/i.test(err.message || ""))) {
          toast("Wallet not linked - the signature request was declined.", "");
        } else {
          toast(err.message, "error");
        }
      }
    }
    return address;
  }

  /** Ask MetaMask to switch networks, adding the network if it is unknown. */
  async function ensureChain(targetChainId, networkName) {
    if (!hasMetaMask()) return false;
    const target = "0x" + Number(targetChainId).toString(16);
    const current = await request("eth_chainId");
    if (current.toLowerCase() === target.toLowerCase()) return true;

    try {
      await request("wallet_switchEthereumChain", [{ chainId: target }]);
      chainId = target;
      emit();
      return true;
    } catch (err) {
      // 4902 = chain unknown to MetaMask. Offer to add the local dev chain.
      if (err.code === 4902 && Number(targetChainId) === 1337) {
        await request("wallet_addEthereumChain", [{
          chainId: target,
          chainName: "Ganache Local (ONDC demo)",
          rpcUrls: ["http://127.0.0.1:8545"],
          nativeCurrency: { name: "Ether", symbol: "ETH", decimals: 18 },
        }]);
        chainId = target;
        emit();
        return true;
      }
      throw new Error(
        `Please switch MetaMask to ${networkName} (chain id ${targetChainId}) and try again.`
      );
    }
  }

  /* ----------------------------------------------------------- ABI encoding
     Function selectors are NEVER hard-coded here. The backend derives them
     from the compiled contract ABI and ships them with the escrow handoff, so
     a Solidity signature change can never leave the browser calling a
     function that no longer exists. Argument encoding below is plain 32-byte
     padding, which needs no library.                                       */
  function padBytes32(value) {
    return String(value).replace(/^0x/, "").padStart(64, "0").slice(0, 64);
  }
  function padUint(value) {
    return BigInt(value).toString(16).padStart(64, "0");
  }
  function toHexWei(decimalWei) {
    return "0x" + BigInt(decimalWei).toString(16);
  }

  /**
   * Pay an approved order into the escrow contract.
   * `escrow` is the handoff object returned by POST /api/orders.
   */
  async function payEscrow(escrow) {
    if (!hasMetaMask()) throw new Error("MetaMask is not installed.");
    if (!address) await connect();
    await ensureChain(escrow.chain_id, escrow.network);

    if (!escrow.calldata) {
      throw new Error(
        "The server could not prepare the escrow transaction. " +
        "Check that the seller has linked a wallet and that the contracts are deployed."
      );
    }

    return request("eth_sendTransaction", [{
      from: address,
      to: escrow.escrow_address,
      value: toHexWei(escrow.amount_wei),
      data: escrow.calldata,
    }]);
  }

  /** selectors comes from the backend (GET /api/blockchain/status .selectors) */
  async function raiseDisputeOnChain(chain, escrowOrderId, evidenceHash) {
    if (!address) await connect();
    await ensureChain(chain.chain_id, chain.network);
    const data = chain.selectors.raiseDispute + padUint(escrowOrderId) + padBytes32(evidenceHash);
    return request("eth_sendTransaction", [{ from: address, to: chain.escrow_address, data }]);
  }

  async function confirmDeliveryOnChain(chain, escrowOrderId) {
    if (!address) await connect();
    await ensureChain(chain.chain_id, chain.network);
    const data = chain.selectors.confirmDelivery + padUint(escrowOrderId);
    return request("eth_sendTransaction", [{ from: address, to: chain.escrow_address, data }]);
  }

  /**
   * Wait until a transaction is mined and check it succeeded. MetaMask
   * returns the hash as soon as the transaction is BROADCAST; on a public
   * testnet it is not mined for ~12 s, and a later step that depends on it
   * (e.g. resolving a dispute that must already be open) would revert.
   */
  async function waitForReceipt(txHash, timeoutMs = 180000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const receipt = await request("eth_getTransactionReceipt", [txHash]);
      if (receipt) {
        if (receipt.status !== "0x1" && receipt.status !== 1) {
          throw new Error("The transaction was mined but reverted on chain.");
        }
        return receipt;
      }
      await new Promise((r) => setTimeout(r, 1500));
    }
    throw new Error("Timed out waiting for the transaction to be mined.");
  }

  /** Small wallet chip for the navbar. */
  function renderChip(selector) {
    const host = document.querySelector(selector);
    if (!host) return;

    const paint = () => {
      if (!hasMetaMask()) {
        // Nothing is shown at all. A shopper who has never heard of a wallet
        // should not meet an error about one on the way to a product page; the
        // prompt appears at checkout, where it means something.
        host.innerHTML = "";
        return;
      }
      host.innerHTML = address
        ? `<span class="wallet-pill hide-sm" title="${address}"><span class="pip"></span>${address.slice(0, 6)}…${address.slice(-4)}</span>`
        : `<button class="btn small secondary hide-sm" id="connect-wallet-chip">Connect wallet</button>`;
      const btn = host.querySelector("#connect-wallet-chip");
      if (btn) {
        btn.addEventListener("click", async () => {
          try { await connect(); toast("Wallet connected", "success"); }
          catch (err) { toast(err.message, "error"); }
        });
      }
    };

    onChange(paint);
    paint();
    restore().then(paint);

    if (hasMetaMask() && window.ethereum.on) {
      window.ethereum.on("accountsChanged", (accounts) => {
        address = accounts && accounts.length ? accounts[0] : null;
        emit();
      });
      window.ethereum.on("chainChanged", (id) => { chainId = id; emit(); });
    }
  }

  return {
    hasMetaMask, connect, restore, ensureChain, payEscrow,
    raiseDisputeOnChain, confirmDeliveryOnChain, waitForReceipt, renderChip, onChange,
    get linked() { return linked; },
    get address() { return address; },
    get chainId() { return chainId; },
  };
})();
