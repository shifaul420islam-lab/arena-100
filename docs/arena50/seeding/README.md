# R1g seed import

The official opening bracket must be built from the **actual accepted R1g ranked
results**. Do not use catalog order, random order, a test fixture, or a manually
invented ranking.

Place the source-derived JSON at:

`data/arena50/seeding/r1g-seeds.json`

Required format:

```json
{
  "source_round": "R1g",
  "source_artifact": "identify the actual R1g results file/report",
  "rankings": [
    {"rank": 1, "bot_id": "exact canonical ARENA 50 bot ID"},
    {"rank": 2, "bot_id": "exact canonical ARENA 50 bot ID"}
  ]
}
```

The `rankings` array must contain exactly 50 records. Rank values must cover
every integer from 1 through 50 exactly once, and each canonical bot ID must
appear exactly once. Array order is irrelevant; the explicit `rank` field is
authoritative.

The importer rejects incomplete, duplicated, unknown, or non-R1g data. The
sample above is a format illustration only, not a valid 50-row seed file.
