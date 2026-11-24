# ADR-082: Apple Mail as a live source (filescape desktop)

**Status:** Accepted
**Date:** 2026-11-17
**Builds on:** ADR-069 / ADR-070 (the v2 ingest engine and live bridge),
ADR-071 (the `folder` source), ADR-074 (branded deployments), ADR-081 (the
v2 file lane)

## Context

People want to map their own mail: every message a point, the mailbox it
is filed in as a tag, and subject, sender and date kept beside the text.
The filescape desktop app is the natural home — it is a Mac app, it reads
local files in place, and its default models run on the Mac.

Pointing the `folder` source at `~/Library/Mail` does not work, for four
reasons this ADR addresses:

1. **The store is not a folder of documents.** Apple Mail keeps each
   message as its own file,

   ```
   ~/Library/Mail/V<n>/<account id>/<Mailbox>.mbox/[<Nested>.mbox/…]/<store id>/Data/[<digits>/…]/Messages/<n>.emlx
   ```

   where the mailbox a person filed a message in is the name of the
   `.mbox` directories on the path, and the directories between them are
   opaque ids. Large mailboxes fan out into numbered directories below
   `Data`, so "the Messages folder" has to be found by walking.
2. **`.emlx` is a container, not text.** A first line with the byte length
   of the message, the RFC 822 message of exactly that length, then an XML
   property list with Mail's own state (`flags`, `date-received`).
   `<n>.partial.emlx` is the same for a message whose attachments Mail
   stores beside it. There is no Apple specification; the format is
   documented by digital-preservation registries and community parsers,
   and those agree on the container and on the low bits of `flags`
   (bit 0 read, 1 deleted, 2 answered, 4 flagged, 6 draft, 8 forwarded).
3. **macOS protects the directory.** A process may list `~/Library/Mail`
   only when its app holds Full Disk Access; otherwise the listing fails
   with `EPERM` ("Operation not permitted"). The grant cannot be requested
   programmatically, is made by the user in System Settings → Privacy &
   Security, and is read when the app launches. Verified on macOS 26: an
   unprivileged `ls ~/Library/Mail` answers "Operation not permitted".
4. **It is private data.** A CSV of mail on a hosted deployment is a
   different product. This door reads the signed-in Mac user's own store
   and must exist only where that is the person at the keyboard.

## Decision

### A source type, not a file format

`apple_mail` is a registered live source
(`processing_server/live_sources/apple_mail_adapter.py`) that extends the
`folder` adapter: the same manifest diff, sync token, full-state recovery
and out-of-tree state directory, so `source_sync` and the diff engine
handle it unchanged. It never writes under `~/Library/Mail`; `cleanup`
removes its own state only.

- **Walk.** Only `…/Messages/*.emlx` under the newest `V<n>` directory
  (`shared.live_sources.apple_mail_store`). `Attachments` and `MailData`
  are never entered. Mailboxes that are nobody's filing — Trash, Deleted
  Messages, Junk, Spam, Drafts, Outbox — are left out, as are messages
  flagged deleted or draft.
- **Item.** One message (`materialize_delivery`, a hook `ingest_v2` calls
  instead of its file reader): text = subject + body, title = subject,
  date = the `Date` header (else `date-received`, else the file time),
  link = the `.emlx` file (opens in Apple Mail, reveals in Finder).
  `processing_server/utils/emlx.py` reads the container with the standard
  library, prefers the plain-text part, converts HTML-only mail to text,
  counts attachments without reading them, and never raises.
- **Tag and metadata.** `group` is the mailbox's own name (what the legend
  colours by) and `mailbox` its full nested name (`Archive/projects`);
  `sender`, `sender_email`, `sender_domain`, `recipients`,
  `recipient_count`, `subject`, `thread` (the subject without reply /
  forward prefixes), `attachments`, `read`, `flagged`, `replied`,
  `forwarded`. They sit beside the embedding, not inside it.
- **Quoted originals.** By default (`mail_strip_quoted`) the earlier
  messages a reply carries below itself are dropped before embedding:
  everything from the first "On … wrote:" / "Original Message" marker or
  Outlook header block, and `>` lines. A forward is kept. A reply that is
  only its quote keeps its text.
