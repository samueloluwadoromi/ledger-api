# Ledger API

A double-entry ledger REST API that never loses, invents or double-charges a cent, even when
requests are retried or arrive at the same moment.

**Live demo:** <https://samuel-ledger-api.fastapicloud.dev/> (web page) and
<https://samuel-ledger-api.fastapicloud.dev/docs> (interactive API docs)

> Free tier: the first request after idle may take a few seconds.
> Demo data resets and reseeds on restart.

![Sending the same $5.00 transfer twice returns the same transfer id, and Alice is charged only once](demo.gif)

## What it demonstrates

- **Double entry:** every transfer writes two entries that cancel out, so the whole ledger always
  sums to zero. `GET /invariants` proves it.
- **No overdrafts under load:** with $100.00 in an account, 50 simultaneous $5.00 transfers give
  exactly 20 successes and 30 refusals.
- **Safe retries:** repeating a request with the same `Idempotency-Key` returns the original
  response and moves no money.
- **All or nothing:** a transfer, its entries and its idempotency record are saved together or not
  at all.

Built with Python 3.12, FastAPI, Pydantic and SQLite through Python's built-in `sqlite3`. No ORM and
no database server. The web page is plain HTML, CSS and JavaScript served by the same app, with no
build step and no npm packages.

## Quickstart

You need Python 3.12. Run these commands from the project folder.

**macOS / Linux**

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

**Windows (PowerShell)**

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m uvicorn app.main:app --reload
```

Open <http://127.0.0.1:8000> for the web page, or <http://127.0.0.1:8000/docs> for the API docs.
The first start creates `ledger.db` with five demo accounts
(`alice`, `bob`, `carol`, `merchant_co` and `city_utilities`) and 15 sample transfers. To start over,
stop the server and delete `ledger.db`. To keep the database somewhere else, set the
`LEDGER_DB_PATH` environment variable.

## The web page

The page at `/` uses only the public API, so it works the same way any other client would.

- **Accounts:** a list with balances and the total held, and a button to create a new account.
  Choosing an account shows its balance and activity. Its address ends in `#alice`, so a link
  opens the same account.
- **Send money and Add money** open a short form. Amounts are typed in dollars, such as `12.50`, or
  chosen from quick amounts, and are sent as whole cents. The page refuses fractions of a cent
  before sending, and takes its upper limit from the API's own schema, so the two cannot disagree.
  Refusals are explained in plain words, such as "Not enough money. Alice has $18.16 available."
- **Receipt:** the amount, who paid whom, and the transfer id with a copy button.
- **Safe retries:** each payment gets a random `Idempotency-Key`. If the connection drops or the
  server is busy, the page keeps the key, so pressing Send again retries the same request and
  cannot charge twice. **Send the same request again** on the receipt shows this on purpose: the
  server returns the original transfer and no money moves.
- **Activity:** an account's entries grouped by day, with who was paid or who paid, the note, and
  the time in your own time zone. Older activity loads 50 entries at a time.
- **The books balance:** the badge at the top checks `GET /invariants` after every change.
- Light and dark themes follow the device. Forms open as a sheet from the bottom on phones. Every
  control works with a keyboard, and the page passes automated WCAG 2.2 AA checks.

Server text is always written as text, never as HTML. The page is sent with a strict
`Content-Security-Policy` that allows only its own files and this API.

## Try it with curl

With the server running, use a second terminal. On Windows, use Git Bash or the `/docs` page.

**1. Deposit $50.00 to Alice**

```bash
curl -i http://127.0.0.1:8000/deposits \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: readme-deposit-1" \
  -d '{"to_account": "alice", "amount_cents": 5000}'
```

**2. Transfer $15.00 from Alice to Bob**

```bash
curl -i http://127.0.0.1:8000/transfers \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: readme-transfer-1" \
  -d '{"from_account": "alice", "to_account": "bob", "amount_cents": 1500}'
```

**3. Retry the same transfer, as an app would after losing its connection**

```bash
curl -i http://127.0.0.1:8000/transfers \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: readme-transfer-1" \
  -d '{"from_account": "alice", "to_account": "bob", "amount_cents": 1500}'
```

