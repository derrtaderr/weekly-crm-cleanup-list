# Spec: weekly CRM cleanup list

## The problem

Records in Salesforce stay with a person after their login is turned off. Open deals keep a close date that has
passed. The same company gets a second account. Someone in RevOps cleans this up now and then, by hand, and nobody can
say what is new since last week.

You run this tool on Salesforce and get a cleanup list: what is wrong this week, who has to fix it, and which fixes need
a yes.

## Scope

In, three jobs:

1. **People who left.** Open deals and accounts still owned by someone whose login is off. The tool suggests a new owner
   and says why. It writes the change only on rows a person marked `yes`, and it keeps the old owner on file.
2. **Stale deals.** Open deals with a close date before today, by rep, with one question each. Never writes.
3. **Duplicate accounts.** Likely and possible ones, both records side by side. Never merges.

Each item says new, still open (and since when) or fixed since the last run.

Out: HubSpot, merging, changing close dates, moving contacts, leads or tasks, a scheduler, Slack, unused fields.

## Prior art

- Salesforce reports can list records by inactive owner and by past close date. They can't suggest an owner, say what is
  new since last week, or write approved changes back with a record. The README says when a report is enough.
- Salesforce has duplicate rules and a merge screen. This tool only points at pairs.
- `funnel-leak-report` (github.com/derrtaderr/funnel-leak-report, `fix_deals.py`, at commit 1b5f6c7) has a Salesforce client, a plan that a
  person approves, and a write record that went through five reviews. `salesforce.py`, `undo_record.py`,
  `fake_salesforce.py` and their tests started as copies of it. Nothing is imported from it. Two copies are cheaper than
  a shared package. A third copy is the point to extract one.

Mistakes that were found there and that the tests here guard against:

| Mistake | Rule here |
|---|---|
| A slow or lost answer led to a second write | A write is never sent again until Salesforce was looked at and 10 minutes have passed |
| A 5xx was recorded as "not written" | Only a refusal that can be read and is not a 5xx or 408 counts as not written |
| Undo removed something a person had added by hand | A write that was only found by looking is left to a person |
| Undo closed its record while the target was hidden from it | A record that can't be read stays open in the undo record |

## What Salesforce does

Measured on a developer org on 2026-12-24, REST, API 68.0. The tool at commit 627fc83 passed all 41 checks there:

- Changing an account's owner moves only the account. Its contacts, open and won deals and open tasks stay with the old
  owner. The Salesforce screen may behave differently. That was not tested.
- Changing a deal's owner moves only the deal. Its task stays.
- An owner can be set to a system user that isn't a person, and Salesforce accepts it. So the tool has to refuse it.
- Giving a record to a user whose login is off is refused: HTTP 400, `INACTIVE_OWNER_OR_USER`, "operation performed with
  inactive user [their id] as owner of opportunity" (or "account"). The owner stays as it was. **So undoing an owner
  change normally fails**, and the plan and the dry run say so per person before anyone approves.
- Taking a record from a user whose login is off works, and so does changing another field while the owner is off.
- `PATCH` of an owner on an account and a deal was accepted, and the tool read the new owner back.
- With the old owner's login on again, `undo` gave the record back.
- `/queryAll` returns a deleted account with `IsDeleted = true`, and a merged one with `IsDeleted = true` and its `MasterRecordId`.
  Deleted deals, deleted accounts and merged accounts all keep their `OwnerId` there.
- `totalSize` counts the rows of all pages: it was 271 with a first page of 200.
- `LastActivityDate` is null when nothing was ever logged.
- `UserLogin.IsFrozen` can be read by an admin. A frozen user still has `IsActive = true`. Some users have no `UserLogin` row:
  there, 7 of 8 had one.
- A frozen account owner and a frozen manager were not suggested, and a frozen owner typed into the plan was refused in the dry run.
  Freezing someone after the dry run stopped the write.

**Assumed, not measured.** The stand-in is built on these, and they need a check on a live org:

| Assumption | Where it matters |
|---|---|
| With the org setting and the "Update Records with Inactive Owners" permission on, a record can be given back to a user whose login is off | `undo` |
| A user who may not read `UserLogin` gets a permission error or no rows | who is suggested |
| A user with few permissions gets an error or fewer rows, never a wrong value | every read |
| Manual sharing and account teams may be removed when the owner changes | the README names it as a limit |