- **Refiling is a relink.** Content identity is the subject + text, so a
  message moved to another mailbox is a new path with the same hash: the
  diff engine keeps the item and its vector, and — a change to the engine
  made here — a relinked item now takes the delivery's metadata, so the
  tag follows the move. A flag change rewrites the file without changing
  the text: the metadata is refreshed, nothing is re-embedded.
- **Size.** Every message, newest first (revised; see "Addendum: the
  whole mailbox" below). `mail_max_messages` > 0 is a hard cap instead.
- **Unreadable is an error.** `os.walk` swallows permission errors and
  yields nothing; a sync would read that as "every message was deleted"
  and empty the map. The adapter lists the store explicitly and fails the
  sync with the Full Disk Access message instead. The map is left intact.
- **Cadence.** A sync every 300 s.

### One door, on one surface

A new upload method, `mail`, open only for (filescape, electron) in
`shared/app_registry.py`. `POST /create-live-url-dataset` with
`source_type="apple_mail"` is gated on it (`app_gating`), so the platform
build, the Mirror build and the filescape web landing answer 404. The door
also requires macOS, validates the path against the folder allowlist
(`LATENTLAB_LOCAL_FOLDER_ROOTS`, which the filescape launcher pins to the
home directory), and checks the store is present and readable before it
creates anything: 403 with the Full Disk Access instructions, 400 when
Mail was never set up.

The source is v2-only (`spec.extra["v2_only"]`): the dataset is a v2
dataset whatever the deployment default or a user pin says, and an
explicit `engine: legacy` is a 422.

### The desktop app

- `electron-app/native/mail-access.js` answers `granted` / `denied` /
  `missing` / `unsupported` for `~/Library/Mail`, and the launcher can
  open the Full Disk Access pane
  (`x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles`).
- The New Landscape sheet gains **Map your Mail**. It asks the launcher
  first; when macOS refuses it lists the three steps (open the pane, turn
  filescape on, quit and reopen) with a button to the pane. When access is
  there it says what will happen — and **where the text of the messages
  will be embedded**: on the Mac with the default local model, or sent to
  the configured provider, in which case it says so in bold before the
  user confirms. Nothing is created before that confirmation.

## Consequences

- A person can map and keep watching their Apple Mail from the filescape
  app, coloured by mailbox, filterable by sender, domain, thread and
  flags, on the timeline by sent date.
- Full Disk Access is a broad grant. It is the only way macOS offers to
  read another app's data, the app reads nothing but message files, and
  the sheet says what it is for; but it is the user's decision, made
  outside the app.
- A build that is not signed with a stable identity (an ad-hoc signed
  development build) may need the grant again after each rebuild.
- Accounts are opaque ids on disk, so two accounts' INBOX share the tag
  `INBOX`. A provider that files one message under several labels (Gmail's
  All Mail) yields one item per copy.
- Mail that is only on the server (not downloaded by Mail) is not on disk
  and is not mapped. Attachments are not read.
- This was built and tested against synthetic stores written to the
  documented layout. It has not been run against a real Mail store or in a
  packaged build.

## Tests

`tests/test_apple_mail.py` (the container, bodies, quotes, mailbox tag,
adapter walk / cap / delivery / permission failures, gating, settings),
`tests/test_redesign_p2_doors.py::test_apple_mail_door_maps_messages_and_follows_refiling`
(pgvector Postgres), the `apple_mail` cases in
`tests/test_default_engine_doors.py`, `electron-app/test/mail-access.test.js`,
`client/src/components/brand/filescape/__tests__/NewLandscape.mail.test.tsx`.

## Addendum: the whole mailbox

The first version kept the 25,000 most recently changed messages and
stopped there, because one batch over a 200,000-message store means days of
local embedding and labelling before any map exists. That made the cap the
product: a person's mail map silently left out most of their mail. A mail
map should hold all of it and keep up with what arrives.

- **Newest first, then everything.** The first sync admits the
  `FIRST_TRANCHE` (25,000) most recently changed messages, so the first map
  takes what it took before. Every later sync that finds the dataset idle
  (status `complete`, no other job queued or running — the v2 sync tells
  the adapter through `set_backfill_ready`) admits the next
  `BACKFILL_TRANCHE` (10,000) older messages as an ordinary delta: they are
  embedded, placed on the promoted layout and joined to their nearest
  cluster like any later batch. The sync result carries
  `backfill: {admitted, total, complete}`.
- **A cutoff, not a count.** What is admitted is every message whose mtime
  is at or above a cutoff persisted in the adapter's state directory
  (`backfill.json`). Counting the newest N instead would retract an old
  message each time a new one arrived. A dataset made before this change
  has a manifest and no cutoff: its cutoff starts at the oldest message it
  already holds, so nothing on the map is retracted and it widens from
  there.
- **A cap is still available.** `mail_max_messages` > 0 keeps the N most
  recently changed messages with no backfill; unset or 0 is everything.
- **The map is rebuilt as it grows.** Laid out and labelled from the first
  tranche alone, the map would describe recent mail only. New mail maps get
  `auto_promote: true` at the door (a request can say `false`), so the
  generation the drift trigger builds when the map has doubled since its
  last fit (`LATENTLAB_REFIT_DRIFT_FRACTION`) is promoted: a new layout,
  Procrustes-aligned to the old one, and new labels. Each rebuild is a full
  labelling pass, during which the backfill waits.
- **The drift trigger builds a generation once.** It re-enqueued the forced
  topic rebuild on every sync once a dataset had doubled and its next
  generation sat unpromoted — on any live source, a relabelling of the
  whole map every sync interval. It now returns when that generation
  exists (`building` or `ready`).
- **One walk per sync.** The backfill step, the manifest diff and the
  full-state listing share one listing of the store.

Not changed: a wiped state directory still reads as a first sync (the
newest tranche as a snapshot), which retracts older items until the
backfill re-admits them.

## Addendum: a mail item opens in Mail

A mail item's link is its `.emlx` file, and the selection panel offered
"Reveal in Finder" for it like for any file — which lands on a numbered
file in a `Messages` directory, not on anything a reader can use. On an
`apple_mail` dataset the panel's title and an **Open in Mail** button now
open the message in Apple Mail instead (`electronAPI.openMailMessage` →
`electron-app/native/mail-open.js`).

- The message is addressed by its **Message-ID** through Mail's
  `message://%3C<id>%3E` scheme, which finds it wherever it is filed now.
  The id is read from the `.emlx` headers at click time, so it is not
  stored and maps made earlier need no re-sync.
- With no Message-ID, an unreadable file or a refused scheme, the `.emlx`
  file is opened with its default application, which is Mail.
- The path comes from the renderer, so only `.emlx` files under
  `~/Library/Mail` are accepted; the id must be one printable-ASCII token
  before it becomes part of a URL.
- Folder landscapes keep "Reveal in Finder"; a desktop build without the
  IPC keeps the file behaviour.

Tiles for mail: see the next addendum.

## Addendum: cards for the messages in view

A message is text, so the v2 tile job (images, PDF first pages) builds no
atlas for a mail map. Rendering a card per message ahead of time was
measured and rejected: the client keeps every atlas resident (4096² RGBA,
64 MB each, 225 tiles at 256 px), so 25,000 messages are about 7.5 GB of
GPU memory and 180,000 about 54 GB, plus ~4 GB of PNGs and close to an
hour of rendering, and the tile job holds every tile in RAM before
packing. Smaller tiles trade that for cards nobody can read.

Instead the map draws a card only for the messages in view, at the moment
they come into view. On a filescape build, for an `apple_mail` dataset
(`isMailCardDataset`; nothing else changes on any other dataset or build):

- **When.** The same density gate that reveals tiles: 40 or fewer points
  on screen (released above 60), or past the dataset-size zoom cutoff.
- **What is fetched.** `POST /dataset/{id}/item-cards` with the ids not
  seen yet: title, date, the lead of the text with the subject dropped,
  and `sender` / `attachments` / `read` / `flagged`. At most 200 ids,
  only the dataset's own active items, the dataset's read access.
- **What is drawn.** A white card per message — a disc with the sender's
  initial in the point's colour, sender, date, the unread dot, the flag
  and attachment count, the subject and the first lines — painted into one
  canvas of 448 × 280 slots, at most 63 of them (4032 × 1960, about 32 MB
  as a texture; smaller when fewer rows are in use). One icon layer shows
  it with the tile layer's position, stacking, dim / hide and timeline
  rules; the hovered card is redrawn on top. Title pills are off while
  cards are drawn.
- **What is kept.** The card text of the last 2,000 messages, in memory.
  No tile, no file, no build step: an existing mail map gets cards without
  a re-sync.

Show Thumbnails ("every tile at once") has nothing to show on such a map,
so the map ignores the flag there and the Settings panel does not offer
the switch or the thumbnail size slider. File landscapes keep both.

Not done: the cards do not follow search dimming by text colour (a dimmed
card fades as a whole, like a dimmed tile), and a message past the 63-card
limit shows as its dot until the view moves.

## Addendum: conversations as trajectories

A reply read alone ("Sounds good, see you then") says little about its
conversation, and a map of single messages scatters a thread across
unrelated regions. A mail landscape now treats a conversation as a path
(`shared/analysis/threads.py`):

- **Grouping.** Each message carries `thread_ref`, the conversation's root
  Message-ID (first id of `References`, else `In-Reply-To`, else its own).
  Messages with the same ref are one thread. Messages mapped before that
  field existed are joined by subject: a message whose subject has a reply
  / forward prefix joins the message before it with the same base subject,
  at most 45 days earlier. Requiring the prefix keeps a newsletter with a
  repeated subject from becoming one thread. A full re-read (Reprocess)
  adds `thread_ref` to existing messages as a metadata refresh, with no
  re-embedding.
- **Position.** The k-th message of a thread is placed by the conversation
  up to and including it: `c_k = 0.5 * v_k + 0.5 * c_{k-1}` over the item
  vectors the dataset already holds, rescaled to `v_k`'s length, then put
  through the promoted layout's own model (the transform that places new
  items). A thread's first message keeps its own position. No provider is
  called. Re-embedding the concatenated thread was rejected: it costs a
  provider call per message per reply, overflows the context window on
  long threads, and the backfill admits older messages later, which would
  re-embed every thread it touches.
