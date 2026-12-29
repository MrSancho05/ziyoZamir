- Never read, print, or inspect `.env`, `credentials/`, or `data/` files.
- Ensure `.env`, `credentials/*.json`, and `data/` are in `.gitignore` before any `git commit` or `git push`.

## Voice command guide must stay in sync (mandatory)

- Whenever any new feature, command, flow step, button, or permission is added or changed for any role in `ziyoZamir`, you MUST update that role's voice command guide (in-bot `🎤 Ovozli buyruqlar` categories/texts AND `docs/AI_VOICE_GUIDE_UZ.md`) and its unit tests in the same commit.
- Where it lives: card texts in `app/locales/voice_cards.py` (uz + ru; cyrl is generated), role → categories → cards and card → AI tool in `app/services/voice_guide.py`, tests in `tests/test_v57_voice_guide.py`.
- Regenerate the doc with `python scripts/build_voice_doc.py`; do not edit `docs/AI_VOICE_GUIDE_UZ.md` by hand.
