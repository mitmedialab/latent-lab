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
- **Size.** `mail_max_messages` (default 25,000; 0 = all) keeps the most
  recently changed messages. A first map of a very large store would
  otherwise take days on a local embedding model.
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