- **Storage.** No new table. Two `projection` rows per dataset in state
  `variant` (as concept variants are): `thread_index` (x = thread id, the
  lowest item id; y = the member's step) and `thread_context` (the
  positions, valid for the layout in `params.base_projection_id`). When
  another layout is promoted the positions are ignored until recomputed;
  the grouping still serves.
- **When.** The `thread_trajectories` job, enqueued by the mail sync
  before its fetch whenever the dataset is idle and its stamp (promoted
  layout + active items) differs from the last run's, and after a sync
  that refreshed metadata. Incremental: only threads whose membership or
  order changed are placed again. It never fails: a failed job would flip
  the dataset to `error`, so a run that raises records its stamp with the
  error and is retried when the dataset changes. An existing landscape
  gets its threads on the first sync after the update.
- **Serving.** `/data` rows and the bounds overview of such a dataset
  carry `sisters` = the thread (a wire id) and `thread_step`, and the
  thread position as `x` / `y` (`serving_v2.thread_assignments`, a
  per-page lookup; no query for any other dataset). Embeddings, clusters,
  search and neighbours are untouched: they read the item vectors.
- **Drawing.** In the default map view, the thread of the hovered (else
  the selected) message is drawn as a line oldest to newest, under the
  dots, in the messages' colours, fading in from its first message, and
  filtered by the timeline with the dots. Drawing every thread at once was
  tried first and was a web over the whole map. Settings has **Show
  Threads** (on by default) on such a dataset.
  `settings.mail_threads = false` turns the whole feature off for a
  dataset.

Not done: cluster membership is still decided by each message's own text,
so a reply can sit in its thread's region wearing another cluster's
colour until the next layout generation; the chat highlight's document
lines order a thread by id, not date; `scripts/transfer_dataset.py`
copies the two rows as they are and the first sync on the target
recomputes them.

**The sync that never ran.** The watcher loop skipped a dataset whose auth
ciphertext equalled the one recorded as failing to decrypt, written as
`failed.get(id) == ciphertext`. A source without a token has ciphertext
`None` and no record, so `None == None` skipped it on every pass: no
watcher, no sync after the first one. That covered Apple Mail (no backfill
tranche was ever admitted, no new mail arrived, and the thread job, which
the sync schedules, never ran), the v2 `folder` source and public
repositories. `utils/live_dispatch.decrypt_suppressed` checks membership
first.
