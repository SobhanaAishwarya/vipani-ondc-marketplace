/* ==========================================================================
   Vipani — shared frontend runtime
   --------------------------------------------------------------------------
   API client, session, cart, and the component layer every page is built from.
   No framework and no build step: plain ES5-compatible modules loaded as
   classic scripts, so the whole interface runs from a static folder.
   ========================================================================== */

const API_BASE = "";                 // same origin as the FastAPI server
const TOKEN_KEY = "vipani_token";
const USER_KEY = "vipani_user";
const CART_KEY = "vipani_cart";

const BRAND = {
  name: "Vipani",
  tagline: "Shop the open network",
};

/* ------------------------------------------------------------------ session
   The JWT is kept in sessionStorage rather than localStorage so that it is
   discarded when the tab closes, which limits the window in which a stolen
   token is useful. It is never written into a cookie, so there is no CSRF
   surface for the API.                                                      */
const Session = {
  get token() {
    try { return sessionStorage.getItem(TOKEN_KEY); } catch { return null; }
  },
  get user() {
    try { return JSON.parse(sessionStorage.getItem(USER_KEY) || "null"); } catch { return null; }
  },
  save(token, user, sellerId) {
    try {
      sessionStorage.setItem(TOKEN_KEY, token);
      sessionStorage.setItem(USER_KEY, JSON.stringify({ ...user, seller_id: sellerId ?? null }));
    } catch { /* private browsing - the session simply will not persist */ }
  },
  clear() {
    try { sessionStorage.removeItem(TOKEN_KEY); sessionStorage.removeItem(USER_KEY); } catch {}
  },
  get isAuthed() { return Boolean(this.token && this.user); },
  get role() { return this.user?.role || null; },
};

