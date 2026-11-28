# Notes for Claude Code

## Documentation in two languages

Every document exists in German and English, side by side:

| German | English |
|---|---|
| `README.md` | `README.en.md` |
| `docs/CONCEPT.md` | `docs/CONCEPT.en.md` |
| `docs/PROTOCOL.md` | `docs/PROTOCOL.en.md` |
| `docs/release-notes/<version>.md` | `docs/release-notes/<version>.en.md` |

- Any change to one language goes into the other in the same commit (same
  sections, tables, code blocks; code, commands and paths unchanged).
- New documents get both versions and the language line at the top
  (`Deutsch | [English](X.en.md)` / `[Deutsch](X.md) | English`).
- Links inside an English document point to the English versions.
- GitHub release text: the German notes, then a `---` line, then the English notes.

## Commits

Author email `sascha.bertleff@proton.me`. Before touching real hardware (the
PowerBook), ask; QEMU (`tools/emu-os9.sh`) may be used freely.
