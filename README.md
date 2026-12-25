# weekly-crm-cleanup-list

Run it on your Salesforce once a week and get one cleanup list with three jobs:

1. **Records of people who left.** Open deals and accounts that still belong to someone whose login is off, each with a suggested new owner and the reason.
2. **Stale deals.** Open deals whose close date has passed, by rep, with one question to ask about each.
3. **Likely duplicate accounts.** Two records side by side, with their age, open deals and last activity.

Each item says whether it is new, still open, or fixed since the last run.

The list only reads. If you agree with a suggested owner, you type `yes` next to it, and a second command makes that change. It is Python with nothing to install, and it talks only to your Salesforce.

## See it in 30 seconds, without an account

You need Python 3.9 or newer.

```bash
git clone https://github.com/derrtaderr/weekly-crm-cleanup-list && cd weekly-crm-cleanup-list
python3 demo.py
```

It runs the real commands for two weeks against a small stand-in for Salesforce on your own machine. The company in it is made up. In week 1, Sam Reed has left:

```text
People who left: 1 person with 2 open deals and 2 accounts
Stale deals: 2
Duplicate accounts: 1 likely, 1 possible
...
[yes] deal Harbor renewal -> Bo Diaz. Owns the account.
[yes] deal Old Mill pilot -> Lena Fox. Owns the account.
...
Harbor renewal (006000001000010AAA): Sam Reed -> Bo Diaz. Moved and checked.
Line 3, deal 006000001000014AAA: SKIPPED. Since the plan was made someone else owns it now. Run list again.
...
3 moved, 1 skipped.
...
Since the last run on 2026-12-21: 3 new, 3 still open, 6 fixed.
```

A piece of the list in week 2:

```markdown
### Lena Fox

- **Quarry seats** (006000001000023AAA), 59 days past its close date (2026-10-30). No activity in 30 days. Is this still alive? *Still open since 2026-12-21.*
- **Copper expansion** (006000001000016AAA), 5 days past its close date (2026-12-23). What is the new close date? *New.*
```

The whole list is in `demo-out/list.md`. To try the commands by hand, run `python3 fake_salesforce.py`, paste the two lines it prints into a second terminal, and go on from "Get the list" below.

## Run it on your Salesforce

**This has been run on a Salesforce developer org with made-up records. It has not been run on a company's Salesforce yet.** There, two weeks of `list`, `apply` and `undo` worked as built, with frozen logins and with deleted and merged records too. Slow and lost answers were tested only on the stand-in. So was a user of this tool who isn't an admin. Start with a sandbox.

### Set the address and a token