Two active people with one name were tested only on the stand-in.

## Decisions

**1. Who left.** A user with `IsActive = false` and `UserType = 'Standard'` who owns an open deal or an account. Inactive
system, partner and customer logins are not people who left. A login that is only frozen still counts as active, so its records
are not handed over in this version.

**Who can be given a record.** An active Standard user whose login isn't frozen. Admins often freeze a login some time before they
switch it off. This holds for every suggestion and for a name typed into the plan. A user with no `UserLogin` row is not
known to be frozen. That is normal, and so is a user of this tool who may not read `UserLogin` at all. Either way the tool names the people whose
login it couldn't check, but only where it matters: the suggested owners, the owners who made a record count as fixed, and the new owners in a
dry run. Any other failure of that read stops the run.

**2. Suggested owner of a deal.** The account's owner, if that is an active Standard user. If not, the first active Standard
user up the manager chain of the person who left. If there is none, blank.

**3. Suggested owner of an account.** If its open deals have exactly one active Standard user among their owners, that
person. Open deals owned by people who can't be given a record don't count either way. If not, the manager chain, then blank.

There is never a default owner. Blank means a person decides. Every suggestion comes with its reason.

**4. Stale deals.** Close date before today. A close date of today isn't stale. Activity in the last 30 days: "What is
the new close date?" Older: "Is this still alive?" None ever: it says so and asks the same. A stale deal whose owner
left shows under job 1 with a note, and isn't counted again under job 2.

"Today" is the date on the machine that runs the tool. `--today` sets it, for repeatable runs.

**5. Duplicates.** Each account is compared with the accounts older than it. That way a company with four accounts gives three items,
not six pairs.

- *Likely*: the same website domain.
- *Possible*: the same name after case, punctuation and legal endings (Inc, LLC, GmbH and so on), unless both have a
  website and the domains differ. A subdomain of the other's domain doesn't count as different.
- *Not compared*: two accounts where one is above the other in the parent chain. Two accounts under one top parent are
  compared only by name.
- A domain that many companies share (linkedin.com, sites.google.com and others in `SHARED_SITES`) counts as no website.

**6. New, still open, fixed.** The last run is kept in `last_run.json`. An item that is gone from the list is called
fixed only when its record was read and no longer has the problem, or Salesforce says it was deleted. A record of someone who left
is fixed when a person who can be given records owns it. If it went to another login, or can't be read, the item goes under "can't tell"
with the reason and is kept for 30 days. The list that drops it names it one last time. If any read fails or comes up short, the run stops, and no file is
changed.

A problem is tracked even when it shows in another place. If the owner of a stale deal leaves, the deal moves to job 1,
and its past close date isn't called fixed.

**7. The plan.** `owner_plan.csv` has one row per record under job 1. The `new_owner` cell holds a name and a user id. To
choose someone else, replace the cell with a name, an email, a username or a user id. Only the word `yes` in `approve` counts.

`list` replaces last week's plan and `left_behind.csv`. `last_run.json` holds a digest of what the tool wrote in them. If a file holds anything
else, or there is no digest, it is kept under a new name first. The files are looked at before the first read, to refuse a
folder that isn't ours, and again right before each is replaced, so a plan saved while `list` runs is kept too. `list` accepts every form of the plan that `apply` accepts.

**8. Apply.** Without `--write`, it checks every approved row against Salesforce and shows what it would do. The dry run saves the moves it
showed: record, old owner and new owner, by id. `--write` works only on the same approved rows, and makes only those moves. A row that was
skipped or refused in the dry run, or that means another person now, needs a new dry run. A new owner chosen by hand is shown with an email.

Right before each write the record is read again. A row is skipped when the record has another owner, was
closed, was renamed, was deleted or can't be seen, or when its old owner can log in again. A new owner who isn't an active Standard
user is refused. The write sends `OwnerId` and nothing else.

After the write the record is read back. "Moved and checked" means the new owner shows, and the deal's stage, amount and
close date are what they were. For an account, its open deals still have the owners they had. Nothing else is watched. `undo` reads back the same.

