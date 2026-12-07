// The ledger's web page. It only calls the public API, the same one documented at /docs.
// Every value from the server is written with textContent, never as HTML.

import { currencySymbol, formatCents, parseAmountToCents } from "./money.js";

const ACCOUNTS_PAGE_SIZE = 200; // The API's largest page.
const HISTORY_PAGE_SIZE = 50;
const AVATAR_HUES = 8; // Matches the .hue-0 to .hue-7 classes in style.css.
const TOAST_MILLISECONDS = 2600;

const element = (id) => document.getElementById(id);
const dayFormat = new Intl.DateTimeFormat(undefined, {
  weekday: "long",
  month: "long",
  day: "numeric",
});
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

const state = {
  accounts: [],
  hasMoreAccounts: false,
  // Read from the API's own schema at start-up, so the page and the server share one limit.
  maxAmountCents: Number.MAX_SAFE_INTEGER,
  selectedId: null,
  historyAccountId: null,
  historyBeforeId: null,
  historyLastDay: null,
  // The money request waiting for an answer. It keeps its key until the server answers, so
  // pressing Send again after a lost connection retries it instead of creating a second one.
  pendingRequest: null,
  // The last request the server answered, for the "send the same request again" button.
  answeredRequest: null,
};

// ---- API -------------------------------------------------------------------------------------

class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

class NoAnswerError extends Error {}

async function callApi(path, { method = "GET", body, idempotencyKey } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (idempotencyKey !== undefined) headers["Idempotency-Key"] = idempotencyKey;
  let response;
  try {
    response = await fetch(path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch {
    throw new NoAnswerError("The server could not be reached.");
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    throw new ApiError(
      response.status,
      data?.error?.code ?? "unknown",
      data?.error?.message ?? `The server answered with status ${response.status}.`,
    );
  }
  return { data, replayed: response.headers.get("Idempotent-Replayed") === "true" };
}

// ---- Small helpers ---------------------------------------------------------------------------

function setMessage(target, text, tone = "") {
  target.textContent = text;
  target.dataset.tone = tone;
}

function accountById(accountId) {
  return state.accounts.find((account) => account.id === accountId);
}

function ordinaryAccounts() {
  return state.accounts.filter((account) => !account.allow_negative);
}

function fundingAccountId() {
  return state.accounts.find((account) => account.allow_negative)?.id;
}

function initials(name) {
  // Letters and digits only, so a name like "<b>Eve</b>" still gets "EV".
  const words = name.match(/[\p{L}\p{N}]+/gu) ?? [];
  const letters = words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? "?").slice(0, 2);
  return letters.toUpperCase();
}

function hueFor(accountId) {
  let hash = 0;
  for (const character of accountId) hash = (hash * 31 + character.codePointAt(0)) >>> 0;
  return hash % AVATAR_HUES;
}

function paintAvatar(target, accountId, name) {
  target.textContent = initials(name);
  target.className = target.className.replace(/\bhue-\d\b/g, "").trim();
  target.classList.add("avatar", `hue-${hueFor(accountId)}`);
}

function makeAvatar(accountId, name) {
  const avatar = document.createElement("span");
  avatar.setAttribute("aria-hidden", "true");
  paintAvatar(avatar, accountId, name);
  return avatar;
}

let toastTimer;
function showToast(text) {
  const toast = element("toast");
  toast.textContent = text;
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toast.hidden = true;
  }, TOAST_MILLISECONDS);
}

async function copyText(text, what) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(`${what} copied`);
  } catch {
    showToast(`Could not copy. Select the ${what.toLowerCase()} and copy it instead.`);
  }
}

// ---- Start-up limits and the invariant -------------------------------------------------------

async function loadAmountLimit() {
  try {
    const { data } = await callApi("/openapi.json");
    const maximum = data.components.schemas.TransferCreate.properties.amount_cents.maximum;
    if (Number.isSafeInteger(maximum)) state.maxAmountCents = maximum;
  } catch {
    // The server still enforces its limit. The page just cannot warn about it in advance.
  }
}

