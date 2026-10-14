# Prompts

One file per prompt: `prompts/<name>.md` (lowercase letters, digits and `_`), UTF-8, plain
text. The whole file is the system prompt; user input never goes in here.

- Loaded by `jobagent.llm.prompts`. Each load returns the file name and its git hash
  (the blob id, same as `git hash-object`), which every LLM trace records.
- The untrusted-data notice is appended automatically; do not paste it into a prompt.
- Keep prompts fixed text: no per-request placeholders, so the system prompt stays identical
  between calls and can be cached. Job descriptions and emails go into data blocks.
- Changing a prompt changes its hash. If the change can affect validator or evaluation
  results, run the hallucination eval before merging (plan D13).
