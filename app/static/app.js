// The ledger's web page. It only calls the public API, the same one documented at /docs.
// Every value from the server is written with textContent, never as HTML.

import { formatCents, parseAmountToCents } from "./money.js";

const ACCOUNTS_PAGE_SIZE = 200; // The API's largest page.
const HISTORY_PAGE_SIZE = 50;

const element = (id) => document.getElementById(id);

const state = {
  accounts: [],
  hasMoreAccounts: false,
  // Read from the API's own schema at start-up, so the page and the server share one limit.
  maxAmountCents: Number.MAX_SAFE_INTEGER,
  historyAccountId: null,
  historyBeforeId: null,
  // The money request waiting for an answer. It keeps its key until the server answers, so
  // pressing Send again after a lost connection retries it instead of creating a second one.
  pendingRequest: null,
  // The last request the server answered, for the "send the same request again" button.
  answeredRequest: null,
};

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

function setMessage(target, text, tone = "") {
  target.textContent = text;
  target.dataset.tone = tone;
}

function accountById(accountId) {
  return state.accounts.find((account) => account.id === accountId);
}

function describeAccount(accountId) {
  const account = accountById(accountId);
  return account ? account.name : accountId;
}

// ---- Start-up limits -------------------------------------------------------------------------

async function loadAmountLimit() {
  try {
    const { data } = await callApi("/openapi.json");
    const maximum = data.components.schemas.TransferCreate.properties.amount_cents.maximum;
    if (Number.isSafeInteger(maximum)) state.maxAmountCents = maximum;
  } catch {
    // The server still enforces its limit. The page just cannot warn about it in advance.
  }
}

// ---- Invariant -------------------------------------------------------------------------------