With the [Salesforce CLI](https://developer.salesforce.com/tools/salesforcecli), `sf org display --target-org YOU` shows the address and `sf org auth show-access-token --target-org YOU` shows the token. The token runs out after a while. The tool never prints or saves it.

```bash
export SF_INSTANCE_URL=https://yourcompany.my.salesforce.com
export SF_ACCESS_TOKEN=...
```

Your Salesforce user needs:

- API access
- to see users, accounts, deals, contacts, leads and tasks. A record you can't see isn't on the list. If you can see a record but not its owner, the list says how many of those it couldn't check
- to see which logins are frozen. An admin can. Without that the tool still works, and names the people it couldn't check. Some users can't be checked by anyone, so a name there now and then is normal
- for `apply` and `undo` only: edit access to accounts and deals, and the right to give them to someone else

### Get the list

```bash
python3 cleanup.py list
```

This writes four files to `cleanup/` and nothing to Salesforce:

| File | What it is |
|---|---|
| `list.md` | The list to read |
| `owner_plan.csv` | One row for each record that needs a new owner |
| `left_behind.csv` | Contacts, leads and tasks still with people who left. This tool doesn't move them |
| `last_run.json` | What was open, so the next run can say what is new and what is fixed |

Use the same folder every week. The list compares itself with the run before, so if you run it twice in a row, the second list shows nothing as new. The files hold names from your CRM, so keep the folder private.

If you changed anything in last week's `owner_plan.csv` or `left_behind.csv`, that file is kept under a new name, like `owner_plan_old_1.csv`. That goes for changes you save while the list is being made, too.

`--out FOLDER` puts the files somewhere else. `--today YYYY-MM-DD` uses another date as today.

### Approve new owners

Open `owner_plan.csv`, read the `why` column, and type `yes` in the `approve` column of the rows you agree with. Only the word `yes` counts. To choose someone else, replace what is in `new_owner` with a name, an email or a user id. If `new_owner` is empty, the tool found nobody to suggest and you have to choose.

**Treat each yes as final.** Salesforce normally refuses to give a record back to someone whose login is off.

### Look, then write

```bash
python3 cleanup.py apply cleanup/owner_plan.csv
python3 cleanup.py apply cleanup/owner_plan.csv --write
```

The first command checks each approved row against Salesforce and shows what would change. If you typed a new owner yourself, it also shows an email, so you can tell two people with one name apart.

The second command makes the change. It makes only the moves that the first one showed: that record, from that person, to that person. If a move is different by then, run the first command again.

Each record is read again just before the write. If someone reassigned, closed, renamed or deleted it since the list was made, it is skipped. The tool changes only the owner. Then it reads back:

- the owner of the record
- for a deal, its stage, amount and close date
- for an account, who owns its open deals

If automation in your org changed one of those, the tool says so. It doesn't look at anything else.

If Salesforce gives no clear answer, the run stops and says `UNKNOWN`. Wait until the time it names and run the same command again. It looks for the change first, so nothing is written twice. If the record can't be found again, only that record is held up.

The old owner of each record is saved in `cleanup/undo.jsonl` before the write. Keep that file. `--undo-file FILE` puts it somewhere else.

### If a move was wrong

Most of the time the way back is to give the record to the right person: in Salesforce by hand.

`undo` tries to give records back to the person who left:

```bash
python3 cleanup.py undo cleanup/undo.jsonl
python3 cleanup.py undo cleanup/undo.jsonl --write
```

**Expect Salesforce to refuse this.** The record then stays with its new owner and the tool says `NOT UNDONE`. It works if the person's login is on again. Salesforce also has an org setting and a permission, "Update Records with Inactive Owners", that should allow it. That hasn't been tested on a real org.

Undo reads back the same things as `apply`. It leaves a record alone if someone changed its owner since, or closed the deal. It covers the moves of the last plan. `--all` covers every plan in the file, and `--only ID` picks records.

## What it never does

- It never changes anything without your `yes` on that row and a `--write`.
- It never changes a close date, merges accounts, or moves contacts, leads or tasks.
- It never picks a new owner by default. If there is no good suggestion, the cell is empty.
- It never sends your data anywhere but your Salesforce address. There is no tracking.

## How it decides

**Who left.** A normal user whose login is off and who owns an open deal or an account. Someone whose login is only frozen still counts as working here, so their records are not on the list. Logins of systems, partners and customers are left out.

**Who is suggested.** Never someone whose login is off, or known to be frozen. The next rule is used instead.

**New owner of a deal.** The owner of its account. If that person can't take it, the nearest active manager above the person who left.

**New owner of an account.** The one active person with open deals there. If there are none or several, the nearest active manager.

**Duplicates.** *Likely* is the same website domain. *Possible* is the same name, unless both have websites and those differ. A parent and its child accounts are not called duplicates.

**Fixed.** The tool read the record and the problem is gone, or the record was deleted. A record of someone who left is fixed when a person who works there owns it. If it went to a system login, or can't be seen any more, it is listed under "can't tell" for 30 days. The list that drops it says so.

The full rules are in [docs/SPEC.md](docs/SPEC.md).

## When a Salesforce report is enough

If you only want to see open deals past their close date, or records with an inactive owner, build a report and subscribe to it. It's less work, and your team can open it.

Use this if you also want a suggested owner with a reason, a check just before each change, or what is new and fixed since last week. To merge duplicates, use the merge screen in Salesforce.

## Limits

- Once someone has no open deals and no accounts, they drop off the list, even if contacts, leads or tasks are still theirs. Save `left_behind.csv` first.
- Moving an account moves only the account. That was measured through the API. Its contacts, deals and tasks stay where they are.
- A new owner can change who sees a record. Salesforce says that manual sharing and account teams may be removed when the owner changes. That wasn't tested here.
- An integration that uses an ordinary user login looks like a person. It can be suggested as a new owner, and if its login is off it shows up as someone who left. Read the names before you type `yes`.
- A real word that looks like a legal ending is dropped from a company name. "Luna Spa" is read as "Luna", because SpA is a kind of company in Italy. So two different names can show up as a possible duplicate.
- Only common shared websites are known, like linkedin.com. Accounts that use another one can show up as likely duplicates.
- If you use `--out` inside a git folder, don't commit the files. They hold names from your CRM.
- If accounts stand for people and not companies, two people with one name can show up as possible duplicates.
- A spreadsheet can turn a deal named "Mar 2026" into a date. The row is then skipped, because the name no longer matches. Type the `yes` in a text editor instead.
- The dry run makes 4 requests to Salesforce for each approved row. `--write` makes 7 for a deal and 9 for an account. A new owner typed as a name or an email takes 2 more. Your org has a daily limit, so approve a few hundred rows at a time, not thousands.
- If a write was never settled and its record was then deleted for good, every later run prints `UNKNOWN` for it, and `undo` ends with exit code 1. There is nothing left to do about that record. A new file with `--undo-file` gets past it. Keep the old file, because it holds your other moves.
- On Windows nothing stops two runs at the same time. Run one at a time.

## Tests

```bash
python3 -m unittest
```

They need no account and no network, and take a few seconds.

Parts of this started as copies from [funnel-leak-report](https://github.com/derrtaderr/funnel-leak-report). MIT license.
