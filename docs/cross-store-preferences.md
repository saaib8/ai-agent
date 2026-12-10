# Cross-store preferences

A shopper's useful preferences kept for good and carried from store to store.
Phase 2 of the shopper profile (CLAUDE.md 19; the same-store record is
docs/same-store-memory-plan.md).

## Who

Only a widget **visitor who proved their email** (emailed-code sign-in,
`Visitor.email_verified_at`). Anonymous visitors, Salla sign-ins (`salla:<id>`,
which differ per store and prove nothing) and store staff keep their per-store
memory only. The same verified email in two stores is one person.

## What travels

Five sections of `ShopperMemory`, each stored as `{"value": ..., "at": <ISO>}`:

| Section | What | What stays in the store |
|---|---|---|
| `first_name` | their first name | |
| `taste` | colours, styles, materials, liked and avoided | |
| `sizes` | sizes they gave per kind | |
| `rooms` | each room as they described it | its designed products, in cart, finished |
| `notes` | about their home and life | the delivery city |

Never the cart, likes, signals, or anything else of one store's.

## Where it lives

The Django backend owns the table, because the ai-agent's database connection
is read-only:

- **`core_shopper_person`** (`core/shopper_preferences/`) holds `email`
  (unique, lower-cased), the `preferences` JSON, `created_at` and
  `updated_at`. It links to `core_visitor` by email. Name, account and
  activity stay on `Visitor`.
- **`GET /api/widgets/preferences/`** is called with the shopper's own widget
  token, which the gateway already forwards on every chat turn. It returns
  their sections, `forgotten_at`, `read_at` (backend clock) and a signed
  `person_ref`. The email never leaves the backend.
- **`DELETE /api/widgets/preferences/`** ("forget everything") is also called
  with the shopper's token, at once.
- **`POST /api/shopper-preferences/save-many/`** is the bulk save. It needs
  no key: each person is named by a `person_ref` the backend signed, which
  is only handed out on a read made with that person's own token, and a ref
  that doesn't verify is refused. It takes up to 500 people, and writes every
  changed row in one transaction and one bulk update. A section is written
  only if it is newer and different.
- The single-person `PUT /api/widgets/preferences/` still exists, but the
  ai-agent no longer uses it.

## A chat turn (ai-agent)

Redis stays the main memory. The database gets one bulk write every few
minutes instead of one write per message.

1. **A new chat starts, or a guest's chat comes into their account.** On its
   first turn - or the first turn after sign-in moved it
   (`POST /v1/sessions/adopt`) - `ChatRuntime.load_session` reads the backend
   once, before the chat loads the store's record. Each section the backend
   keeps carries when it was saved (`at`); it joins this store's Redis record
   thing by thing, the newer word winning (`with_newest`), so a colour this
   store heard later is kept and saved back. The read (time, `person_ref`,
   what the backend held) is kept per store and shopper. Later turns in the
   chat never ask the backend, except:
   - a read that failed (backend down, a bad answer) is asked again after
     `retry_read_after_s` (60 s); nothing is saved for them meanwhile;
   - a "forget everything" the backend has not taken yet (`forget_to_share`
     on the store's record) is told to it on the next turn, then forgotten.
   A shopper the backend keeps nothing for (not email-verified) is asked once
   per chat and never saved.
2. **After every turn** (`persist`), each section the turn changed is stamped
   now and added to a waiting entry in the ai-agent's Redis, one per person.
   Changes from any store or turn meet there, newest per section. A section
   back to the value the backend holds is not kept.
3. **The flush** (`services/preferences_flush.py`, a background task) runs
   every `flush_every_s` (300 s), or sooner once `flush_at_pending` (500)
   people wait. It sends everyone in one request. Before sending, it drops
   sections still equal to what the backend held; a person with nothing left
   is not sent at all.
   - Only one process flushes at a time, using a Redis lock.
   - An entry leaves Redis only after the backend answers for it, and only if
     nothing new arrived meanwhile.
   - If the backend is down, everything waits for the next round.
   - On shutdown, one last flush runs.

Every step is a convenience: a failure is logged, and the turn goes on with
the store's own memory. A change can take up to `flush_every_s` to reach
another store.

## Forget everything

- **At once:** `forget_me` deletes the backend copy and drops the person's
  waiting entry. The backend keeps the time they asked (`_forgotten_at`). It
  counts for 8 days, one past this service's 7-day store copies; after that
  the backend ignores it and drops it at the person's next save. No job clears
  it.
- **Other stores' copies:** a store whose last read is older than the forget
  clears its record when its next chat starts, the same way `forget_me`
  does.
- **Waiting saves:** a waiting entry keeps the earliest read it is based on.
  The backend refuses any save read before the forget
  (`forgotten_since_read`), so nothing from before comes back.
- **A guest's forget, at sign-in:** a guest who said "forget everything" and
  then signs in forgets the account's backend copy too. The chat's first
  turn after sign-in reads the backend, finds the forget waiting
  (`forget_to_share`), deletes the copy and drops the waiting save, and from
  then on saves only what they said after the forget. The backend records the
  forget at the time it is told, not when the guest said it, so other stores
  also drop what was said between the two - more is forgotten, never less.
- **The two clocks** - the backend's `forgotten_at`/`read_at` and the
  ai-agent's section times - are compared directly; both servers keep NTP
  time.

## To switch it on

No `.env` changes are needed. It is on by default, and uses the backend host
the ai-agent already has (`furniture_finder.zory_base_url`).

1. Deploy the backend, which runs migration `0124_shopper_person`.
2. Deploy the ai-agent. If it goes out before the backend, its calls are
   refused, logged and ignored until the backend is live.

To switch it off, set `ZORY_SHOPPER_PREFERENCES__ENABLED=false`.

## Limits

- It runs on chat turns only. A tap-only route (picks, cart sync) neither
  reads nor saves. What those change is saved on the shopper's next chat turn.
- A chat that started before the feature was switched on saves nothing until
  the shopper's next new chat reads the backend.
- Nothing is deleted on a timer: a person's preferences stay until they ask
  to forget everything.
- Phone-verified visitors are not included yet (`Visitor.phone_verified_at`).
  Adding them needs a second identifier.
- An existing chat keeps its own state, as today. Carried preferences reach a
  new chat, and a chat a guest brings into their account at sign-in.
