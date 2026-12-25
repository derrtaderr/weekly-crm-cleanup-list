---
date: 2026-12-24
status: draft
phase: flow
---

```yaml
goal: records of people who left get a new owner, and the rest of the week's CRM problems have a name next to them
user: a RevOps person who cleans up Salesforce by hand now and then
phase: flow
critical_assumption: a person will run a list every week and approve owners row by row
decision: list, approve in a spreadsheet, dry run, write, read back, list again next week
hard_gate: nothing is written without a yes on the row and a dry run that showed it
success_window: the second weekly list shows at least one item as fixed
```

# Flow: from a messy CRM to a shorter list next week

## Entry

- Someone left, and their deals and accounts still have their name on them.
- Or a stranger runs `python3 demo.py` from a clean clone, with no account.

## Happy path

1. Set `SF_INSTANCE_URL` and `SF_ACCESS_TOKEN`.
2. `list`. Read `cleanup/list.md`.
3. Send the stale deals to the reps, and look at the duplicates in Salesforce.
4. Open `owner_plan.csv`, read the `why` column, type `yes`, save.
5. `apply`. Read what would change, and that it normally can't be undone.
6. `apply --write`. Each record is moved and read back.
7. A week later, `list` again. It says what is new, still open and fixed.

## States

| State | What the person sees |
|---|---|
| First run | "This is the first run, so there is nothing to compare with." |
| Nothing wrong | "Nothing here." under each job |
| Nobody to suggest | "you choose" in the list, and an empty `new_owner` cell |
| Nothing approved | "No rows are approved, so there is nothing to do." |
| Dry run | "Dry run. Nothing was written." and the count that would move |
| Moved | "Moved and checked." |
| Found | "Found with the new owner after Salesforce gave no clear answer." Undo leaves it to a person |
| Moved, but something is off | "MOVED BUT NOT CHECKED" and what didn't look right |
| Already done | A second run, or someone did it by hand |
| Skipped | "SKIPPED" and what changed since the plan was made |
| Not done | "NOT DONE" and one plain reason. The other rows still run |
| Unknown | "UNKNOWN" and the time to run it again. The run stops |
| Some owners are hidden | How many records couldn't be checked, and "Nothing found in what could be checked." if that leaves none |

## Recovery

| What went wrong | Way back |
|---|---|
| Token ran out, or request limit used up | The run stops. Fix it, then run the same command again |
| The plan, or who a name stands for, changed after the dry run | `--write` refuses. Do the dry run again |
| An unfinished write to a record nobody can see | "UNKNOWN" for that record. The other rows go on |
| Someone typed into last week's files | They are kept under a new name |
| Wrong org, wrong file, damaged row | Refused before anything is written |
| No clear answer to a write | Wait until the time it names and run the same command again |
| Stopped halfway | Run the same command again. The undo record is completed first |
| The undo record is damaged | It says how many records can't be read, uses the rest, and exits with 1 |
| A record can't be seen any more | "can't tell", never "fixed" |
| The wrong person got a record | Give it to the right one by hand. `undo` is normally refused, and the tool says so before and after |
