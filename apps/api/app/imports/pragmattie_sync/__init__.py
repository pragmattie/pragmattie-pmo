"""PragMattie Sync as the live project (item 8.5).

Run by a person: `python -m app.imports.pragmattie_sync [--reset]`.

Reads two files from this folder, which a person adds (neither holds a secret or an email):

- `export.json`, v1's export of every audit row about the agentic rebuild of PragMattie Sync CRM
  and its simulated approvals (`python -m sdlc.export_rebuild --out export.json`, run in v1);
- `milestones.json`, a snapshot of the rebuild repository's milestones and issues, taken once by
  `python -m app.imports.pragmattie_sync.snapshot`, which reads the public GitHub API with no token.

See `importer` for what the import makes.
"""
