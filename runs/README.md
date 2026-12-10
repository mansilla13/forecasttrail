# runs/

Meant for saved prompts and answers of the optional LLM evaluation (E3b in `docs/design.md`);
empty today apart from this README. No code reads or writes here, so newcomers can skip it.

Outputs of agent runs that are worth keeping (for example, LLM evaluation runs). `make demo`
does not use this folder: it runs the planner tools directly against the committed store, with
no LLM and no recorded sessions (owner decision 2026-12-07).
