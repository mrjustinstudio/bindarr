# Bindarr — Backlog (wait-for-evidence)

A parking lot for items that are **real but not load-bearing yet**.
None of these are blockers; each is "ship when a concrete operator
complaint surfaces or when the underlying scale signal appears."

The bar for moving an item from this file into a real batch:

- A concrete usage report ("X is slow on my N-author library").
- A bug or limit hit in production that one of these items would fix.
- A v3-class scope expansion (multi-instance, scale-out) where the
  item becomes load-bearing.

Items that *don't* clear that bar stay here indefinitely. Bindarr
already has more polish than the operator workflow strictly needs;
the discipline of leaving these on the shelf is the work.

---

## Performance / scale

### Authors / Series / Wanted pagination
**Trigger:** an operator reports the page is slow with their library
size, or the per-row JSON payload exceeds a few MB.

Today every list endpoint returns the full set. Authors lists
typically stay under 5k rows; Wanted at typical operator scale stays
well under 10k. SQLite's per-row cost is small. When this becomes
real, the History pagination shape (Batch O) is the template:
`limit` + `offset` query params, frontend Prev/Next when full
PAGE_SIZE comes back.

### Background task queue
**Trigger:** an operator reports that "Refresh all monitored" or
"Rescan metadata" blocks the API while it runs.

Today these are inline awaits inside FastAPI request handlers. For
typical libraries they finish in seconds. A real queue (Dramatiq,
RQ, custom asyncio) would buy us a non-blocking submit + poll for
status, but the cost is one more service to run.

### Operator-controllable PER_BOOK_DELAY_SECONDS
**Trigger:** Prowlarr rate-limit complaints from operators with high
indexer counts. Currently 1.0 second between per-book Prowlarr calls
in `grab_sweep`.

---

## Observability

### JSON / structured logging behind a flag
**Trigger:** the operator starts shipping Bindarr's logs to a central
collector (Loki, ELK, Splunk).

Today Python logging emits human-readable text. A `LOG_FORMAT=json`
toggle would emit one record per line in JSON. The cost is tuning
which fields end up there; the value zero until logs leave the
container.

### Recent-events panel on Settings
**Trigger:** an operator reports they have no easy way to see "what
just happened" without tailing the Docker log.

Today the operator has Schedules (loop history), Notifications
(notification log), History (grab events), and Activity (active
grabs). Adding a fifth surface that aggregates these would
duplicate. Trigger is "the existing four don't answer the
question."

---

## Discovery & UX polish

### Saved filter views on Wanted
**Trigger:** the operator wants a recurring "everything by Author X
that's still wanted" view and gets tired of re-typing the filter.

Today the Wanted page filters live in URL params, so a bookmark
already works. Saved-views machinery is over-engineering until the
URL-bookmark approach is shown insufficient.

### Per-edition force re-import (distinct from Replace + Rename)
**Trigger:** operator hits a case where Replace and Rename don't
cover. Replace finds a new release; Rename moves to canonical path;
Force re-import would re-run the import pipeline against an existing
file (rebuilding the edition row from disk).

Practically marginal — most "broken Edition" cases are covered by
Audit + Cleanup or by the per-edition path repair shipped earlier.

### History bulk-clean older than N days
**Trigger:** History page becomes unwieldy on an instance that's
been running for years.

History pagination already covers reading the page; bulk-purge would
shrink the underlying table. A maintenance script does this fine
for now.

---

## Provider depth

### LibraryThing real implementation
**Trigger:** LibraryThing's API direction stabilizes post-acquisition
and exposes a usable endpoint for series/sequel/prequel relationships.

Stub was removed in 0.4.0 because it signaled more capability than
existed.

### Hardcover author/volume queries
**Trigger:** the existing google_books / open_library author queries
miss cases that Hardcover's catalog catches.

Today HardcoverProvider implements `get(book_id)` and `search()`
but `author_works()` and `volume_works()` return `[]`.

### Audnexus search-by-name
**Trigger:** Audnexus exposes a free-text search endpoint, or we
build a name → ASIN resolver via Audible's HTML.

Today Audnexus is get-by-ASIN only.

---

## Scope-bound — won't ship

These have been actively considered and the answer is no until the
underlying assumption changes.

- **Multi-user auth** — Bindarr remains single-operator self-hosted.
  Pairs with downstream Plex / Ombi-style apps for the end-user
  surface. Reconsider only if the deployment model shifts to
  shared-instance.
- **Mobile-native app** — the responsive web UI shipped in 0.3.0
  covers phone use. A native iOS/Android app is a separate project,
  not a v-bump.
- **Goodreads provider** — Goodreads API is deprecated; the data
  source is dead. Hardcover fills the same gap.
- **Theme picker UI** — the OS-preference + manual-override the
  current sidebar toggle implements is the operator's stated
  preference. No additional surface.
- **Sidebar group collapse** — the current density isn't a
  complaint; collapsing groups would add state without buying
  anything.