async function loadInvariant() {
  const pill = element("invariant");
  const text = element("invariant-text");
  try {
    const { data } = await callApi("/invariants");
    pill.dataset.tone = data.ok ? "good" : "bad";
    text.textContent = data.ok
      ? "Books balanced"
      : `Books off by ${formatCents(data.sum_of_all_entries, "USD")}`;
    pill.title = data.ok ? "Every entry in the ledger adds up to zero." : "";
  } catch {
    pill.dataset.tone = "bad";
    text.textContent = "Could not check the books";
  }
}

// ---- Accounts --------------------------------------------------------------------------------

async function loadAccounts({ more = false } = {}) {
  const status = element("accounts-status");
  const offset = more ? state.accounts.length : 0;
  try {
    const { data } = await callApi(`/accounts?limit=${ACCOUNTS_PAGE_SIZE}&offset=${offset}`);
    state.accounts = more ? state.accounts.concat(data) : data;
    state.hasMoreAccounts = data.length === ACCOUNTS_PAGE_SIZE;
    setMessage(status, "");
  } catch (error) {
    setMessage(status, `Could not load accounts. ${error.message}`, "bad");
  }
  renderAccounts();
}

function renderSummary() {
  const ordinary = ordinaryAccounts();
  const totals = new Map();
  for (const account of ordinary) {
    totals.set(account.currency, (totals.get(account.currency) ?? 0) + account.balance_cents);
  }
  element("total-held").textContent =
    totals.size === 0
      ? formatCents(0, "USD")
      : [...totals].map(([currency, cents]) => formatCents(cents, currency)).join(" · ");
  const more = state.hasMoreAccounts ? "+" : "";
  element("account-count").textContent =
    `${ordinary.length}${more} ${ordinary.length === 1 ? "account" : "accounts"}`;
}

function renderAccounts() {
  renderSummary();
  const items = state.accounts.map((account) => {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "account-item";
    if (account.allow_negative) button.classList.add("system");
    if (account.id === state.selectedId) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => selectAccount(account.id, { focusPanel: true }));

    const text = document.createElement("span");
    text.className = "account-text";
    const name = document.createElement("span");
    name.className = "account-name";
    name.textContent = account.name;
    const detail = document.createElement("span");
    detail.className = "account-detail";
    detail.textContent = account.allow_negative ? "Funding source" : account.id;
    text.append(name, detail);

    const balance = document.createElement("span");
    balance.className = "account-balance";
    balance.textContent = formatCents(account.balance_cents, account.currency);

    button.append(makeAvatar(account.id, account.name), text, balance);
    item.append(button);
    return item;
  });
  element("account-list").replaceChildren(...items);
  element("accounts-more").hidden = !state.hasMoreAccounts;

  // Money moves between ordinary accounts. The funding account is reached through Deposit.
  const ordinary = ordinaryAccounts();
  fillSelect(element("from-account"), ordinary);
  fillSelect(element("to-account"), ordinary);
  renderHero();
}

function fillSelect(select, accounts) {
  const previous = select.value;
  const options = accounts.map(
    (account) =>
      new Option(
        `${account.name} · ${formatCents(account.balance_cents, account.currency)}`,
        account.id,
      ),
  );
  select.replaceChildren(...options);
  if (accounts.some((account) => account.id === previous)) select.value = previous;
}

function renderHero() {
  const account = accountById(state.selectedId);
  const actions = document.querySelector(".hero-actions");
  if (account === undefined) {
    element("account-name").textContent = state.accounts.length ? "Choose an account" : "—";
    element("account-id").textContent = "";
    element("copy-account-id").hidden = true;
    element("account-balance").textContent = "—";
    actions.hidden = true;
    return;
  }
  paintAvatar(element("account-avatar"), account.id, account.name);
  element("account-name").textContent = account.name;
  element("account-id").textContent = account.id;
  element("copy-account-id").hidden = false;
  element("account-balance").textContent = formatCents(account.balance_cents, account.currency);
  element("account-balance").dataset.negative = String(account.balance_cents < 0);
  document.querySelector(".hero .eyebrow").textContent = account.allow_negative
    ? "Funding source · every deposit is paid from here"
    : "Available balance";
  actions.hidden = account.allow_negative;
  document.title = `${account.name} · Ledger`;
}

