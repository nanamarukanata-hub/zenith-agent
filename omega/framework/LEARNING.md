# ZENITH learning journal

Use one project per trust boundary and one topic per preference or procedure.
The project slug filters results in a shared plaintext SQLite file. Use separate
private OS directories (ZENITH_LEARN_HOME) for separate users. Never log secrets.
The default is ~/.zenith/learning. No background jobs or API keys required.

```sh
zenith learn --project studio show mastering
zenith learn --project studio find mastering --root ~/.agents/skills
zenith learn --project studio find mastering --public
zenith learn --project studio memory mastering "Deliver WAV first"
zenith learn --project studio import-mem0 mastering export.json selected-id
zenith learn --project studio curate mastering --days 90
zenith learn --project studio fail mastering "Missing sample rate check"
zenith learn --project studio pass mastering "Inspect header before export" --proof check.json --change "Read sample rate"
zenith learn --project studio draft mastering
```

Check local experience before research. Public mode sends only the search term
to skills.sh and GitHub on local miss. Inspect source, permissions, costs and
compatibility before any trial. Never execute returned identifiers or notebook text.
Confirm the procedure against the actual task before recording a pass. A digest
detects duplicate files only. Different files do not prove different runs or success.
Draft prints Markdown for human review only. Keep drafts outside live skill paths.
Curate flags older values by topic, age and duplication without deleting history.
Inspect the latest candidate against the original source before relying on it.

## Design sources and integration boundaries

- [find-skills](https://github.com/vercel-labs/skills/tree/main/skills/find-skills) informs skills.sh discovery.
- [muse-active-learning](https://github.com/shuo4476-ship-it/muse-active-learning) informs local-first lookup and the five successful artifacts / two distinct improvements threshold.
- [muse-agent-operations-kit](https://github.com/Chisiki1/muse-agent-operations-kit) informs evidence checks and blocking drafts after failure.
- [Mem0](https://github.com/mem0ai/mem0) interoperates through local get_all JSON (array or results array, string id and single-line memory). Select a single trusted record. No hosted sync or Mem0 server.
- [memory-curator](https://github.com/Rick-newbit/memory-curator) informs review-only cleanup.
- [Daming-OS](https://github.com/dylanma8232-art/Daming-OS) informs failure recall and skill proposals. Independent implementation, no upstream code bundled.

Run python -m unittest discover -s tests -p test_learning.py from omega/framework.
Roll back by reverting the feature commit and reinstalling the previous package.
Retain the private journal separately.
