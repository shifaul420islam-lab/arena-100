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

## Provenance requirement

The validator checks the JSON structure, declared R1g source label, all 50
canonical bot IDs, and the complete rank sequence. The `source_artifact` field
is a human-readable reference; it does **not** cryptographically authenticate
the source report or prove that the rankings were copied correctly. Before
confirming the official bracket, compare every row with the actual accepted
R1g result artifact. Never treat a synthetic test fixture or the example above
as tournament seeds.

## Validate the imported file

From the repository root, run:

```bash
PYTHONPATH=src python scripts/arena50_validate_r1g_seeds.py
```

The validator prints the derived opening bracket and two fingerprints:

- `source_file_sha256`: SHA-256 of the exact JSON bytes imported.
- `ranking_sha256`: SHA-256 of the canonical rank-to-bot mapping, independent
  of JSON row order or whitespace.

Keep the original R1g report alongside the imported JSON for manual provenance
review. A matching fingerprint proves the file has not changed; it does not
prove the source report itself was authentic.
