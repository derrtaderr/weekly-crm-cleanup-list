---
date: 2026-12-24
status: draft
phase: metrics
---

```yaml
goal: records of people who left get a new owner, and the rest of the week's CRM problems have a name next to them
user: a RevOps person who cleans up Salesforce by hand now and then
phase: metrics
critical_assumption: a person will run a list every week and approve owners row by row
decision: measure from files on the person's own machine, with no telemetry
hard_gate: none (open)
success_window: one person outside this project reports a second weekly list with something fixed on it
```

# Metrics

## Activation

The first `apply --write` that ends with at least one record moved and checked. The undo record holds it, on the
person's machine:

```bash
grep -c '"verified": true' cleanup/undo.jsonl
```

## Records moved

A write whose answer was lost is found later and never gets a `verified` line. Every move has one `done` line. Take off
the ones that were given back:

```bash
grep -c '"state": "done"' cleanup/undo.jsonl
grep -c '"state": "undone"' cleanup/undo.jsonl
```

How many were only found by looking, so someone may have done them by hand:

```bash
grep -c '"found": true' cleanup/undo.jsonl
```

## The number it is meant to move

The line under the title of `list.md`: how many are new, still open and fixed since the last run. If it works, "still
open" goes down from week to week. "New" depends on the business and not on this tool.

It says nothing about whether the deals are won.

## What we don't collect

No telemetry. The tool talks only to the Salesforce address it is given. We know someone uses it only if they tell us,
for example in an issue. Clones and stars don't show use.

## Instrumentation

| Row | Where | Tested by |
|---|---|---|
| `verified`, `done` in the undo record | `apply --write` | `test_undo_record.RecordTests` |
| `found` in the undo record | `apply --write` | `test_unknown.NoClearAnswerTests` |
| `undone` in the undo record | `undo --write` | `test_undo.UndoTests` |
| New, still open and fixed | `list` | `test_demo.DemoTests` |