async function loadInvariant() {
  const target = element("invariant");
  try {
    const { data } = await callApi("/invariants");
    if (data.ok) {
      setMessage(target, "✓ The books balance: all entries add up to zero.", "good");
    } else {
      setMessage(
        target,
        `✗ The books do not balance: entries add up to ${data.sum_of_all_entries} cents.`,
        "bad",
      );
    }
  } catch (error) {
    setMessage(target, `Could not check the books. ${error.message}`, "bad");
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

function renderAccounts() {
  const rows = state.accounts.map((account) => {
    const row = document.createElement("tr");
    const nameCell = document.createElement("td");
    const showHistory = document.createElement("button");
    showHistory.type = "button";
    showHistory.className = "link";
    showHistory.textContent = account.name;
    showHistory.setAttribute("aria-label", `${account.name}: show history`);
    showHistory.addEventListener("click", () => {
      element("history-account").value = account.id;
      loadHistory();
      element("history-heading").scrollIntoView({ behavior: "smooth", block: "start" });
      element("history-account").focus({ preventScroll: true });
    });
    nameCell.append(showHistory);

    const idCell = document.createElement("td");
    const idCode = document.createElement("code");
    idCode.textContent = account.id;
    idCell.append(idCode);
    if (account.allow_negative) {
      const note = document.createElement("span");
      note.className = "hint";
      note.textContent = " (deposits come from here)";
      idCell.append(note);
    }

    const balanceCell = document.createElement("td");
    balanceCell.className = "number";
    balanceCell.textContent = formatCents(account.balance_cents, account.currency);

    row.append(nameCell, idCell, balanceCell);
    return row;
  });
  element("accounts-body").replaceChildren(...rows);
  element("accounts-more").hidden = !state.hasMoreAccounts;

  // Money moves between ordinary accounts. The funding account is reached through Deposit.
  const ordinary = state.accounts.filter((account) => !account.allow_negative);
  fillSelect(element("from-account"), ordinary, true);
  fillSelect(element("to-account"), ordinary, true);
  fillSelect(element("history-account"), state.accounts, false);
}

function fillSelect(select, accounts, showBalance) {
  const previous = select.value;
  const options = accounts.map((account) => {
    const label = showBalance
      ? `${account.name} · ${formatCents(account.balance_cents, account.currency)}`
      : account.name;
    return new Option(label, account.id);
  });
  select.replaceChildren(...options);
  if (accounts.some((account) => account.id === previous)) select.value = previous;
}

async function createAccount(event) {
  event.preventDefault();
  const nameInput = element("account-name");
  const result = element("account-result");
  const button = event.submitter ?? element("account-form").querySelector("button");
  const name = nameInput.value.trim();
  if (name === "") {
    nameInput.setAttribute("aria-invalid", "true");
    setMessage(result, "Enter a name for the account.", "bad");
    nameInput.focus();
    return;
  }
  nameInput.removeAttribute("aria-invalid");
  button.disabled = true;
  try {
    const { data } = await callApi("/accounts", { method: "POST", body: { name } });
    setMessage(result, `Created ${data.name}, id ${data.id}.`, "good");
    nameInput.value = "";
    await loadAccounts();
  } catch (error) {
    setMessage(result, error.message, "bad");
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
  element("from-account").required = isTransfer;
  element("money-submit").textContent = isTransfer ? "Send transfer" : "Make deposit";
  clearMoneyResult();
}

// An old answer next to a different form would describe a request the person is not making.
function clearMoneyResult() {
  setMessage(element("money-result"), "");
  element("money-repeat").hidden = true;
  state.answeredRequest = null;
}

function isSameRequest(first, second) {
  return first.path === second.path && JSON.stringify(first.body) === JSON.stringify(second.body);
}

function moveMoney(event) {
  event.preventDefault();
  const amountInput = element("amount");
  const amountCents = parseAmountToCents(amountInput.value, state.maxAmountCents);
  if (amountCents === null) {
    amountInput.setAttribute("aria-invalid", "true");
    setMessage(
      element("money-result"),
      `Enter an amount from 0.01 to ${(state.maxAmountCents / 100).toLocaleString("en-US")}, with at most two decimal places.`,
      "bad",
    );
    amountInput.focus();
    return;
  }
  amountInput.removeAttribute("aria-invalid");

  const isTransfer = selectedKind() === "transfer";
  const body = { to_account: element("to-account").value, amount_cents: amountCents };
  if (isTransfer) body.from_account = element("from-account").value;
  const description = element("description").value.trim();
  if (description !== "") body.description = description;
  const request = { path: isTransfer ? "/transfers" : "/deposits", body };

  // A changed form is a new request and gets a new key. An unchanged one retries the old key.
  if (state.pendingRequest === null || !isSameRequest(state.pendingRequest, request)) {
    state.pendingRequest = { ...request, idempotencyKey: crypto.randomUUID() };
  }
  send(state.pendingRequest);
}

function describeMove(transfer) {
  const amount = formatCents(transfer.amount_cents, accountById(transfer.to_account)?.currency ?? "USD");
  const from = accountById(transfer.from_account)?.allow_negative
    ? "a deposit"
    : `from ${describeAccount(transfer.from_account)}`;
  return `${amount} ${from} to ${describeAccount(transfer.to_account)}`;
}

async function send(request) {
  const result = element("money-result");
  const submit = element("money-submit");
  const repeat = element("money-repeat");
  submit.disabled = true;
  repeat.disabled = true;
  setMessage(result, "Sending…");
  if (request !== state.answeredRequest) repeat.hidden = true;
  try {
    const { data, replayed } = await callApi(request.path, {
      method: "POST",
      body: request.body,
      idempotencyKey: request.idempotencyKey,
    });
    state.pendingRequest = null;
    state.answeredRequest = request;
    if (replayed) {
      setMessage(
        result,
        `Already done. The server recognised the key and returned the original transfer ${data.id}. No money moved this time.`,
        "good",
      );
    } else {
      setMessage(result, `Sent ${describeMove(data)}. Transfer ${data.id}.`, "good");
      element("amount").value = "";
      element("description").value = "";
    }
    repeat.hidden = false;
    await refreshAfterMove();
  } catch (error) {
    if (error instanceof NoAnswerError || error.status >= 500) {
      // Nothing was confirmed. Keep the key, so pressing Send again cannot charge twice.
      setMessage(
        result,
        `${error.message} The money may not have moved. Press the button again to retry safely: it reuses the same key, so it is never charged twice.`,
        "bad",
      );
    } else {
      // A definite answer, such as not enough money. A new attempt will use a new key.
      state.pendingRequest = null;
      setMessage(result, error.message, "bad");
    }
  } finally {
    submit.disabled = false;
    repeat.disabled = false;
  }
}

async function refreshAfterMove() {
  await Promise.all([loadAccounts(), loadInvariant(), loadHistory()]);
}

// ---- History ---------------------------------------------------------------------------------

async function loadHistory({ more = false } = {}) {
  const accountId = element("history-account").value;
  const status = element("history-status");
  const body = element("history-body");
  if (accountId === "") return;
  if (!more || accountId !== state.historyAccountId) {
    state.historyAccountId = accountId;
    state.historyBeforeId = null;
    body.replaceChildren();
  }
  const query = new URLSearchParams({ limit: String(HISTORY_PAGE_SIZE) });
  if (state.historyBeforeId !== null) query.set("before_id", String(state.historyBeforeId));
  try {
    const { data } = await callApi(
      `/accounts/${encodeURIComponent(accountId)}/entries?${query}`,
    );
    // Another account was chosen while this page loaded.
    if (accountId !== state.historyAccountId) return;
    const currency = accountById(accountId)?.currency ?? "USD";
    body.append(...data.map((entry) => historyRow(entry, currency)));
    state.historyBeforeId = data.length > 0 ? data[data.length - 1].id : state.historyBeforeId;
    element("history-more").hidden = data.length < HISTORY_PAGE_SIZE;
    setMessage(status, body.children.length === 0 ? "No entries yet." : "");
  } catch (error) {
    setMessage(status, `Could not load the history. ${error.message}`, "bad");
  }
}

function historyRow(entry, currency) {
  const row = document.createElement("tr");
  const when = document.createElement("td");
  const time = document.createElement("time");
  time.dateTime = entry.created_at;
  time.textContent = entry.created_at.slice(0, 16).replace("T", " ");
  when.append(time);

  const transfer = document.createElement("td");
  const transferId = document.createElement("code");
  transferId.textContent = entry.transfer_id;
  transfer.append(transferId);

  const amount = document.createElement("td");
  const isIncoming = entry.amount_cents > 0;
  amount.className = `number ${isIncoming ? "incoming" : "outgoing"}`;
  // The sign is written out, so the direction never depends on colour alone.
  amount.textContent = `${isIncoming ? "+" : "−"}${formatCents(Math.abs(entry.amount_cents), currency)}`;

  row.append(when, transfer, amount);
  return row;
}

// ---- Wiring ----------------------------------------------------------------------------------

async function start() {
  element("account-form").addEventListener("submit", createAccount);
  element("money-form").addEventListener("submit", moveMoney);
  element("money-form").addEventListener("change", (event) => {
    if (event.target.name === "kind") updateKind();
  });
  element("money-repeat").addEventListener("click", () => {
    if (state.answeredRequest !== null) send(state.answeredRequest);
  });
  element("accounts-more").addEventListener("click", () => loadAccounts({ more: true }));
  element("history-account").addEventListener("change", () => loadHistory());
  element("history-more").addEventListener("click", () => loadHistory({ more: true }));
  updateKind();

  setMessage(element("accounts-status"), "Loading accounts…");
  await Promise.all([loadAmountLimit(), loadInvariant(), loadAccounts()]);
  const firstOrdinary = state.accounts.find((account) => !account.allow_negative);
  if (firstOrdinary) element("history-account").value = firstOrdinary.id;
  const ordinary = state.accounts.filter((account) => !account.allow_negative);
  if (ordinary.length > 1) element("to-account").value = ordinary[1].id;
  await loadHistory();
}

start();
