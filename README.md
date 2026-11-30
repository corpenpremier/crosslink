![Crosslink's red panda chief of staff filing a handoff](crosslink.png)

# Crosslink · Muse Staff

Pick up a project in a fresh chat. Crosslink keeps decisions, deadlines and handoff notes in a local SQLite database. A second session with access to that database can see what was agreed, what needs approval and what to do next.

## Install

Install [Muse Staff from skills.sh](https://skills.sh/corpenpremier/crosslink/muse-staff) from your project directory:

```sh
npx skills add corpenpremier/crosslink --skill muse-staff
```

After installation, follow step 3 below to initialize your private database.

### Manual installation

1. On the **main** branch, select **Code → Download ZIP**. The v1.0.0 archive contains the earlier instructions-only edition.
2. Extract the archive. Copy the entire `muse-staff` folder, including `SKILL.md`, `staff.py` and `migrate.py`, into your agent’s skills directory.
3. Open the skill in an agent that can run local Python 3 with SQLite FTS5. Choose a private location for the database. From the installed skill folder, run the command below once, replacing the example path with your own.

```sh
python3 staff.py --db "/path/to/private/exhibition.db" init
```

![GitHub Code menu showing Download ZIP on the main branch](install-menu.png)

## Try a handoff between two chats

Use the same database path in both chats. The exhibition below is a fictional project.

| Where | Ask Muse | What to check |
| --- | --- | --- |
| Design chat | “Register Design and Print as session labels. Record that the approved booklet size is A5. The proof is awaiting approval.” | The size decision and the pending approval have separate record IDs. |
| Design chat | “Send Print a handoff. The size is approved. Next, check the bleed. We’re waiting for proof approval.” | The handoff names Print as its recipient. |
| Fresh Print chat | “Open the exhibition database. Read handoffs addressed to Print. What do I do next?” | The answer identifies the bleed check and the outstanding approval. |
| After approval | “Mark the proof approval record done and generate today’s brief.” | The approval drops out of the pending list. The original handoff remains available. |

To inspect the result yourself, use the exact recipient label registered by your agent.

```sh
python3 staff.py --db "/path/to/private/exhibition.db" handoff-list --recipient Print
python3 staff.py --db "/path/to/private/exhibition.db" brief
```

## How the layers work

![Five connected blocks from L0 Evidence through L1 Facts, L2 Decisions and commitments, L3 Goals, and L4 Daily brief](architecture.png)

| Layer | In the booklet example |
| --- | --- |
| L0 · Evidence | A reference points to the approved design file. |
| L1 · Facts | The finished booklet measures A5. |
| L2 · Decisions and commitments | Design approved the format. Print agreed to check the bleed. |
| L3 · Goals | The exhibition booklet goal groups related records. |
| L4 · Daily brief | A query lists overdue work, deadlines in the next seven days, pending approvals and open commitments. |

These are five views of the work. A fact can stay a fact, and a single decision can contribute to several briefings as the project changes.

## Keeping memory useful across sessions

- **Resume from a handoff.** Record completed work, the next action and anything blocking it. On resume, check current records before acting on an older note.
- **Update by record ID.** Keep one current status for each commitment. A workspace memory file can point to the ledger while the ledger generates the live task list.
- **Keep the evidence small.** Save a short, self-contained statement and an authorized source reference. Leave credentials, signed URLs and full transcripts out of the database.
- **Choose who can read the file.** Use separate databases for separate audiences. Anyone with filesystem access to a database can read its contents.

## Operating notes

**When will another chat receive a handoff?** When it next opens the same database and reads its handoffs. The host must provide any live notifications, chat wakeups or cross-device storage.

**Can I bring existing memories?** Review the source records and their audience first. Use `python3 migrate.py --help` for the one-time JSONL migration, test with synthetic records, and verify counts and sample searches before adopting the imported ledger.

**How do I back up the ledger?** Use the SQLite backup API, or close all database connections before taking a consistent file copy. If you use a hosted agent, text supplied to its model is subject to the host’s settings.