**9. The undo record.** One line is forced to disk before each write and one after it. It holds ids only. The states are
`writing`, `not written`, `done`, `undoing`, `kept` (giving it back didn't work) and `undone`. Lost answers, unfinished runs, damaged files and
two runs at once are handled as in `funnel-leak-report`.

If a write got no clear answer and the change isn't there, the run stops and says `UNKNOWN`. Nothing is written until
the change is found or 10 minutes have passed. Salesforce ends any transaction by then.

An unfinished write is settled by looking at the owner. Any user who can see the record can do that. If the record was deleted or merged, the
owner is read from the recycle bin. If it can't be read at all after 10 minutes, only that record is held up. The other rows and later
plans go on.

**10. Undo.** Undo is a write too, so it has a dry run, needs `--write`, and records an intent first. It covers the changes of the
last plan. `--all` covers every plan in the file, and `--only` picks records by id. A weekly file fills up over time, and
undoing months of changes by default would be a trap.

It gives a record back only if Salesforce confirmed our write, the record still has the owner we gave it, and the deal
is still open. **Salesforce normally refuses**, because the old owner's login is off. The plan and the dry run say so, per
person who left, before anyone approves. A refused undo says "not undone" and the record stays with its new owner. The
old owner stays in the undo record, so it can be tried again once the login is on or the org allows it.

**11. Errors.** One plain line. No people's or company names, no user ids, no token and no org address, because people paste errors into tickets. A
row is named by its line in the plan and its record id. Text from a validation rule is shown as the org wrote it.

**12. Safety of the text.** CSV cells that a spreadsheet would run as a formula get a leading apostrophe. A spreadsheet that splits on
semicolons or tabs ignores the quotes of our comma file, so one name can become several cells. So the same apostrophe also goes after every
semicolon, tab and line break in a cell that a formula follows. `apply` compares names with these apostrophes in mind. Control
characters are removed. Links and HTML in CRM text don't work in `list.md`. Text and ids in queries are escaped or checked.
The token goes only to `SF_INSTANCE_URL`, only over https, and redirects are refused.

## Differences from the design

- **"Fixed" needs proof.** The design says a failed read must never report an item as fixed. A record that became
  hidden from this user looks the same as a fixed one, so there is a fourth answer, "can't tell".
- **Accounts under one parent.** The design skips parent and child. Two subsidiaries on one domain are just as
  deliberate, so they are skipped too unless they have the same name.
- **`--write` insists on the dry run.** The design says "only after a dry run is shown". This enforces it.
- **"Fixed" also needs a person.** A record that went to a system login is under "can't tell".
- **Frozen logins are never suggested.** The design doesn't mention them.
- **Undo covers the last plan** unless told otherwise. The design doesn't say.
- **A person who left and owns only contacts, leads or tasks isn't listed.** That is the design's rule. It means they
  drop off the list once their deals and accounts are moved. `apply` and the README say so.
- **An undo that can't be read back stays open.** Salesforce said yes, but the record is out of sight. It is neither
  "undone" nor "not undone", so the next run looks again.

## Known limits

- You see only what your Salesforce user can see.
- Someone can change a record in the moment between the check and the write. The read-back shows the result, but
  their change would be overwritten.
- If someone moves a record away and back to the same new owner by hand, undo can't tell and gives it back to the old owner.
- A write that finishes more than 10 minutes after its answer was lost could still land after the tool has moved on.

## Open follow-ups

- `totalSize` is not compared between pages. If page 1 said 5 rows and page 2 said 4, a read of 4 rows would be accepted. Nothing shows that
  Salesforce does this.
- The website `www.com` is read as `com`.
- There is no list of logins to leave out, so an integration with an ordinary login has to be spotted by a person.

- A write that was never settled, on a record that was then deleted for good, prints `UNKNOWN` on every later run, and `undo` ends with exit
  code 1 each time. Ending that needs a new state or a command to close it by hand.

## Checks

No network and no account needed.

| Area | Command |
|---|---|
| Stand-in Salesforce | `python3 -m unittest test_fake_salesforce` |
| Connection, errors, reads | `python3 -m unittest test_salesforce` |
| Files | `python3 -m unittest test_files` |
| The three jobs | `python3 -m unittest test_list` |
| New, still open, fixed | `python3 -m unittest test_weekly` |
| The list and the plan as files | `python3 -m unittest test_report` |
| Apply | `python3 -m unittest test_apply` |
| The undo record | `python3 -m unittest test_undo_record` |
| Lost answers and crashes | `python3 -m unittest test_unknown` |
| Undo | `python3 -m unittest test_undo` |
| Demo, answer key, README | `python3 -m unittest test_demo` |
| Everything | `python3 -m unittest` |