The retry returns the same transfer `id` with an `idempotent-replayed: true` header, and Alice is
charged once. Check with `curl http://127.0.0.1:8000/accounts/alice`.

## API

| Method and path | Purpose |
|---|---|
| `GET /` | The web page |
| `GET /accounts` | List accounts with balances |
| `POST /accounts` | Create an account |
| `GET /accounts/{id}` | One account and its balance |
| `GET /accounts/{id}/entries` | Account history, newest first, with the other account and the note |
| `POST /transfers` | Move money (needs `Idempotency-Key`) |
| `GET /transfers/{id}` | One transfer |
| `POST /deposits` | Add money from `external_funding` (needs `Idempotency-Key`) |
| `GET /invariants` | Prove that all entries sum to zero |
| `GET /health` | Service status |

Every error has the same shape:

```json
{"error": {"code": "insufficient_funds", "message": "Account 'bob' has 15800 cents available, but the transfer needs 20000."}}
```

## Design decisions & tradeoffs

**Money is integer cents.** Floats cannot represent most decimal amounts exactly, so they drift.
The API rejects `10.5`, `5.0` and `"5"`, and SQLite `STRICT` tables refuse to store a fraction. One
transfer is limited to $1,000,000.00.

**Balances are derived, not stored.** A balance is the sum of an account's entries, so it cannot
disagree with the history. The cost is that reading a balance takes longer as an account's history
grows. An index covers the sum, and a busy system would add periodic balance snapshots.

**Writes use `BEGIN IMMEDIATE`.** It takes the write lock before the balance is read, so requests take
turns and each one sees the latest balance. With no transaction, two requests could both see enough
money and both spend it. With a plain `BEGIN`, SQLite would refuse the second one with an error
instead of letting it wait. The tradeoff is that only one write runs at a time. A request that waits
more than 5 seconds gets a `503`, and nothing is saved.

**Idempotency records commit with the transfer.** There is no moment when one exists without the
other.

- The request is compared by a hash of the endpoint and the validated body, so JSON spacing and field
  order don't matter.
- Refusals such as `insufficient_funds` are stored and replayed too. A new attempt needs a new key.
- Invalid requests and server errors are not stored, so the same key can be used again.
- Keys never expire, which is the safest choice but lets the table grow. A larger system would
  delete old keys on a schedule.
- Keys are shared by all callers because there are no logins. With authentication, each customer
  would have a separate set.

**SQLite, because one process and one file are enough here.** It provides real transactions at no
cost and with nothing to install. In PostgreSQL:

- `SELECT ... FOR UPDATE` on the sending account would replace the database-wide lock, so transfers
  from different accounts could run in parallel.
- Transfers that lock both accounts would lock them in a fixed order to avoid deadlocks.
- The unique constraint on the idempotency key would settle races between simultaneous retries.

**The hosted demo forgets.** Its database is a local file that is not kept across restarts, so the
demo reseeds itself. It also runs as a single copy, because each copy would have its own database.
Real use needs persistent storage.

### Out of scope

Authentication and currency exchange. Accounts can be created in other currencies, but
the only funding account is in USD, so only USD accounts can receive deposits. The public demo has no
logins: anyone can create accounts and move its pretend money.

### Next steps

Reversals and refunds, as new opposite transfers rather than edits to history. Then authentication
with separate idempotency keys for each customer, and balance snapshots.

## Run the tests

**macOS / Linux**, with the virtual environment active:

```bash
ruff check .
pytest -q
node --test tests/money.test.mjs
```

**Windows (PowerShell)**

```powershell
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m pytest -q
node --test tests/money.test.mjs
```

The last command tests the web page's amount parsing and needs Node.js 24, with no packages to
install. Each test uses its own temporary database. GitHub Actions runs the same three checks on every push and
pull request.

## Deploy for free

The demo runs on [FastAPI Cloud](https://fastapicloud.com)'s free Hobby plan, with no database service
and no environment variables.

1. Create an app from this GitHub repository and leave **Root Directory** empty.
2. Under **Compute > Autoscaling**, set **Maximum replicas** to 1, so every visitor sees the same
   database.
3. Under **Deployments**, choose **Deploy latest commit**. Later pushes to `main` deploy automatically.

## License

[MIT](LICENSE)