/* ---------------------------------------------------------------- API client */
async function api(path, { method = "GET", body = null, auth = true } = {}) {
  const headers = { "Content-Type": "application/json" };
  if (auth && Session.token) headers.Authorization = `Bearer ${Session.token}`;

  let response;
  try {
    response = await fetch(API_BASE + path, {
      method,
      headers,
      body: body === null ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new Error("Cannot reach the server. Is the backend running on port 8000?");
  }

  if (response.status === 401 && auth) {
    Session.clear();
    if (!location.pathname.includes("login")) location.href = "/login.html";
    throw new Error("Your session expired. Please sign in again.");
  }

  const text = await response.text();
  const data = text ? safeJson(text) : null;

  if (!response.ok) {
    throw new Error(describeError(data) || `Request failed (HTTP ${response.status})`);
  }
  return data;
}

function safeJson(text) {
  try { return JSON.parse(text); } catch { return text; }
}

function describeError(data) {
  if (!data) return null;
  if (typeof data === "string") return data;
  const detail = data.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail.map((d) => `${(d.loc || []).slice(-1)[0] || "field"}: ${d.msg}`).join("; ");
  }
  return null;
}

/* ------------------------------------------------------------------ helpers */
const fmt = {
  /**
   * Money is always printed in the currency the figure is actually in.
   * Catalogue prices imported from a dataset are that dataset's own currency
   * (GBP for the UK retailer, BRL for the Brazilian marketplace) and are not
   * converted, because converting them would need historical exchange rates
   * this project does not have. Printing them behind a rupee sign would state
   * something the source never said.
   */
  money(value, currency = "INR") {
    if (value === null || value === undefined) return "—";
    const code = currency || "INR";
    const symbol = { INR: "₹", GBP: "£", BRL: "R$", USD: "$", EUR: "€" }[code];
    const n = Number(value);
    // Whole amounts read better without trailing zeros; anything with a
    // fractional part always shows both digits, so R$49.9 never appears.
    const amount = n.toLocaleString("en-IN", {
      minimumFractionDigits: Number.isInteger(n) ? 0 : 2,
      maximumFractionDigits: 2,
    });
    return symbol ? symbol + amount : `${amount} ${code}`;
  },
  number(value, digits = 0) {
    if (value === null || value === undefined) return "—";
    return Number(value).toLocaleString("en-IN", {
      minimumFractionDigits: digits, maximumFractionDigits: digits,
    });
  },
  /** Short counts for chips and pills. Indian digit grouping abbreviates to
   *  "T"/"L"/"Cr", which reads as "trillion" to most people, so compact counts
   *  use the K/M form everyone recognises while money keeps Indian grouping. */
  compact(value) {
    if (value === null || value === undefined) return "—";
    const n = Number(value);
    if (Math.abs(n) < 1000) return String(Math.round(n));
    return n.toLocaleString("en-US", { notation: "compact", maximumFractionDigits: 1 });
  },
  /** Gas, block heights and byte counts: grouped the way engineers read them,
   *  not in lakhs. */
  tech(value) {
    if (value === null || value === undefined) return "—";
    return Number(value).toLocaleString("en-US");
  },
  percent(value, digits = 1) {
    if (value === null || value === undefined) return "—";
    return (Number(value) * 100).toFixed(digits) + "%";
  },
  date(value) {
    if (!value) return "—";
    const d = new Date(value);
    return isNaN(d) ? "—" : d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  },
  dateTime(value) {
    if (!value) return "—";
    const d = new Date(value);
    return isNaN(d) ? "—" : d.toLocaleString("en-IN", {
      day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    });
  },
  relative(value) {
    if (!value) return "—";
    const d = new Date(value);
    if (isNaN(d)) return "—";
    const seconds = (Date.now() - d.getTime()) / 1000;
    const steps = [[60, "second"], [3600, "minute"], [86400, "hour"], [604800, "day"]];
    for (let i = 0; i < steps.length; i++) {
      if (seconds < steps[i][0]) {
        const divisor = i === 0 ? 1 : steps[i - 1][0];
        const n = Math.round(seconds / divisor);
        return n <= 1 ? "just now" : `${n} ${steps[i][1]}s ago`;
      }
    }
    return fmt.date(value);
  },
  shortHash(hash, head = 10, tail = 8) {
    if (!hash) return "—";
    return hash.length <= head + tail ? hash : `${hash.slice(0, head)}…${hash.slice(-tail)}`;
  },
  seconds(value) {
    if (value === null || value === undefined) return "—";
    return Number(value) < 1 ? `${(Number(value) * 1000).toFixed(0)} ms` : `${Number(value).toFixed(2)} s`;
  },
};

/** Escape untrusted text before it reaches innerHTML.
 *  Product names, business names and dispute evidence are all user-supplied,
 *  so every one of them goes through here - this is the XSS guard. */
function esc(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}

function $(selector, root = document) { return root.querySelector(selector); }
function $$(selector, root = document) { return Array.from(root.querySelectorAll(selector)); }

/* -------------------------------------------------------------------- icons */
const ICON = {
  search: '<svg width="17" height="17" viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="9" cy="9" r="6" stroke="currentColor" stroke-width="1.8"/><path d="m13.5 13.5 3.5 3.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
  cart: '<svg width="19" height="19" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M2 3h2.2l1.6 8.4a1.5 1.5 0 0 0 1.5 1.2h6.6a1.5 1.5 0 0 0 1.5-1.2L17 6H5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/><circle cx="8" cy="16.5" r="1.3" fill="currentColor"/><circle cx="14.5" cy="16.5" r="1.3" fill="currentColor"/></svg>',
  menu: '<svg width="19" height="19" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M3 6h14M3 10h14M3 14h14" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  close: '<svg width="17" height="17" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m5 5 10 10M15 5 5 15" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>',
  check: '<svg width="15" height="15" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m4 10.5 4 4 8-9" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  shield: '<svg width="15" height="15" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M10 2.5 16 5v5c0 3.4-2.4 6.4-6 7.5-3.6-1.1-6-4.1-6-7.5V5l6-2.5Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="m7.2 10 2 2 3.6-4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  box: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M3 7.5 12 3l9 4.5v9L12 21l-9-4.5v-9Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="m3 7.5 9 4.5 9-4.5M12 12v9" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>',
  spark: '<svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M12 3v4M12 17v4M3 12h4M17 12h4M5.6 5.6l2.8 2.8M15.6 15.6l2.8 2.8M18.4 5.6l-2.8 2.8M8.4 15.6l-2.8 2.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
  chevron: '<svg width="14" height="14" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="m7.5 4 5 6-5 6" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>',
};

/** The wordmark. A simple open lattice: four nodes, one network. */
const BRAND_MARK = `
  <svg class="mark" viewBox="0 0 28 28" fill="none" aria-hidden="true">
    <path d="M14 3.2 24.2 9v11L14 25.8 3.8 20V9L14 3.2Z" stroke="var(--brand-700)" stroke-width="1.7" stroke-linejoin="round"/>
    <circle cx="14" cy="9.4" r="2.5" fill="var(--brand-700)"/>
    <circle cx="19.6" cy="18.2" r="2.1" fill="var(--brand-500)"/>
    <circle cx="8.4" cy="18.2" r="2.1" fill="var(--brand-500)"/>
    <path d="M14 9.4 19.6 18.2M14 9.4 8.4 18.2M8.4 18.2h11.2" stroke="var(--brand-700)" stroke-width="1.3" stroke-linecap="round" opacity=".55"/>
  </svg>`;

/* -------------------------------------------------------------------- toast */
function toast(message, kind = "") {
  let host = $(".toast-host");
  if (!host) {
    host = document.createElement("div");
    host.className = "toast-host";
    document.body.appendChild(host);
  }
  const tone = { success: "good", error: "bad" }[kind] || kind || "";
  const el = document.createElement("div");
  el.className = `toast ${tone}`;
  el.setAttribute("role", "status");
  el.textContent = message;
  host.appendChild(el);
  setTimeout(() => el.remove(), kind === "error" ? 7000 : 4000);
}

/* -------------------------------------------------------------------- modal */
function modal({ title, bodyHtml, footHtml = "", onMount = null, wide = false }) {
  const backdrop = document.createElement("div");
  backdrop.className = "modal-backdrop";
  backdrop.innerHTML = `
    <div class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
      <div class="modal-head">
        <h3>${esc(title)}</h3>
        <button class="iconbtn close-x" aria-label="Close">${ICON.close}</button>
      </div>
      <div class="modal-body">${bodyHtml}</div>
      ${footHtml ? `<div class="modal-foot">${footHtml}</div>` : ""}
    </div>`;
  const close = () => { backdrop.remove(); document.removeEventListener("keydown", onKey); };
  const onKey = (e) => { if (e.key === "Escape") close(); };
  backdrop.addEventListener("click", (e) => { if (e.target === backdrop) close(); });
  $(".close-x", backdrop).addEventListener("click", close);
  document.addEventListener("keydown", onKey);
  document.body.appendChild(backdrop);
  if (onMount) onMount(backdrop, close);
  return { el: backdrop, close };
}

/* --------------------------------------------------------------------- cart
   The cart lives in the browser. It holds product ids and quantities, never
   prices - the price is re-read from the API at checkout, so an edited cart
   cannot change what an order costs.                                        */
const Cart = {
  read() {
    try { return JSON.parse(localStorage.getItem(CART_KEY) || "[]"); } catch { return []; }
  },
  write(items) {
    try { localStorage.setItem(CART_KEY, JSON.stringify(items)); } catch { /* private mode */ }
    document.dispatchEvent(new CustomEvent("cart:change", { detail: items }));
  },
  get count() { return this.read().reduce((n, i) => n + i.qty, 0); },
  add(product, qty = 1) {
    const items = this.read();
    const id = product.id ?? product.product_id;
    const existing = items.find((i) => i.id === id);
    if (existing) existing.qty = Math.min(999, existing.qty + qty);
    else items.push({ id, qty, name: product.name ?? product.product_name, at: Date.now() });
    this.write(items);
    return items;
  },
  setQty(id, qty) {
    const items = this.read().map((i) => (i.id === id ? { ...i, qty } : i)).filter((i) => i.qty > 0);
    this.write(items);
    return items;
  },
  remove(id) { this.write(this.read().filter((i) => i.id !== id)); },
  clear() { this.write([]); },
  /** Re-read every line from the API so the totals are the server's, not the browser's. */
  async hydrate() {
    const items = this.read();
    if (!items.length) return [];
    const out = [];
    for (const line of items) {
      try {
        const product = await api(`/api/products/${line.id}`, { auth: false });
        if (product.is_active) out.push({ ...line, product });
      } catch { /* a product that vanished is silently dropped from the cart */ }
    }
    const live = out.map(({ product, ...rest }) => rest);
    if (live.length !== items.length) this.write(live);
    return out;
  },
};

/* --------------------------------------------------------- generative thumbs
   Neither source dataset ships product photographs, and pairing a real
   catalogue row with a stock photo of some other object would be inventing the
   product. Nor is anything fetched from the internet: the interface has to
   render identically with the network off.

   So every item gets a small studio scene, drawn as SVG and derived entirely
   from its own name and category. The subject is chosen by reading the product
   name — a "stoneware mug" is drawn as a mug, a "brass desk lamp" as a lamp —
   and falls back to the category, then to a wrapped gift. Backdrop, palette,
   material and camera angle are all seeded from a hash of the name, so the
   same product always looks the same, and a page of them looks varied.

   Nothing here claims to be a photograph of the thing. It is an illustration
   of what the thing is.
-------------------------------------------------------------------------- */

function hashString(text) {
  let hash = 2166136261;
  const value = String(text || "");
  for (let i = 0; i < value.length; i++) {
    hash ^= value.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return Math.abs(hash);
}

/* Backdrops: soft studio grounds in two weights. A pale object on a pale
   ground disappears, so the weight is chosen against the subject's material
   rather than at random — the one decision here that is not purely seeded. */
const ART_GROUNDS = [
  ["#e4ecea", "#cfdedb"], ["#f0e7da", "#ddcdb8"], ["#e3e9f4", "#ccd8ec"],
  ["#eee4f0", "#dac9e3"], ["#e4efe6", "#cbe0d1"], ["#f3e6e0", "#e4ccc0"],
  ["#dfeaee", "#c7dade"], ["#efecd9", "#dcd5b6"],
];
const ART_GROUNDS_DEEP = [
  ["#5b6f6c", "#38514e"], ["#7a6450", "#4f3e30"], ["#5a6780", "#363f52"],
  ["#6c5c78", "#42364d"], ["#54705f", "#32483a"], ["#7b6059", "#4b3833"],
  ["#53696f", "#324449"], ["#6f6a52", "#444031"],
];
/* Materials whose light value sits close to a pale ground. */
const ART_LIGHT_MATERIALS = new Set(["ceramic", "linen"]);

/* Materials for the subject itself. Each is [dark, mid, light] so a body can
   be shaded from one entry and still look like one substance. */
const ART_MATERIALS = {
  ceramic: ["#c9c2bb", "#eceae6", "#ffffff"],
  cobalt:  ["#1e3a8a", "#2f5fd0", "#7aa5f5"],
  jade:    ["#0b4a45", "#12897f", "#5fd3c6"],
  clay:    ["#8c4a32", "#c2714d", "#e8a37c"],
  brass:   ["#8a6410", "#c9a227", "#f2dd8a"],
  plum:    ["#4c1d95", "#7c3aed", "#c4b5fd"],
  rose:    ["#9f1239", "#e11d48", "#fda4af"],
  forest:  ["#14532d", "#1f8b47", "#86efac"],
  slate:   ["#283039", "#4b5a67", "#92a5b4"],
  timber:  ["#6b4423", "#a9703f", "#d9a877"],
  blush:   ["#9d495f", "#d9798f", "#f6c3cf"],
  amber:   ["#92400e", "#d97706", "#fcd34d"],
  ink:     ["#111827", "#2b3444", "#5b6779"],
  linen:   ["#a89880", "#d6c7ad", "#f2e8d7"],
};
const ART_MATERIAL_KEYS = Object.keys(ART_MATERIALS);

/* name keyword -> subject. Order matters: the first hit wins, so specific
   words sit above general ones. */
/* Order matters: the first hit wins, so the specific sits above the general.
   Word boundaries matter just as much — without them "heart" matches "art" and
   is drawn as a picture frame, "pendant" matches "pen" and becomes a book, and
   a "hardback notebook" is served up as a laptop. Every short token below is
   anchored for that reason. */
const ART_KEYWORDS = [
  [/\bconsole|controller|gamepad|joystick/, "console"],
  [/headphone|earphone|earbud|headset/, "headphones"],
  [/speaker|soundbar|\bhi-?fi\b/, "speaker"],
  [/laptop|macbook|ultrabook|\bcomputer|\bpc\b|monitor|keyboard|charging pad/, "laptop"],
  [/phone|mobile|smartphone|telephon|handset/, "phone"],
  [/camera|\blens\b|camcorder/, "camera"],
  [/watch|clock|\btimer\b|alarm/, "watch"],
  [/shoe|\bboot|sneaker|trainer|sandal|footwear|slipper/, "shoe"],
  [/apron|\bgloves?\b|\bhat\b|scarf|\bsocks?\b|mitten/, "apparel2"],
  [/shirt|\btee\b|dress|apparel|clothing|jacket|hoodie|jumper|cardigan/, "shirt"],
  [/\bbag\b|tote|backpack|purse|satchel|pouch|rucksack/, "bag"],
  [/\bmug\b|\bcup\b|teacup|espresso|beaker/, "mug"],
  [/teapot|kettle|flask|thermos|cafetiere/, "kettle"],
  [/skillet|frying pan|\bpan\b|\bwok\b|saucepan|casserole/, "pan"],
  [/chopping board|\bboard\b|\btray\b|platter|slab/, "board"],
  [/bottle|\bjar\b|\bvase\b|carafe|decanter|flagon/, "bottle"],
  [/\bplate\b|\bbowl\b|\bdish\b|saucer|tumbler|glassware/, "bowl"],
  [/candle|tealight|votive/, "candle"],
  [/\blamp\b|lantern|lighting|light shade|\bbulb\b|chandelier|pendant shade/, "lamp"],
  [/frame|picture|poster|\bprint\b|\bart\b|canvas print|mirror/, "frame"],
  [/\brug\b|runner|doormat|\bmat\b|carpet/, "rug"],
  [/cushion|pillow|throw|blanket|quilt|towel|textile|duvet|\bbed\b|\bbath\b/, "cushion"],
  [/sofa|couch|settee/, "sofa"],
  [/chair|stool|\bseat\b|bench/, "chair"],
  [/table|\bdesk\b|shelf|cabinet|drawer|sideboard|furniture/, "table"],
  [/plant|planter|\bpot\b|garden|\bseed|flower|bouquet/, "plant"],
  [/notebook|\bbook\b|journal|diary|\bcard\b|stationery|\bpen\b|pencil|notepad/, "book"],
  [/\btoy\b|teddy|\bbear\b|\bdoll\b|puzzle|lego|building blocks|rattle/, "toy"],
  [/cream|lotion|serum|beauty|cosmetic|perfume|fragrance|\bsoap\b|shampoo|balm/, "cosmetic"],
  [/\btool\b|drill|spanner|wrench|\bauto\b|\bcar\b|tyre|\btire\b|socket set/, "tool"],
  [/\bbox\b|\btin\b|storage|crate|basket|hamper|caddy|canister/, "box"],
  [/heart|\bstar\b|bunting|decoration|ornament|hanging|garland|charm|wreath/, "ornament"],
  [/\bclip\b|\bhook\b|holder|\brack\b|\bstand\b|\bpeg\b|hanger/, "hook"],
  [/baby|infant|nursery|pram/, "toy"],
  [/sport|fitness|\byoga\b|leisure|\bball\b|football|cricket/, "ball"],
];

/* category -> subject, for names the keywords do not reach. */
const ART_CATEGORY = {
  "electronics": "laptop", "computers accessories": "laptop", "telephony": "phone",
  "consoles games": "console", "audio": "headphones", "watches gifts": "watch",
  "fashion": "shirt", "fashion shoes": "shoe", "fashion bags accessories": "bag",
  "health beauty": "cosmetic", "perfumery": "cosmetic",
  "bed bath table": "cushion", "furniture decor": "chair", "office furniture": "table",
  "home appliances": "kettle", "housewares": "bowl", "kitchen": "kettle",
  "garden tools": "plant", "flowers": "plant",
  "toys": "toy", "baby": "toy", "sports leisure": "ball",
  "stationery": "book", "books": "book", "auto": "tool",
  "cool stuff": "ornament", "gifts & homeware": "ornament", "lighting": "lamp",
  "home & living": "cushion", "groceries": "bottle", "food": "bottle",
};

/* -- drawing helpers -------------------------------------------------------
   Every subject is drawn inside a 180x135 box, standing on a notional floor at
   y=104 so the contact shadows line up across a grid of cards. */
function artShadow(cx, rx, ry) {
  return `<ellipse cx="${cx}" cy="106" rx="${rx}" ry="${ry}" fill="#000" opacity=".16"/>`;
}

/* The subject library. Each returns markup; `g` is a gradient-id helper and
   `m` is the chosen [dark, mid, light] material. */
const ART_SUBJECTS = {
  mug: (g, m) => `
    ${artShadow(86, 32, 5)}
    <path d="M118 52h10a13 13 0 0 1 0 26h-10" fill="none" stroke="${m[0]}" stroke-width="7" stroke-linecap="round"/>
    <path d="M56 40h62v48a14 14 0 0 1-14 14H70a14 14 0 0 1-14-14z" fill="url(#${g("b")})"/>
    <ellipse cx="87" cy="40" rx="31" ry="8" fill="${m[2]}"/>
    <ellipse cx="87" cy="40" rx="24" ry="5.5" fill="${m[0]}" opacity=".45"/>
    <path d="M62 46v44a9 9 0 0 0 6 8" fill="none" stroke="#fff" stroke-width="3.4" opacity=".45" stroke-linecap="round"/>`,
  kettle: (g, m) => `
    ${artShadow(90, 34, 5)}
    <path d="M108 54c16 4 22 14 22 24" fill="none" stroke="${m[0]}" stroke-width="6" stroke-linecap="round"/>
    <path d="M58 60a32 26 0 0 1 64 0v22a22 22 0 0 1-22 22H80a22 22 0 0 1-22-22z" fill="url(#${g("b")})"/>
    <path d="M70 40q20-14 40 0" fill="none" stroke="${m[0]}" stroke-width="5.5" stroke-linecap="round"/>
    <ellipse cx="90" cy="46" rx="14" ry="4.5" fill="${m[2]}"/>
    <path d="M68 62v28" stroke="#fff" stroke-width="4" opacity=".4" stroke-linecap="round"/>`,
  bottle: (g, m) => `
    ${artShadow(90, 22, 4.5)}
    <rect x="82" y="22" width="16" height="20" rx="4" fill="${m[0]}"/>
    <path d="M78 40h24l10 18v38a8 8 0 0 1-8 8H76a8 8 0 0 1-8-8V58z" fill="url(#${g("b")})"/>
    <rect x="70" y="66" width="40" height="22" rx="3" fill="#fff" opacity=".86"/>
    <rect x="75" y="72" width="22" height="3" rx="1.5" fill="${m[0]}" opacity=".6"/>
    <rect x="75" y="79" width="14" height="3" rx="1.5" fill="${m[0]}" opacity=".35"/>
    <path d="M74 60v38" stroke="#fff" stroke-width="3.6" opacity=".4" stroke-linecap="round"/>`,
  bowl: (g, m) => `
    ${artShadow(90, 36, 5)}
    <path d="M50 62h80a40 40 0 0 1-40 42 40 40 0 0 1-40-42z" fill="url(#${g("b")})"/>
    <ellipse cx="90" cy="62" rx="40" ry="10" fill="${m[2]}"/>
    <ellipse cx="90" cy="62" rx="31" ry="7" fill="${m[0]}" opacity=".32"/>
    <path d="M60 72a32 32 0 0 0 10 22" fill="none" stroke="#fff" stroke-width="3.4" opacity=".4" stroke-linecap="round"/>`,
  candle: (g, m) => `
    ${artShadow(90, 20, 4)}
    <path d="M90 26c6 7 9 11 9 16a9 9 0 0 1-18 0c0-5 3-9 9-16z" fill="#fbbf24"/>
    <path d="M90 33c3 4 4.5 6 4.5 8.5a4.5 4.5 0 0 1-9 0c0-2.5 1.5-4.5 4.5-8.5z" fill="#fff" opacity=".8"/>
    <rect x="86.6" y="46" width="2.8" height="8" rx="1.4" fill="${m[0]}"/>
    <rect x="68" y="52" width="44" height="52" rx="6" fill="url(#${g("b")})"/>
    <ellipse cx="90" cy="52" rx="22" ry="6" fill="${m[2]}"/>
    <ellipse cx="90" cy="53" rx="15" ry="3.6" fill="${m[0]}" opacity=".3"/>
    <rect x="73" y="58" width="5" height="40" rx="2.5" fill="#fff" opacity=".4"/>`,
  lamp: (g, m) => `
    ${artShadow(90, 26, 4.5)}
    <path d="M62 62 78 30h24l16 32z" fill="url(#${g("b")})"/>
    <ellipse cx="90" cy="62" rx="28" ry="6" fill="${m[2]}" opacity=".95"/>
    <path d="M70 66q20 26 40 0" fill="#fde68a" opacity=".55"/>
    <rect x="87" y="62" width="6" height="36" rx="3" fill="${m[0]}"/>
    <ellipse cx="90" cy="100" rx="24" ry="6" fill="${m[0]}"/>
    <path d="M80 34 72 58" stroke="#fff" stroke-width="3" opacity=".4" stroke-linecap="round"/>`,
  frame: (g, m) => `
    ${artShadow(90, 32, 4.5)}
    <rect x="52" y="24" width="76" height="80" rx="4" fill="url(#${g("b")})"/>
    <rect x="62" y="34" width="56" height="60" rx="2" fill="#fff"/>
    <path d="M62 80l16-18 12 12 10-12 18 20v12H62z" fill="${m[1]}" opacity=".55"/>
    <circle cx="78" cy="50" r="6" fill="${m[2]}" opacity=".9"/>
    <rect x="52" y="24" width="76" height="80" rx="4" fill="none" stroke="${m[0]}" stroke-width="3"/>`,
  cushion: (g, m) => `
    ${artShadow(90, 38, 5)}
    <path d="M54 44q36-10 72 0 10 32 0 60-36 10-72 0-10-28 0-60z" fill="url(#${g("b")})"/>
    <path d="M62 54q28-7 56 0" fill="none" stroke="#fff" stroke-width="2.6" opacity=".45"/>
    <path d="M62 94q28 7 56 0" fill="none" stroke="${m[0]}" stroke-width="2.6" opacity=".3"/>
    <circle cx="90" cy="74" r="12" fill="#fff" opacity=".22"/>`,
  shirt: (g, m) => `
    ${artShadow(90, 32, 5)}
    <path d="M70 28 55 38l-9 20 14 8 4-8v46a4 4 0 0 0 4 4h44a4 4 0 0 0 4-4V58l4 8 14-8-9-20-15-10-20 8z" fill="url(#${g("b")})"/>
    <path d="M70 28q20 16 40 0" fill="none" stroke="${m[0]}" stroke-width="3" opacity=".5"/>
    <path d="M66 70v28" stroke="#fff" stroke-width="2.6" opacity=".38" stroke-linecap="round"/>`,
  apparel2: (g, m) => `
    ${artShadow(90, 28, 5)}
    <path d="M74 26q16 10 32 0l6 14-10 6v52a4 4 0 0 1-4 4H82a4 4 0 0 1-4-4V46l-10-6z" fill="url(#${g("b")})"/>
    <rect x="80" y="62" width="20" height="16" rx="3" fill="#fff" opacity=".5"/>
    <path d="M68 40 56 58" stroke="${m[0]}" stroke-width="3" opacity=".45" stroke-linecap="round"/>`,
  shoe: (g, m) => `
    ${artShadow(92, 40, 5)}
    <path d="M44 92q0-10 8-12l16-4 12-20q4-6 10-4l8 4q6 2 6 8l-2 10 28 8q12 4 12 10v4a4 4 0 0 1-4 4H48a4 4 0 0 1-4-4z" fill="url(#${g("b")})"/>
    <path d="M44 94h96v8a4 4 0 0 1-4 4H48a4 4 0 0 1-4-4z" fill="${m[0]}"/>
    <path d="M78 62q14 8 22 20" fill="none" stroke="#fff" stroke-width="3" opacity=".5" stroke-linecap="round"/>
    <path d="M70 70q14 8 20 18" fill="none" stroke="#fff" stroke-width="3" opacity=".35" stroke-linecap="round"/>`,
  bag: (g, m) => `
    ${artShadow(90, 32, 5)}
    <path d="M72 46V36a18 18 0 0 1 36 0v10" fill="none" stroke="${m[0]}" stroke-width="5" stroke-linecap="round"/>
    <path d="M54 46h72l6 48a10 10 0 0 1-10 11H58a10 10 0 0 1-10-11z" fill="url(#${g("b")})"/>
    <rect x="80" y="64" width="20" height="14" rx="3" fill="#fff" opacity=".55"/>
    <path d="M60 54l-4 40" stroke="#fff" stroke-width="3" opacity=".35" stroke-linecap="round"/>`,
  box: (g, m) => `
    ${artShadow(90, 34, 5)}
    <path d="M50 54h80v44a6 6 0 0 1-6 6H56a6 6 0 0 1-6-6z" fill="url(#${g("b")})"/>
    <path d="M46 38h88v18H46z" fill="${m[2]}"/>
    <path d="M46 38h88v18H46z" fill="#000" opacity=".06"/>
    <rect x="83" y="38" width="14" height="66" fill="${m[0]}" opacity=".55"/>
    <path d="M58 62v36" stroke="#fff" stroke-width="3" opacity=".3" stroke-linecap="round"/>`,
  ornament: (g, m) => `
    ${artShadow(90, 20, 4)}
    <path d="M90 30v10" stroke="${m[0]}" stroke-width="3" stroke-linecap="round"/>
    <path d="M90 100C64 82 58 70 58 60a16 16 0 0 1 32-6 16 16 0 0 1 32 6c0 10-6 22-32 40z" fill="url(#${g("b")})"/>
    <path d="M74 54a10 10 0 0 1 10-6" fill="none" stroke="#fff" stroke-width="3.6" opacity=".55" stroke-linecap="round"/>`,
  watch: (g, m) => `
    ${artShadow(90, 20, 4)}
    <rect x="80" y="24" width="20" height="30" rx="6" fill="${m[0]}"/>
    <rect x="80" y="82" width="20" height="26" rx="6" fill="${m[0]}"/>
    <circle cx="90" cy="68" r="26" fill="url(#${g("b")})"/>
    <circle cx="90" cy="68" r="20" fill="#fff" opacity=".93"/>
    <path d="M90 56v12l9 6" fill="none" stroke="${m[0]}" stroke-width="3" stroke-linecap="round"/>
    <circle cx="90" cy="68" r="26" fill="none" stroke="${m[2]}" stroke-width="2.5" opacity=".8"/>`,
  phone: (g, m) => `
    ${artShadow(90, 22, 4.5)}
    <rect x="66" y="18" width="48" height="86" rx="10" fill="url(#${g("b")})"/>
    <rect x="70" y="26" width="40" height="66" rx="5" fill="#0f172a" opacity=".9"/>
    <rect x="74" y="32" width="32" height="24" rx="3" fill="${m[2]}" opacity=".55"/>
    <rect x="74" y="60" width="22" height="3.5" rx="1.75" fill="#fff" opacity=".5"/>
    <rect x="74" y="68" width="30" height="3.5" rx="1.75" fill="#fff" opacity=".3"/>
    <circle cx="90" cy="98" r="3.4" fill="${m[2]}" opacity=".8"/>`,
  laptop: (g, m) => `
    ${artShadow(90, 44, 5)}
    <path d="M58 32h64a4 4 0 0 1 4 4v48H54V36a4 4 0 0 1 4-4z" fill="url(#${g("b")})"/>
    <rect x="60" y="38" width="60" height="40" rx="2" fill="#0f172a" opacity=".88"/>
    <path d="M64 70l12-14 9 9 10-12 15 17z" fill="${m[2]}" opacity=".55"/>
    <path d="M42 84h96l6 12a4 4 0 0 1-4 5H40a4 4 0 0 1-4-5z" fill="${m[0]}"/>
    <rect x="76" y="90" width="28" height="3" rx="1.5" fill="#fff" opacity=".4"/>`,
  headphones: (g, m) => `
    ${artShadow(90, 30, 5)}
    <path d="M54 76V62a36 36 0 0 1 72 0v14" fill="none" stroke="url(#${g("b")})" stroke-width="10" stroke-linecap="round"/>
    <rect x="44" y="66" width="22" height="34" rx="10" fill="${m[0]}"/>
    <rect x="114" y="66" width="22" height="34" rx="10" fill="${m[0]}"/>
    <rect x="49" y="72" width="12" height="22" rx="6" fill="${m[2]}" opacity=".6"/>
    <rect x="119" y="72" width="12" height="22" rx="6" fill="${m[2]}" opacity=".6"/>`,
  speaker: (g, m) => `
    ${artShadow(90, 26, 4.5)}
    <rect x="62" y="24" width="56" height="80" rx="10" fill="url(#${g("b")})"/>
    <circle cx="90" cy="48" r="13" fill="${m[0]}"/>
    <circle cx="90" cy="48" r="6" fill="${m[2]}" opacity=".8"/>
    <circle cx="90" cy="80" r="18" fill="${m[0]}" opacity=".85"/>
    <circle cx="90" cy="80" r="8" fill="${m[2]}" opacity=".75"/>
    <rect x="66" y="28" width="6" height="72" rx="3" fill="#fff" opacity=".28"/>`,
  camera: (g, m) => `
    ${artShadow(90, 34, 5)}
    <path d="M74 36h32l6 10h16a6 6 0 0 1 6 6v44a6 6 0 0 1-6 6H52a6 6 0 0 1-6-6V52a6 6 0 0 1 6-6h16z" fill="url(#${g("b")})"/>
    <circle cx="90" cy="74" r="22" fill="${m[0]}"/>
    <circle cx="90" cy="74" r="14" fill="${m[2]}" opacity=".55"/>
    <circle cx="84" cy="68" r="5" fill="#fff" opacity=".65"/>
    <rect x="116" y="54" width="10" height="6" rx="3" fill="#fff" opacity=".5"/>`,
  console: (g, m) => `
    ${artShadow(90, 38, 5)}
    <path d="M52 56h76a20 20 0 0 1 19 26l-6 18a12 12 0 0 1-20 4l-10-12H71l-10 12a12 12 0 0 1-20-4l-6-18a20 20 0 0 1 19-26z" fill="url(#${g("b")})"/>
    <rect x="60" y="70" width="5" height="16" rx="2.5" fill="#fff" opacity=".7"/>
    <rect x="52.5" y="75.5" width="20" height="5" rx="2.5" fill="#fff" opacity=".7"/>
    <circle cx="114" cy="72" r="4" fill="#fff" opacity=".75"/>
    <circle cx="124" cy="80" r="4" fill="#fff" opacity=".75"/>
    <circle cx="104" cy="80" r="4" fill="#fff" opacity=".75"/>`,
  chair: (g, m) => `
    ${artShadow(90, 32, 5)}
    <path d="M62 26h56a8 8 0 0 1 8 8v30a8 8 0 0 1-8 8H62a8 8 0 0 1-8-8V34a8 8 0 0 1 8-8z" fill="url(#${g("b")})"/>
    <rect x="50" y="70" width="80" height="12" rx="5" fill="${m[0]}"/>
    <path d="M58 82v22M122 82v22" stroke="${m[0]}" stroke-width="6" stroke-linecap="round"/>
    <path d="M66 36v28" stroke="#fff" stroke-width="3" opacity=".35" stroke-linecap="round"/>`,
  sofa: (g, m) => `
    ${artShadow(90, 44, 5)}
    <path d="M44 56a10 10 0 0 1 20 0v10h52V56a10 10 0 0 1 20 0v34H44z" fill="url(#${g("b")})"/>
    <rect x="52" y="64" width="76" height="26" rx="7" fill="${m[2]}" opacity=".65"/>
    <rect x="44" y="88" width="92" height="12" rx="5" fill="${m[0]}"/>
    <path d="M54 100v6M126 100v6" stroke="${m[0]}" stroke-width="5" stroke-linecap="round"/>`,
  table: (g, m) => `
    ${artShadow(90, 44, 5)}
    <rect x="42" y="52" width="96" height="12" rx="4" fill="url(#${g("b")})"/>
    <path d="M52 64v40M128 64v40" stroke="${m[0]}" stroke-width="7" stroke-linecap="round"/>
    <rect x="52" y="76" width="76" height="6" rx="3" fill="${m[1]}" opacity=".7"/>
    <rect x="46" y="54" width="88" height="3" rx="1.5" fill="#fff" opacity=".4"/>`,
  plant: (g, m) => `
    ${artShadow(90, 24, 4.5)}
    <path d="M90 76V44" stroke="${m[0]}" stroke-width="3.4" stroke-linecap="round"/>
    <path d="M90 56q-22-6-24-26 22 2 24 26z" fill="url(#${g("b")})"/>
    <path d="M90 64q22-8 24-28-22 2-24 28z" fill="${m[1]}"/>
    <path d="M90 48q-12-12-6-24 14 8 6 24z" fill="${m[2]}" opacity=".9"/>
    <path d="M68 76h44l-5 26a6 6 0 0 1-6 5H79a6 6 0 0 1-6-5z" fill="${m[0]}"/>
    <rect x="66" y="72" width="48" height="8" rx="3" fill="${m[1]}"/>`,
  book: (g, m) => `
    ${artShadow(90, 34, 5)}
    <path d="M50 30h34a8 8 0 0 1 6 3 8 8 0 0 1 6-3h34v68H96a8 8 0 0 0-6 3 8 8 0 0 0-6-3H50z" fill="url(#${g("b")})"/>
    <path d="M90 33v68" stroke="${m[0]}" stroke-width="3" opacity=".55"/>
    <path d="M58 46h22M58 56h22M100 46h22M100 56h22" stroke="#fff" stroke-width="2.6" opacity=".55" stroke-linecap="round"/>
    <path d="M46 98h88v8H46z" fill="${m[0]}" opacity=".8"/>`,
  toy: (g, m) => `
    ${artShadow(90, 28, 5)}
    <circle cx="66" cy="40" r="12" fill="${m[0]}"/>
    <circle cx="114" cy="40" r="12" fill="${m[0]}"/>
    <circle cx="90" cy="52" r="26" fill="url(#${g("b")})"/>
    <circle cx="81" cy="48" r="3.6" fill="#1c1917"/>
    <circle cx="99" cy="48" r="3.6" fill="#1c1917"/>
    <path d="M84 60q6 6 12 0" fill="none" stroke="#1c1917" stroke-width="2.6" stroke-linecap="round"/>
    <path d="M66 78h48a10 10 0 0 1 10 10v8a8 8 0 0 1-8 8H64a8 8 0 0 1-8-8v-8a10 10 0 0 1 10-10z" fill="${m[1]}"/>`,
  ball: (g, m) => `
    ${artShadow(90, 26, 4.5)}
    <circle cx="90" cy="68" r="34" fill="url(#${g("b")})"/>
    <path d="M90 34q22 34 0 68M90 34q-22 34 0 68" fill="none" stroke="#fff" stroke-width="2.8" opacity=".6"/>
    <path d="M58 56q32 10 64 0M58 80q32-10 64 0" fill="none" stroke="#fff" stroke-width="2.8" opacity=".45"/>
    <circle cx="78" cy="54" r="8" fill="#fff" opacity=".22"/>`,
  cosmetic: (g, m) => `
    ${artShadow(90, 22, 4.5)}
    <rect x="80" y="20" width="20" height="14" rx="4" fill="${m[0]}"/>
    <path d="M70 34h40a8 8 0 0 1 8 8v54a8 8 0 0 1-8 8H70a8 8 0 0 1-8-8V42a8 8 0 0 1 8-8z" fill="url(#${g("b")})"/>
    <rect x="68" y="58" width="44" height="24" rx="4" fill="#fff" opacity=".88"/>
    <rect x="74" y="64" width="26" height="3.4" rx="1.7" fill="${m[0]}" opacity=".65"/>
    <rect x="74" y="72" width="16" height="3.4" rx="1.7" fill="${m[0]}" opacity=".4"/>
    <rect x="66" y="40" width="5" height="54" rx="2.5" fill="#fff" opacity=".35"/>`,
  tool: (g, m) => `
    ${artShadow(90, 30, 5)}
    <path d="M110 34a18 18 0 0 0-24 22L54 88a8 8 0 0 0 11 11l32-32a18 18 0 0 0 23-25l-11 11-10-3-3-10z" fill="url(#${g("b")})"/>
    <circle cx="62" cy="92" r="4.5" fill="#fff" opacity=".55"/>
    <path d="M96 56l14-14" stroke="#fff" stroke-width="2.6" opacity=".4" stroke-linecap="round"/>`,
  hook: (g, m) => `
    ${artShadow(90, 22, 4.5)}
    <rect x="62" y="30" width="56" height="16" rx="6" fill="url(#${g("b")})"/>
    <path d="M74 46v22a12 12 0 0 0 24 0" fill="none" stroke="${m[0]}" stroke-width="6" stroke-linecap="round"/>
    <path d="M110 46v34" stroke="${m[1]}" stroke-width="6" stroke-linecap="round"/>
    <circle cx="110" cy="88" r="7" fill="${m[0]}"/>`,
  pan: (g, m) => `
    ${artShadow(88, 34, 5)}
    <path d="M118 66h26a6 6 0 0 1 0 12h-26z" fill="${m[0]}"/>
    <path d="M44 56h76v16a34 34 0 0 1-34 32h-8a34 34 0 0 1-34-32z" fill="url(#${g("b")})"/>
    <ellipse cx="82" cy="56" rx="38" ry="9" fill="${m[2]}"/>
    <ellipse cx="82" cy="57" rx="30" ry="6.5" fill="${m[0]}" opacity=".4"/>
    <path d="M54 68a30 30 0 0 0 8 26" fill="none" stroke="#fff" stroke-width="3.2" opacity=".4" stroke-linecap="round"/>`,
  board: (g, m) => `
    ${artShadow(90, 40, 5)}
    <path d="M40 48h84a14 14 0 0 1 14 14v18a14 14 0 0 1-14 14H40a6 6 0 0 1-6-6V54a6 6 0 0 1 6-6z" fill="url(#${g("b")})"/>
    <circle cx="124" cy="58" r="4" fill="${m[0]}" opacity=".55"/>
    <path d="M48 58v30M58 56v34M68 58v30" stroke="${m[0]}" stroke-width="2.4" opacity=".28" stroke-linecap="round"/>
    <path d="M44 52h80" stroke="#fff" stroke-width="3" opacity=".4" stroke-linecap="round"/>`,
  rug: (g, m) => `
    ${artShadow(90, 48, 4)}
    <path d="M34 66h112l-10 36H44z" fill="url(#${g("b")})"/>
    <path d="M40 76h100M42 86h96" stroke="#fff" stroke-width="3" opacity=".45" stroke-linecap="round"/>
    <path d="M34 66h112" stroke="${m[0]}" stroke-width="3" opacity=".5" stroke-linecap="round"/>
    <path d="M44 102h92" stroke="${m[0]}" stroke-width="4" opacity=".35" stroke-linecap="round"/>`,
  gift: (g, m) => `
    ${artShadow(90, 32, 5)}
    <path d="M54 54h72v44a6 6 0 0 1-6 6H60a6 6 0 0 1-6-6z" fill="url(#${g("b")})"/>
    <rect x="48" y="40" width="84" height="16" rx="4" fill="${m[2]}"/>
    <rect x="82" y="40" width="16" height="64" fill="${m[0]}" opacity=".6"/>
    <path d="M90 40c-8-14-24-12-24-2 0 6 10 6 24 2zM90 40c8-14 24-12 24-2 0 6-10 6-24 2z" fill="${m[0]}"/>
    <path d="M60 60v38" stroke="#fff" stroke-width="3" opacity=".3" stroke-linecap="round"/>`,
};

function artSubjectFor(name, category) {
  const text = String(name || "").toLowerCase();
  for (const [re, key] of ART_KEYWORDS) if (re.test(text)) return key;
  const cat = String(category || "").toLowerCase().trim();
  if (ART_CATEGORY[cat]) return ART_CATEGORY[cat];
  for (const k in ART_CATEGORY) if (cat.includes(k) || k.includes(cat)) return ART_CATEGORY[k];
  return "gift";
}

function thumbArt(seed, category) {
  const h = hashString(`${category || ""}|${seed || ""}`);
  const uid = `a${h.toString(36)}`;
  const g = (suffix) => `${uid}${suffix}`;

  const subject = artSubjectFor(seed, category);
  const draw = ART_SUBJECTS[subject] || ART_SUBJECTS.gift;

  // The material is seeded from the item, not the category, so a page of one
  // category is not a wall of the same colour.
  const matKey = ART_MATERIAL_KEYS[h % ART_MATERIAL_KEYS.length];
  const mat = ART_MATERIALS[matKey];
  const pale = ART_LIGHT_MATERIALS.has(matKey);
  const gi = (h >> 3) % ART_GROUNDS.length;
  const [gFrom, gTo] = pale ? ART_GROUNDS_DEEP[gi] : ART_GROUNDS[gi];
  const ground = (h >> 7) % 4;
  // The overlays that lift the subject off the ground are white, which is
  // invisible on a deep ground, so they invert with it.
  const veil = pale ? "#fff" : "#fff";
  const veilOp = pale ? ".14" : ".45";

  // Four studio set-ups, so a grid does not repeat a single composition.
  const sets = [
    `<circle cx="90" cy="60" r="44" fill="${veil}" opacity="${veilOp}"/>`,
    `<path d="M0 86h180v49H0z" fill="#000" opacity=".07"/>
     <circle cx="134" cy="30" r="26" fill="${veil}" opacity="${veilOp}"/>`,
    `<ellipse cx="90" cy="54" rx="62" ry="44" fill="${veil}" opacity="${veilOp}"/>`,
    `<path d="M0 0h180v135H0z" fill="url(#${g("s")})"/>`,
  ];

  return `
    <svg viewBox="0 0 180 135" preserveAspectRatio="xMidYMid slice" role="presentation" focusable="false">
      <defs>
        <linearGradient id="${g("g")}" x1="0" y1="0" x2=".35" y2="1">
          <stop offset="0%" stop-color="${gFrom}"/><stop offset="100%" stop-color="${gTo}"/>
        </linearGradient>
        <linearGradient id="${g("b")}" x1=".15" y1="0" x2=".85" y2="1">
          <stop offset="0%" stop-color="${mat[2]}"/>
          <stop offset="52%" stop-color="${mat[1]}"/>
          <stop offset="100%" stop-color="${mat[0]}"/>
        </linearGradient>
        <radialGradient id="${g("s")}" cx=".32" cy=".22" r=".9">
          <stop offset="0%" stop-color="#fff" stop-opacity=".65"/>
          <stop offset="100%" stop-color="#fff" stop-opacity="0"/>
        </radialGradient>
        <radialGradient id="${g("v")}" cx=".5" cy=".46" r=".78">
          <stop offset="55%" stop-color="#000" stop-opacity="0"/>
          <stop offset="100%" stop-color="#000" stop-opacity=".2"/>
        </radialGradient>
      </defs>
      <rect width="180" height="135" fill="url(#${g("g")})"/>
      ${sets[ground]}
      ${draw(g, mat)}
      <rect width="180" height="135" fill="url(#${g("v")})"/>
    </svg>`;
}

/* ------------------------------------------------------------------- header */
const NAV_SHOP = [
  ["/products.html", "Explore"],
  ["/categories.html", "Categories"],
  ["/orders.html", "Orders"],
];
const NAV_BY_ROLE = {
  SELLER: [
    ["/seller-dashboard.html", "Dashboard"],
    ["/seller-products.html", "Listings"],
    ["/seller-orders.html", "Orders"],
  ],
  ADMIN: [
    ["/admin-dashboard.html", "Overview"],
    ["/admin-catalog.html", "Catalogue"],
    ["/admin-analytics.html", "Insights"],
  ],
};

const ACCOUNT_MENU = {
  BUYER: [
    ["/buyer-dashboard.html", "My account"],
    ["/orders.html", "My orders"],
    ["/disputes.html", "Help & issues"],
  ],
  SELLER: [
    ["/seller-dashboard.html", "Seller dashboard"],
    ["/seller-products.html", "My listings"],
    ["/seller-orders.html", "Orders to fulfil"],
    ["/disputes.html", "Issues"],
  ],
  ADMIN: [
    ["/admin-dashboard.html", "Overview"],
    ["/admin-fraud.html", "Risk"],
    ["/admin-disputes.html", "Issues"],
    ["/admin-transactions.html", "Ledger"],
    ["/admin-analytics.html", "Insights"],
  ],
};

function renderHeader() {
  const host = $("#navbar");
  if (!host) return;
  const user = Session.user;
  const here = location.pathname;
  const links = user && NAV_BY_ROLE[user.role] ? NAV_BY_ROLE[user.role] : NAV_SHOP;
  const showSearch = !/^\/(login|register)\.html/.test(here);

  host.innerHTML = `
    <header class="appbar">
      <div class="container inner">
        <a class="brand" href="/">${BRAND_MARK}${BRAND.name}</a>
        <nav class="navlinks" aria-label="Main">
          ${links.map(([href, label]) =>
            `<a href="${href}" class="${here === href ? "active" : ""}">${esc(label)}</a>`).join("")}
        </nav>
        <div class="appbar-actions">
          ${showSearch ? `
            <form class="searchbox compact hide-sm" id="hdr-search" style="width:220px" role="search">
              ${ICON.search}
              <input type="search" name="q" placeholder="Search products" aria-label="Search products">
            </form>` : ""}
          <span id="wallet-chip"></span>
          <button class="iconbtn" id="cart-btn" aria-label="Cart">
            ${ICON.cart}<span class="count hide" id="cart-count">0</span>
          </button>
          ${user ? `
            <div class="menu-host">
              <button class="avatar" id="acct-btn" aria-haspopup="menu" aria-expanded="false"
                      title="${esc(user.name)}">${esc((user.name || "?").trim().charAt(0).toUpperCase())}</button>
            </div>`
            : `<a class="btn small secondary hide-sm" href="/login.html">Sign in</a>
               <a class="btn small" href="/register.html">Join</a>`}
          <button class="iconbtn drawer-toggle" id="drawer-btn" aria-label="Menu">${ICON.menu}</button>
        </div>
      </div>
    </header>`;

  const search = $("#hdr-search", host);
  if (search) {
    search.addEventListener("submit", (e) => {
      e.preventDefault();
      const q = search.querySelector("input").value.trim();
      location.href = `/products.html${q ? `?q=${encodeURIComponent(q)}` : ""}`;
    });
  }

  $("#cart-btn", host).addEventListener("click", openCart);
  paintCartCount();
  document.addEventListener("cart:change", paintCartCount);

  const acct = $("#acct-btn", host);
  if (acct) acct.addEventListener("click", (e) => { e.stopPropagation(); toggleAccountMenu(acct); });

  $("#drawer-btn", host).addEventListener("click", toggleDrawer);

  if (user && window.Wallet) Wallet.renderChip("#wallet-chip");
}

function paintCartCount() {
  const pip = $("#cart-count");
  if (!pip) return;
  const n = Cart.count;
  pip.textContent = n > 99 ? "99+" : String(n);
  pip.classList.toggle("hide", n === 0);
}

function toggleAccountMenu(button) {
  const host = button.parentElement;
  const open = $(".menu", host);
  if (open) { open.remove(); button.setAttribute("aria-expanded", "false"); return; }
  const user = Session.user;
  const items = ACCOUNT_MENU[user.role] || [];
  const el = document.createElement("div");
  el.className = "menu";
  el.setAttribute("role", "menu");
  el.innerHTML = `
    <div class="label">${esc(user.name)}</div>
    ${items.map(([href, label]) => `<a href="${href}">${esc(label)}</a>`).join("")}
    <div class="sep"></div>
    <a href="/about.html">About this network</a>
    <button id="menu-signout">Sign out</button>`;
  host.appendChild(el);
  button.setAttribute("aria-expanded", "true");
  $("#menu-signout", el).addEventListener("click", () => {
    Session.clear();
    location.href = "/";
  });
  setTimeout(() => {
    document.addEventListener("click", function once() {
      el.remove();
      button.setAttribute("aria-expanded", "false");
      document.removeEventListener("click", once);
    }, { once: true });
  }, 0);
}

function toggleDrawer() {
  const open = $(".drawer");
  if (open) { open.remove(); return; }
  const user = Session.user;
  const links = user && NAV_BY_ROLE[user.role] ? NAV_BY_ROLE[user.role] : NAV_SHOP;
  const extra = user ? (ACCOUNT_MENU[user.role] || []) : [["/login.html", "Sign in"], ["/register.html", "Create account"]];
  const el = document.createElement("div");
  el.className = "drawer";
  el.innerHTML = `
    <form class="searchbox mb" id="drawer-search" role="search">
      ${ICON.search}<input type="search" placeholder="Search products" aria-label="Search products">
    </form>
    ${[...links, ...extra].map(([href, label]) => `<a href="${href}">${esc(label)}</a>`).join("")}
    <a href="/about.html">About this network</a>`;
  document.body.appendChild(el);
  $("#drawer-search", el).addEventListener("submit", (e) => {
    e.preventDefault();
    const q = el.querySelector("input").value.trim();
    location.href = `/products.html${q ? `?q=${encodeURIComponent(q)}` : ""}`;
  });
}

/* --------------------------------------------------------------- cart sheet */
async function openCart() {
  const backdrop = document.createElement("div");
  backdrop.className = "sheet-backdrop";
  const sheet = document.createElement("aside");
  sheet.className = "sheet";
  sheet.setAttribute("role", "dialog");
  sheet.setAttribute("aria-label", "Cart");
  sheet.innerHTML = `
    <div class="sheet-head">
      <h3 style="margin:0">Your cart</h3>
      <button class="iconbtn" id="cart-close" aria-label="Close">${ICON.close}</button>
    </div>
    <div class="sheet-body" id="cart-lines">${UI.skeletonLines(3)}</div>
    <div class="sheet-foot" id="cart-foot"></div>`;
  const close = () => { backdrop.remove(); sheet.remove(); };
  backdrop.addEventListener("click", close);
  document.body.append(backdrop, sheet);
  $("#cart-close", sheet).addEventListener("click", close);

  const paint = async () => {
    const lines = await Cart.hydrate();
    const body = $("#cart-lines", sheet);
    const foot = $("#cart-foot", sheet);
    if (!lines.length) {
      body.innerHTML = UI.empty({
        title: "Your cart is empty",
        text: "Browse the network and add something you like.",
      });
      foot.innerHTML = `<a class="btn block" href="/products.html">Start exploring</a>`;
      return;
    }
    body.innerHTML = lines.map(({ product, qty }) => `
      <div class="spread" style="padding:10px 0;border-bottom:1px solid var(--border)">
        <div class="pthumb" style="width:54px;height:54px;border-radius:10px;overflow:hidden;flex:none;aspect-ratio:auto">
          ${productThumb(product)}
        </div>
        <div class="grow">
          <div class="clamp-2" style="font-weight:540;font-size:var(--step--1)">${esc(product.name)}</div>
          <div class="small muted">${fmt.money(product.price, product.currency)} each</div>
        </div>
        <div class="cluster" style="flex:none">
          <input type="number" min="0" max="${Math.max(1, product.stock)}" value="${qty}"
                 data-id="${product.id}" style="width:66px;padding:6px 8px" aria-label="Quantity">
          <button class="linkbtn small" data-remove="${product.id}">Remove</button>
        </div>
      </div>`).join("");

    const byCurrency = {};
    lines.forEach(({ product, qty }) => {
      const code = product.currency || "INR";
      byCurrency[code] = (byCurrency[code] || 0) + product.price * qty;
    });
    foot.innerHTML = `
      <div class="spread mb">
        <span class="muted">Subtotal</span>
        <strong>${Object.entries(byCurrency).map(([c, v]) => fmt.money(v, c)).join(" · ")}</strong>
      </div>
      ${Object.keys(byCurrency).length > 1
        ? `<div class="small muted mb">Items are listed in different currencies and are not converted,
             so each is checked out on its own.</div>` : ""}
      <a class="btn block" href="/checkout.html">Checkout</a>`;

    $$("#cart-lines input", sheet).forEach((input) =>
      input.addEventListener("change", () => {
        Cart.setQty(Number(input.dataset.id), Math.max(0, Number(input.value) || 0));
        paint();
      }));
    $$("#cart-lines [data-remove]", sheet).forEach((button) =>
      button.addEventListener("click", () => {
        Cart.remove(Number(button.dataset.remove));
        paint();
      }));
  };
  paint();
}

/* ------------------------------------------------------------------ sidebar */
const SIDEBAR = {
  BUYER: [
    { title: "Shopping", links: [
      ["/buyer-dashboard.html", "Overview", "◫"],
      ["/products.html", "Explore", "☰"],
    ]},
    { title: "My activity", links: [
      ["/orders.html", "Orders", "▤"],
      ["/disputes.html", "Help & issues", "⚑"],
    ]},
  ],
  SELLER: [
    { title: "My shop", links: [
      ["/seller-dashboard.html", "Overview", "◫"],
      ["/seller-products.html", "Listings", "☰"],
    ]},
    { title: "Fulfilment", links: [
      ["/seller-orders.html", "Orders", "▤"],
      ["/disputes.html", "Issues", "⚑"],
    ]},
  ],
  ADMIN: [
    { title: "Platform", links: [
      ["/admin-dashboard.html", "Overview", "◫"],
      ["/admin-catalog.html", "Sellers & listings", "☰"],
    ]},
    { title: "Risk & trust", links: [
      ["/admin-fraud.html", "Order risk", "⚑"],
      ["/admin-disputes.html", "Issues", "⚖"],
      ["/risk-sandbox.html", "Risk sandbox", "⚗"],
    ]},
    { title: "Network", links: [
      ["/admin-transactions.html", "Ledger", "⛓"],
      ["/admin-analytics.html", "Insights", "◷"],
      ["/data-sources.html", "Data sources", "◎"],
    ]},
  ],
};

function renderSidebar(selector = "#sidebar") {
  const host = $(selector);
  if (!host || !Session.isAuthed) return;
  const groups = SIDEBAR[Session.role] || [];
  const here = location.pathname;
  host.className = "sidebar";
  host.innerHTML = groups.map((g) => `
    <div class="group">
      <div class="group-title">${esc(g.title)}</div>
      ${g.links.map(([href, label, icon]) =>
        `<a href="${href}" class="${here === href ? "active" : ""}">
           <span class="ico" aria-hidden="true">${icon}</span>${esc(label)}</a>`).join("")}
    </div>`).join("");
}

/* ------------------------------------------------- product thumbnail ------
   A real photograph when the catalogue has one, and the drawn artwork only as
   the safety net beneath it. The <img> is laid over the SVG, so a file that
   fails to load simply removes itself and the drawing shows through — a
   product can never end up with a broken-image icon. */
function productThumb(product, opts) {
  const o = opts || {};
  const name = o.name !== undefined ? o.name : (product && product.name) || "";
  const category = o.category !== undefined ? o.category : (product && product.category) || "";
  const art = thumbArt(name, category);
  const url = product && product.image_url;
  if (!url) return art;
  return art +
    `<img class="pimg" src="${esc(url)}" alt="" loading="lazy" decoding="async"` +
    ` onerror="this.remove()">`;
}

/* ------------------------------------------------------------------- footer */
function renderFooter(selector = "#footer") {
  const host = $(selector);
  if (!host) return;
  host.innerHTML = `
    <footer class="footer">
      <div class="container">
        <div class="cols">
          <div>
            <a class="brand mb" href="/">${BRAND_MARK}${BRAND.name}</a>
            <p class="small muted" style="max-width:30ch">${esc(BRAND.tagline)} — buy from sellers
              across an open commerce network, with every seller's record open to inspection.</p>
          </div>
          <div>
            <h4>Shop</h4>
            <a href="/products.html">Explore</a>
            <a href="/categories.html">Categories</a>
            <a href="/orders.html">Your orders</a>
          </div>
          <div>
            <h4>Sell</h4>
            <a href="/register.html">Become a seller</a>
            <a href="/seller-dashboard.html">Seller dashboard</a>
          </div>
          <div>
            <h4>Transparency</h4>
            <a href="/about.html">How this network works</a>
            <a href="/data-sources.html">Where our data comes from</a>
            <a href="/docs" target="_blank" rel="noopener">Developer API</a>
          </div>
        </div>
        <div class="fine">
          <span>© ${new Date().getFullYear()} ${esc(BRAND.name)}</span>
          <span id="chain-status"></span>
        </div>
      </div>
    </footer>`;
  renderChainStatus("#chain-status");
}

/* --------------------------------------------------------------- role guard */
function requireRole(...roles) {
  if (!Session.isAuthed) {
    location.href = `/login.html?next=${encodeURIComponent(location.pathname + location.search)}`;
    return false;
  }
  if (roles.length && !roles.includes(Session.role)) {
    const main = $("#main") || document.body;
    main.innerHTML = `
      <div class="container page">
        ${UI.empty({
          title: "This area isn't for your account",
          text: `It is available to ${roles.join(" and ").toLowerCase()} accounts. You are signed in as ${esc((Session.role || "").toLowerCase())}.`,
          action: '<a class="btn" href="/">Back to shopping</a>',
        })}
      </div>`;
    return false;
  }
  return true;
}

/* --------------------------------------------------------------- components */
const UI = {
  /* --- trust -------------------------------------------------------------- */
  /** The badge a shopper sees. Deliberately a word, not a number: a score out
   *  of 100 on a product card is information nobody asked for. The number
   *  lives on the seller's trust panel, one click away. */
  sellerAssurance(trust, verified) {
    const value = Number(trust || 0);
    if (verified) return `<span class="badge green">${ICON.check} Verified seller</span>`;
    if (value >= 80) return `<span class="badge brand">${ICON.shield} Trusted seller</span>`;
    // Below that, nothing. A "new seller" warning on every card would be both
    // noise and misleading: a low score here usually means little history, not
    // a bad record, and the full picture is one click away on the seller panel.
    return "";
  },

  trustBadge(score) {
    const value = Number(score || 0);
    const tone = value >= 75 ? "green" : value >= 50 ? "amber" : "red";
    return `<span class="badge ${tone}" title="Seller trust score out of 100">${value.toFixed(0)}/100</span>`;
  },

  trustWord(score) {
    const value = Number(score || 0);
    if (value >= 85) return "Excellent";
    if (value >= 70) return "Very good";
    if (value >= 55) return "Fair";
    if (value >= 40) return "Mixed";
    return "Limited record";
  },

  meter(score) {
    const value = Math.max(0, Math.min(100, Number(score || 0)));
    const cls = value >= 75 ? "" : value >= 50 ? "mid" : "low";
    return `<div class="meter ${cls}"><span style="width:${value}%"></span></div>`;
  },

  /* --- risk --------------------------------------------------------------- */
  /** A shopper is told what to do, not what the model computed. The number is
   *  for the admin dashboard; here it is a sentence. */
  riskNotice(level) {
    if (level === "HIGH") {
      return `<div class="alert warn">
        <div><strong>We've paused this order for a check.</strong>
        Something about it looks unusual, so it is with our team rather than with the
        seller. No payment has been taken.</div></div>`;
    }
    if (level === "MEDIUM") {
      return `<div class="alert info">
        <div><strong>Worth a second look.</strong> Please check the delivery details
        before you pay.</div></div>`;
    }
    return "";
  },

  riskBadge(level, probability) {
    const tone = { HIGH: "red", MEDIUM: "amber", LOW: "green" }[level] || "grey";
    const label = { HIGH: "Held", MEDIUM: "Review", LOW: "Cleared" }[level] || level;
    const title = probability === undefined || probability === null
      ? "" : ` title="${(Number(probability) * 100).toFixed(2)}% modelled chance this order does not complete"`;
    return `<span class="badge ${tone}"${title}>${esc(label)}</span>`;
  },

  /* --- provenance --------------------------------------------------------- */
  /** Only ever shown where somebody is asking where a record came from - the
   *  seller page, the product's detail panel, the data-sources page. It is
   *  kept off product cards on purpose. */
  sourceBadge(record) {
    if (!record) return "";
    const type = record.source_type || (record.is_demo ? "DEMO" : null);
    if (!type) return "";
    const map = {
      PUBLIC_DATASET: ["blue", "Real data", "Imported from a public, licensed dataset"],
      OFFICIAL_API: ["purple", "Live source", "Retrieved from an official API"],
      LIVE_APP: ["green", "Live", "Created by real use of this application"],
      BLOCKCHAIN: ["purple", "On chain", "Read from the blockchain"],
      DEMO: ["amber", "Demo listing", "Test record created by the seed script — not real data"],
    };
    const [tone, label, title] = map[type] || ["grey", type, ""];
    const source = record.source_name ? ` · ${record.source_name}` : "";
    return `<span class="badge ${tone}" title="${esc(title + source)}">${esc(label)}</span>`;
  },

  provenancePanel(record) {
    if (!record || !record.source_type) return "";
    const classification = {
      PUBLIC_DATASET: "Real catalogue data from a public dataset",
      OFFICIAL_API: "Retrieved from an official API",
      LIVE_APP: "Created by use of this application",
      BLOCKCHAIN: "Read from the blockchain",
      DEMO: "Demo record — created for testing, not real data",
    }[record.source_type] || record.source_type;

    const rows = [
      ["Classification", classification],
      ["Source", record.source_name],
      ["Identifier in source", record.source_id],
      ["Licence", record.source_license],
    ].filter(([, v]) => v);

    return `
      <details class="card card-pad-sm">
        <summary style="cursor:pointer;font-weight:560">Where this listing comes from</summary>
        <dl class="kv mt">
          ${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(String(v))}</dd>`).join("")}
          ${record.source_url
            ? `<dt>Source file</dt><dd class="small"><a href="${esc(record.source_url)}" target="_blank" rel="noopener noreferrer">${esc(record.source_url)}</a></dd>`
            : ""}
        </dl>
        <p class="small muted mt">Every dataset behind this catalogue, with file checksums
          and row counts, is published at <a href="/data-sources.html">data sources</a>.</p>
      </details>`;
  },

  /* --- product cards ------------------------------------------------------ */
  productCard(product, { reason = null, showQuickAdd = true, strategy = null } = {}) {
    const id = product.product_id ?? product.id;
    const name = product.product_name ?? product.name;
    const price = fmt.money(product.price, product.currency);
    const rating = Number(product.rating || 0);
    // Only a verified seller earns a badge here. A trust score on every card
    // is technical information the shopper did not ask for; it belongs on the
    // seller panel, one click away.
    const assurance = product.seller_verified
      ? `<span class="badge green">${ICON.check} Verified seller</span>` : "";
    const demo = product.is_demo ? `<span class="badge amber">Demo listing</span>` : "";

    return `
      <article class="pcard">
        <div class="pthumb">${productThumb(product, { name })}
          <span class="mono-letter">${esc((name || "?").trim().charAt(0).toUpperCase())}</span>
        </div>
        ${assurance || demo ? `<div class="corner-badges">${assurance}${demo}</div>` : ""}
        <div class="pbody">
          <a class="pname stretch" href="/product-detail.html?id=${encodeURIComponent(id)}"
             ${strategy ? `data-rec-click="${id}" data-rec-strategy="${esc(strategy)}"` : ""}>${esc(name)}</a>
          <div class="pseller">${esc(product.seller_name || "")}</div>
          ${rating > 0
            ? `<div class="pmeta"><span class="stars">★</span> ${rating.toFixed(1)}
                 ${product.rating_count ? `<span class="faint">(${fmt.compact(product.rating_count)})</span>` : ""}</div>`
            : ""}
          ${reason ? `<div class="small muted clamp-2">${esc(reason)}</div>` : ""}
          <div class="pprice">${price}</div>
        </div>
        ${showQuickAdd
          ? `<button class="btn small quickadd" data-add="${id}" data-name="${esc(name)}">Add</button>`
          : ""}
      </article>`;
  },

  /** Report clicks on recommended items, so CTR has a numerator.
   *
   * A click-through rate needs both halves: the impression is logged by the
   * server when the strip is built, and this logs the click. Without it the
   * denominator grows and the numerator never does, which is why the figure
   * read 0% no matter how much the site was used.
   *
   * sendBeacon because the click is navigating away - a normal fetch would be
   * cancelled mid-flight. It is fire-and-forget on purpose: a failed metric
   * must never interrupt a shopper going to a product.
   */
  bindRecClicks(root = document) {
    $$("[data-rec-click]", root).forEach((link) => {
      if (link.dataset.recBound) return;
      link.dataset.recBound = "1";
      link.addEventListener("click", () => {
        const body = JSON.stringify({
          product_id: Number(link.dataset.recClick),
          event: "click",
          strategy: link.dataset.recStrategy,
        });
        try {
          const token = Session.token;
          if (!token) return;
          // sendBeacon cannot set an Authorization header, so fall back to a
          // keepalive fetch, which survives the navigation for small bodies.
          fetch(`${API_BASE}/api/recommendations/feedback`, {
            method: "POST",
            headers: { "Content-Type": "application/json", Authorization: `Bearer ${token}` },
            body,
            keepalive: true,
          }).catch(() => {});
        } catch { /* a metric must never break navigation */ }
      });
    });
  },

  /** Wire up every quick-add button inside `root`. */
  bindQuickAdd(root = document) {
    $$("[data-add]", root).forEach((button) => {
      if (button.dataset.bound) return;
      button.dataset.bound = "1";
      button.addEventListener("click", (e) => {
        e.preventDefault();
        e.stopPropagation();
        Cart.add({ id: Number(button.dataset.add), name: button.dataset.name });
        toast("Added to cart");
      });
    });
  },

  /* --- blockchain --------------------------------------------------------- */
  blockchainCard(tx) {
    if (!tx) {
      return UI.empty({
        title: "Not on the ledger yet",
        text: "This order has no blockchain record. It gets one when payment is confirmed.",
      });
    }
    const verified = tx.status === "CONFIRMED";
    return `
      <div class="stack">
        <div class="spread">
          <div class="cluster">
            <span class="badge ${verified ? "green" : "amber"}">
              ${verified ? ICON.check + " Verified on chain" : esc(tx.status)}</span>
          </div>
          <span class="small muted">${fmt.dateTime(tx.timestamp)}</span>
        </div>
        <dl class="kv">
          <dt>Transaction</dt><dd><span class="hash">${esc(tx.tx_hash)}</span></dd>
          <dt>Block</dt><dd class="tnum">${tx.block_number ?? "—"}</dd>
          <dt>Contract</dt><dd class="mono small">${esc(tx.contract_address || "—")}</dd>
          <dt>Network</dt><dd>${esc(tx.network)} <span class="faint">· chain ${tx.chain_id}</span></dd>
          <dt>Gas used</dt><dd class="tnum">${tx.gas_used ? fmt.tech(tx.gas_used) : "—"}</dd>
          <dt>Confirmed in</dt><dd>${fmt.seconds(tx.processing_seconds)}</dd>
        </dl>
        ${tx.explorer_url
          ? `<a class="btn secondary small" target="_blank" rel="noopener" href="${esc(tx.explorer_url)}">View on explorer</a>`
          : `<p class="small muted">This is a local development chain, which has no public
               explorer. The record above is read back from the contract itself.</p>`}
      </div>`;
  },

  /* --- states ------------------------------------------------------------- */
  loading(text = "Loading…") {
    return `<div class="empty"><span class="spinner" style="color:var(--brand-700)"></span>
            <p class="mt small muted">${esc(text)}</p></div>`;
  },

  skeletonCards(n = 8) {
    return Array.from({ length: n }, () => `
      <div class="pcard">
        <div class="skeleton thumb"></div>
        <div class="pbody">
          <div class="skeleton line" style="width:88%"></div>
          <div class="skeleton line" style="width:55%"></div>
          <div class="skeleton line" style="width:40%;height:18px;margin-top:10px"></div>
        </div>
      </div>`).join("");
  },

  skeletonLines(n = 4) {
    return Array.from({ length: n }, (_, i) =>
      `<div class="skeleton line" style="width:${100 - i * 9}%;height:16px;margin:14px 0"></div>`).join("");
  },

  empty({ title = "Nothing here yet", text = "", action = "", icon = ICON.box } = {}) {
    return `<div class="empty">
      <div class="ico">${icon}</div>
      <h3>${esc(title)}</h3>
      ${text ? `<p>${esc(text)}</p>` : ""}
      ${action ? `<div class="mt">${action}</div>` : ""}
    </div>`;
  },

  error(text) {
    return `<div class="alert error"><div><strong>Something went wrong.</strong> ${esc(text)}</div></div>`;
  },

  statusBadge(status) {
    const tone = {
      VERIFIED: "green", PENDING: "amber", UNVERIFIED: "grey", REJECTED: "red",
      DELIVERED: "green", COMPLETED: "green", RESOLVED: "green", CONFIRMED: "green",
      CANCELLED: "red", REFUNDED: "red", FRAUD_FLAGGED: "red", FAILED: "red",
      OPEN: "amber", UNDER_REVIEW: "amber", AWAITING_PAYMENT: "amber", PENDING_PAYMENT: "amber",
    }[status] || "grey";
    return `<span class="badge ${tone}">${esc(String(status).replaceAll("_", " ").toLowerCase())}</span>`;
  },
};

/* ------------------------------------------------------------------- charts */
function barChart(values, labels, { formatter = (v) => v } = {}) {
  const max = Math.max(1, ...values);
  return `
    <div class="bars">
      ${values.map((v, i) =>
        `<div class="bar" style="height:${Math.max(2, (v / max) * 100)}%"
              title="${esc(labels[i])}: ${esc(formatter(v))}"><i>${esc(labels[i])}</i></div>`).join("")}
    </div>
    <div style="height:26px"></div>`;
}

/* --------------------------------------------------------- chain status pip */
async function renderChainStatus(selector) {
  const host = $(selector);
  if (!host) return null;
  try {
    const status = await api("/api/blockchain/status", { auth: false });
    host.innerHTML = `
      <span class="netpill ${status.connected ? "on" : ""}">
        <span class="pip"></span>
        ${status.connected
          ? `Network live · ${esc(status.network)} · block ${status.latest_block ?? "?"}`
          : "Settlement network offline"}
      </span>`;
    if (!status.connected) host.title = status.message;
    return status;
  } catch {
    host.innerHTML = `<span class="netpill"><span class="pip"></span> Settlement network offline</span>`;
    return null;
  }
}

/* Back-compatible alias for pages that still call the old name. */
const renderNavbar = renderHeader;

document.addEventListener("DOMContentLoaded", () => {
  renderHeader();
  renderFooter();
});


/* ---- UI polish layer -------------------------------------------------------
   Purely presentational. Nothing below reads or writes application state, calls
   the API, or touches the wallet - so it cannot affect checkout, authentication
   or anything on chain. It is appended rather than woven in for exactly that
   reason: it can be deleted in one block.

   Two behaviours:
     1. the app bar gains a border and a shadow once the page has scrolled
     2. content fades up as it enters the viewport

   The reveal is built so that a failure leaves content VISIBLE. Elements are
   only hidden if IntersectionObserver exists to show them again, and a timer
   releases everything regardless after 1.2s. A page must never end up blank
   because an animation did not fire.
-------------------------------------------------------------------------- */
(function uiPolish() {
  "use strict";

  const reduced = window.matchMedia
    && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* -- 1. app bar elevation on scroll -------------------------------------- */
  function bindAppbar() {
    const bar = document.querySelector(".appbar");
    if (!bar) return;
    let ticking = false;
    const sync = () => {
      bar.classList.toggle("scrolled", window.scrollY > 8);
      ticking = false;
    };
    sync();
    window.addEventListener("scroll", () => {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(sync);
    }, { passive: true });
  }

  /* -- 2. reveal on scroll -------------------------------------------------- */
  // Blocks worth animating. Deliberately conservative: big structural pieces
  // only, never individual words, table rows or form fields - a form whose
  // inputs fade in one at a time is a form that feels broken.
  const REVEAL = [
    ".section > .container > *",
    ".page > .container > *",
    ".page-tight > .container > *",
    ".container > .section-head",
    ".container > .grid-products > *",
    ".band-dark > .container > *",
  ].join(",");

  function bindReveal() {
    if (reduced || !("IntersectionObserver" in window)) return;

    const seen = new Set();
    const targets = [];
    document.querySelectorAll(REVEAL).forEach((el) => {
      // Skip anything already positioned, animated or fixed - adding a
      // transform to those is how layouts break.
      if (el.hasAttribute("data-reveal") || seen.has(el)) return;
      const cs = getComputedStyle(el);
      if (cs.position === "fixed" || cs.position === "sticky") return;
      if (el.closest(".modal, .sheet, .drawer, .appbar")) return;
      seen.add(el);
      targets.push(el);
    });
    if (!targets.length) return;

    targets.forEach((el, i) => {
      el.setAttribute("data-reveal", "");
      // Stagger only within the first few; beyond that the delay is longer
      // than the attention it buys.
      el.style.setProperty("--reveal-delay", Math.min(i, 5) * 55 + "ms");
    });

    const io = new IntersectionObserver((entries) => {
      entries.forEach((e) => {
        if (!e.isIntersecting) return;
        e.target.classList.add("in");
        io.unobserve(e.target);
      });
    }, { rootMargin: "0px 0px -8% 0px", threshold: 0.04 });

    targets.forEach((el) => io.observe(el));

    // Failsafe. If anything above misbehaves, everything becomes visible.
    window.setTimeout(() => {
      targets.forEach((el) => el.classList.add("in"));
    }, 1200);
  }

  function init() {
    try { bindAppbar(); } catch (err) { /* presentation only; never block */ }
    try { bindReveal(); } catch (err) {
      document.querySelectorAll("[data-reveal]").forEach((el) => el.classList.add("in"));
    }
  }

  // The header is injected by renderHeader() on DOMContentLoaded, so this runs
  // just after it on the same tick ordering.
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", () => setTimeout(init, 0));
  } else {
    setTimeout(init, 0);
  }
})();