function selectAccount(accountId, { focusPanel = false } = {}) {
  if (accountById(accountId) === undefined) return;
  state.selectedId = accountId;
  if (decodeURIComponent(location.hash.slice(1)) !== accountId) {
    history.replaceState(null, "", `#${encodeURIComponent(accountId)}`);
  }
  for (const button of document.querySelectorAll(".account-item")) button.removeAttribute("aria-current");
  const index = state.accounts.findIndex((account) => account.id === accountId);
  document.querySelectorAll(".account-item")[index]?.setAttribute("aria-current", "true");
  renderHero();
  loadHistory();
  if (focusPanel) {
    const panel = element("account-panel");
    panel.focus({ preventScroll: true });
    if (window.matchMedia("(max-width: 860px)").matches) {
      panel.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }
}

// ---- New account -----------------------------------------------------------------------------

function openNewAccount() {
  element("account-form").reset();
  setMessage(element("account-error"), "");
  element("account-name-input").removeAttribute("aria-invalid");
  element("account-dialog").showModal();
}

async function createAccount(event) {
  event.preventDefault();
  const nameInput = element("account-name-input");
  const errorLine = element("account-error");
  const button = element("account-form").querySelector('button[type="submit"]');
  const name = nameInput.value.trim();
  if (name === "") {
    nameInput.setAttribute("aria-invalid", "true");
    setMessage(errorLine, "Enter a name for the account.");
    nameInput.focus();
    return;
  }
  nameInput.removeAttribute("aria-invalid");
  button.disabled = true;
  try {
    const { data } = await callApi("/accounts", { method: "POST", body: { name } });
    await loadAccounts();
    element("account-dialog").close();
    selectAccount(data.id);
    showToast(`${data.name} is ready. Add money to get started.`);
  } catch (error) {
    setMessage(errorLine, error.message);
  } finally {
    button.disabled = false;
  }
}

// ---- Moving money ----------------------------------------------------------------------------

function selectedKind() {
  return element("money-form").elements.kind.value;
}

function updateKind() {
  const isTransfer = selectedKind() === "transfer";
  element("from-field").hidden = !isTransfer;
  element("swap-accounts").hidden = !isTransfer;
  element("from-account").required = isTransfer;
  element("money-title").textContent = isTransfer ? "Send money" : "Add money";
  element("money-submit").textContent = isTransfer ? "Send" : "Add money";
  setMessage(element("money-error"), "");
  updateCurrencySymbol();
}

function updateCurrencySymbol() {
  const account = accountById(element("to-account").value);
  element("currency-symbol").textContent = currencySymbol(account?.currency ?? "USD");
}

function openMoneyDialog(kind) {
  const dialog = element("money-dialog");
  showForm();
  // After a lost connection the form keeps its values, so pressing Send retries the same key.
  if (state.pendingRequest === null) {
    element("money-form").reset();
    element("amount").removeAttribute("aria-invalid");
    const ordinary = ordinaryAccounts();
    const selected = ordinary.some((account) => account.id === state.selectedId)
      ? state.selectedId
      : ordinary[0]?.id;
    element(kind === "transfer" ? "kind-transfer" : "kind-deposit").checked = true;
    if (kind === "transfer") {
      element("from-account").value = selected ?? "";
      const other = ordinary.find((account) => account.id !== selected);
      if (other) element("to-account").value = other.id;
    } else {
      element("to-account").value = selected ?? "";
    }
    updateKind();
  }
  dialog.showModal();
  element("amount").focus();
}

function showForm() {
  element("money-form").hidden = false;
  element("receipt").hidden = true;
}

function isSameRequest(first, second) {
  return first.path === second.path && JSON.stringify(first.body) === JSON.stringify(second.body);
}

function moveMoney(event) {
  event.preventDefault();
  const amountInput = element("amount");
  const errorLine = element("money-error");
  const amountCents = parseAmountToCents(amountInput.value, state.maxAmountCents);
  if (amountCents === null) {
    amountInput.setAttribute("aria-invalid", "true");
    const limit = (state.maxAmountCents / 100).toLocaleString("en-US");
    setMessage(errorLine, `Enter an amount from 0.01 to ${limit}, with at most two decimals.`);
    amountInput.focus();
    return;
  }
  amountInput.removeAttribute("aria-invalid");

  const isTransfer = selectedKind() === "transfer";
  const body = { to_account: element("to-account").value, amount_cents: amountCents };
  if (isTransfer) {
    body.from_account = element("from-account").value;
    if (body.from_account === body.to_account) {
      setMessage(errorLine, "Choose two different accounts.");
      element("to-account").focus();
      return;
    }
  }
  const description = element("description").value.trim();
  if (description !== "") body.description = description;
  const request = { path: isTransfer ? "/transfers" : "/deposits", body };

  // A changed form is a new request and gets a new key. An unchanged one retries the old key.
  if (state.pendingRequest === null || !isSameRequest(state.pendingRequest, request)) {
    state.pendingRequest = { ...request, idempotencyKey: crypto.randomUUID() };
  }
  send(state.pendingRequest);
}

async function send(request) {
  const errorLine = element("money-error");
  const submit = element("money-submit");
  const repeat = element("money-repeat");
  const submitLabel = submit.textContent;
  submit.disabled = true;
  repeat.disabled = true;
  submit.textContent = "Sending…";
  setMessage(errorLine, "");
  try {
    const { data, replayed } = await callApi(request.path, {
      method: "POST",
      body: request.body,
      idempotencyKey: request.idempotencyKey,
    });
    state.pendingRequest = null;
    state.answeredRequest = request;
    await refreshAfterMove();
    showReceipt(data, replayed);
  } catch (error) {
    if (error instanceof NoAnswerError || error.status >= 500) {
      // Nothing was confirmed. Keep the key, so pressing Send again cannot charge twice.
      setMessage(
        errorLine,
        `${error.message} The money may not have moved. Press ${submitLabel} again to retry ` +
          "safely: it reuses the same key, so you can never be charged twice.",
      );
    } else {
      // A definite answer, such as not enough money. A new attempt will use a new key.
      state.pendingRequest = null;
      setMessage(errorLine, friendlyRefusal(error, request.body));
    }
  } finally {
    submit.disabled = false;
    repeat.disabled = false;
    submit.textContent = submitLabel;
  }
}

// The API's messages are written for developers, in cents. These say the same for people.
function friendlyRefusal(error, body) {
  const sender = accountById(body.from_account);
  const receiver = accountById(body.to_account);
  switch (error.code) {
    case "insufficient_funds":
      return sender
        ? `Not enough money. ${sender.name} has ${formatCents(sender.balance_cents, sender.currency)} available.`
        : "Not enough money in the sending account.";
    case "currency_mismatch":
      return sender && receiver
        ? `${sender.name} holds ${sender.currency} and ${receiver.name} holds ${receiver.currency}. Money can only move between accounts in the same currency.`
        : "Money can only move between accounts in the same currency.";
    case "same_account":
      return "Choose two different accounts.";
    case "account_not_found":
      return "That account no longer exists. Refresh the page to see the current accounts.";
    default:
      return error.message;
  }
}

function showReceipt(transfer, replayed) {
  const isDeposit = transfer.from_account === fundingAccountId();
  const currency = accountById(transfer.to_account)?.currency ?? "USD";
  const nameOf = (accountId) => accountById(accountId)?.name ?? accountId;
  element("receipt-title").textContent = replayed
    ? "Already done"
    : isDeposit
      ? "Money added"
      : "Money sent";
  element("receipt-amount").textContent = formatCents(transfer.amount_cents, currency);
  element("receipt-route").textContent = isDeposit
    ? `Deposited to ${nameOf(transfer.to_account)}`
    : `${nameOf(transfer.from_account)} → ${nameOf(transfer.to_account)}` +
      (transfer.description ? ` · ${transfer.description}` : "");
  element("receipt-id").textContent = transfer.id;
  element("receipt-replay").textContent = replayed
    ? "The server recognised this request and returned the original transfer. No money moved this time."
    : "";
  element("receipt").dataset.replayed = String(replayed);
  element("money-form").hidden = true;
  element("receipt").hidden = false;
  element("receipt-title").focus();
}

async function refreshAfterMove() {
  await Promise.all([loadAccounts(), loadInvariant()]);
  await loadHistory();
}

// ---- History ---------------------------------------------------------------------------------

function skeletonRows(count) {
  return Array.from({ length: count }, () => {
    const row = document.createElement("div");
    row.className = "history-row skeleton";
    row.setAttribute("aria-hidden", "true");
    return row;
  });
}

async function loadHistory({ more = false } = {}) {
  const accountId = state.selectedId;
  const status = element("history-status");
  const list = element("history-list");
  if (accountId === null) return;
  if (!more || accountId !== state.historyAccountId) {
    state.historyAccountId = accountId;
    state.historyBeforeId = null;
    state.historyLastDay = null;
    if (list.childElementCount === 0) list.replaceChildren(...skeletonRows(4));
  }
  const query = new URLSearchParams({ limit: String(HISTORY_PAGE_SIZE) });
  if (state.historyBeforeId !== null) query.set("before_id", String(state.historyBeforeId));
  try {
    const { data } = await callApi(
      `/accounts/${encodeURIComponent(accountId)}/entries?${query}`,
    );
    // Another account was chosen while this page loaded.
    if (accountId !== state.historyAccountId) return;
    if (state.historyBeforeId === null) list.replaceChildren();
    const currency = accountById(accountId)?.currency ?? "USD";
    for (const entry of data) {
      const day = new Date(entry.created_at).toDateString();
      if (day !== state.historyLastDay) {
        list.append(dayHeading(entry.created_at));
        state.historyLastDay = day;
      }
      list.append(historyRow(entry, currency));
    }
    if (data.length > 0) state.historyBeforeId = data[data.length - 1].id;
    element("history-more").hidden = data.length < HISTORY_PAGE_SIZE;
    setMessage(
      status,
      list.childElementCount === 0 ? "No activity yet. Add money to get started." : "",
    );
  } catch (error) {
    if (accountId !== state.historyAccountId) return;
    if (state.historyBeforeId === null) list.replaceChildren();
    setMessage(status, `Could not load the activity. ${error.message}`, "bad");
  }
}

function dayHeading(timestamp) {
  const date = new Date(timestamp);
  const today = new Date();
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const heading = document.createElement("h3");
  heading.className = "day";
  if (date.toDateString() === today.toDateString()) heading.textContent = "Today";
  else if (date.toDateString() === yesterday.toDateString()) heading.textContent = "Yesterday";
  else heading.textContent = dayFormat.format(date);
  return heading;
}

function historyRow(entry, currency) {
  const isIncoming = entry.amount_cents > 0;
  const isDeposit = entry.counterparty_account === fundingAccountId();
  const row = document.createElement("div");
  row.className = "history-row";

  const text = document.createElement("div");
  text.className = "history-text";
  const title = document.createElement("p");
  title.className = "history-title";
  title.textContent = isDeposit && isIncoming ? "Deposit" : entry.counterparty_name;
  const subtitle = document.createElement("p");
  subtitle.className = "history-subtitle";
  const time = document.createElement("time");
  time.dateTime = entry.created_at;
  time.textContent = timeFormat.format(new Date(entry.created_at));
  const direction = isDeposit && isIncoming ? "Added" : isIncoming ? "Received" : "Sent";
  subtitle.append(`${direction} · `, time);
  if (entry.description) subtitle.append(` · ${entry.description}`);
  subtitle.title = entry.transfer_id;
  text.append(title, subtitle);

  const amount = document.createElement("p");
  amount.className = `history-amount ${isIncoming ? "incoming" : "outgoing"}`;
  // The sign is written out, so the direction never depends on colour alone.
  amount.textContent = `${isIncoming ? "+" : "−"}${formatCents(Math.abs(entry.amount_cents), currency)}`;

  row.append(makeAvatar(entry.counterparty_account, entry.counterparty_name), text, amount);
  return row;
}

// ---- Wiring ----------------------------------------------------------------------------------

function wireDialogs() {
  for (const dialog of document.querySelectorAll("dialog")) {
    for (const close of dialog.querySelectorAll("[data-close]")) {
      close.addEventListener("click", () => dialog.close());
    }
    // A click on the dimmed backdrop lands on the dialog itself.
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  }
  element("money-dialog").addEventListener("close", () => {
    if (state.pendingRequest === null) showForm();
    element(state.selectedId ? "open-send" : "open-new-account").focus();
  });
}

async function start() {
  wireDialogs();
  element("open-new-account").addEventListener("click", openNewAccount);
  element("account-form").addEventListener("submit", createAccount);
  element("open-send").addEventListener("click", () => openMoneyDialog("transfer"));
  element("open-deposit").addEventListener("click", () => openMoneyDialog("deposit"));
  element("money-form").addEventListener("submit", moveMoney);
  element("money-form").addEventListener("change", (event) => {
    if (event.target.name === "kind") updateKind();
    if (event.target.id === "to-account") updateCurrencySymbol();
  });
  // Typing a correction clears the old complaint about it.
  element("money-form").addEventListener("input", (event) => {
    event.target.removeAttribute("aria-invalid");
    setMessage(element("money-error"), "");
  });
  element("account-form").addEventListener("input", (event) => {
    event.target.removeAttribute("aria-invalid");
    setMessage(element("account-error"), "");
  });
  element("swap-accounts").addEventListener("click", () => {
    const from = element("from-account");
    const to = element("to-account");
    [from.value, to.value] = [to.value, from.value];
    updateCurrencySymbol();
  });
  for (const chip of document.querySelectorAll(".chip")) {
    chip.addEventListener("click", () => {
      element("amount").value = chip.dataset.amount;
      element("amount").removeAttribute("aria-invalid");
      setMessage(element("money-error"), "");
      element("amount").focus();
    });
  }
  element("money-repeat").addEventListener("click", () => {
    if (state.answeredRequest !== null) send(state.answeredRequest);
  });
  element("receipt-done").addEventListener("click", () => element("money-dialog").close());
  element("copy-receipt-id").addEventListener("click", () =>
    copyText(element("receipt-id").textContent, "Transfer ID"),
  );
  element("copy-account-id").addEventListener("click", () =>
    copyText(state.selectedId, "Account ID"),
  );
  element("accounts-more").addEventListener("click", () => loadAccounts({ more: true }));
  element("history-more").addEventListener("click", () => loadHistory({ more: true }));
  window.addEventListener("hashchange", () => {
    selectAccount(decodeURIComponent(location.hash.slice(1)));
  });

  element("history-list").replaceChildren(...skeletonRows(5));
  await Promise.all([loadAmountLimit(), loadInvariant(), loadAccounts()]);
  const fromLink = decodeURIComponent(location.hash.slice(1));
  const initial = accountById(fromLink) ? fromLink : ordinaryAccounts()[0]?.id;
  if (initial) selectAccount(initial);
  else element("history-list").replaceChildren();
}

start();
