# Toolkit onboarding agent, tried on Sarvam AI

Turns a product's public API into tools an AI agent can use, and checks them before a person approves them. Sarvam AI is the first example because it was not in Composio's catalog on 29 December 2026.

This is an independent project. It is not affiliated with Composio or Sarvam. It was built with Claude.

## What happened

- **It works on the real API.** 16 of 16 live tests passed on 29 December 2026, covering all ten tools. See `evidence/live_results.json`.
- **The first checks were too weak.** Sarvam's own model drafted the tools and got three of ten past the checks. All three contained a model setting that does not exist. See `evidence/sarvam_first_draft.json`.
- **Some failures were ours.** The agent asked for prices it had never given the model, so seven tools could not pass. It now supplies prices, and keeps the best attempt instead of the last.
- **A person changed half the tools.** The main change became a rule: anything that costs money asks first, except language detection. See `DECISIONS.md`.

- **After the fixes, Sarvam's model did much better.** Under the same stricter checks, its first draft has 0 of 10 tools clean and its second has 8 of 10. It was one run of each. Part of the gain comes from the agent now supplying prices and the approval rule. See `evidence/sarvam_second_draft.json`.
- **Checks do not replace a reader.** Two of its tools still failed; one had "..." as its description. Even a tool that passed was wrong in places: `evidence/one_tool_three_attempts.json` says the tool cannot translate speech, but the API can.
- **A person can stop the AI.** In `evidence/demo_refused.md`, the AI picks its own tools, the user refuses the speech step, and no audio is made. The AI also wrote the Tamil reply itself instead of calling the translate tool, so approval covers tool calls, not what the AI writes.

The tools in this project were drafted by Claude.

## See it work

There are two things to watch, both on the real API:

- `python onboard.py draft --only SARVAM_TRANSCRIBE_AUDIO` shows **the agent building one tool**: what it wrote, which checks failed, and what it changed.
- `python onboard.py demo` shows **an AI using the finished tools**. It gets one plain request, picks the tools itself, and stops for approval before each paid step.

Both are cells in `Test_on_Colab.ipynb`. Try your own request with `python onboard.py demo --request "..."`.

## How it works

1. **Plan.** Reads the API spec and gives each of the 62 endpoints a decision: build, later, needs a decision, or skip.
2. **Draft.** An AI writes the names, descriptions and choices. Types, limits, allowed values and prices are copied from the source, so the AI cannot invent them.
3. **Check.** Fixed rules look for problems such as missing safety labels, old models and hidden limits. Failures go back to the AI, up to three rounds.
4. **Review.** A person approves each tool or sends it back.
5. **Test.** Runs the tools on the real API.

## Run it

Easiest: open `Test_on_Colab.ipynb` in Google Colab and follow the cells.

On a computer with Python 3.10 or later, from this folder:

```
python onboard.py plan     # sort the endpoints
python onboard.py check    # check the draft
python onboard.py test     # live test, roughly ₹2, asks for your Sarvam key
python onboard.py demo     # watch an AI use the tools
python onboard.py draft    # have Sarvam's own model write the tools
```

To also test reading a document, put a PDF in this folder and run `python onboard.py test --document file.pdf` (₹0.50 per page).

Never put your key in a file or on GitHub.

## Use it in an AI app

**Claude Desktop, Cursor and other MCP apps.** Run `pip install "mcp>=2"`, then add this with your own paths and key:

```json
{"mcpServers": {"sarvam-toolkit": {
  "command": "python",
  "args": ["/full/path/sarvam-toolkit-agent/onboard.py", "serve"],
  "env": {"SARVAM_API_KEY": "your key", "SARVAM_FILES_DIR": "/full/path/to/a/folder"}
}}}
```

The tools can only read and save files inside `SARVAM_FILES_DIR`.

**Approval.** Six tools ask the user before they run: translate, change script, transcribe, generate speech, ask the model and start reading a document. If the app cannot show the question, they do not run. If your app already asks before every tool, set `SARVAM_APPROVAL` to `app` to rely on that instead.

**Composio.** Run `pip install composio`, then:

```python
from composio import Composio
from agent.composio_toolkit import make_toolkit

composio = Composio()
session = composio.create(user_id="me", experimental={"local_toolkits": [make_toolkit(composio, approve=ask)]})
```

`ask` is your own function. It gets a question as text and returns True only if the user agrees. Composio also has its own approvals, but its hints cover creating, updating and deleting. There is none for spending money, which is why this check sits inside the toolkit.

## What has and has not been tested

- Automated tests cover the checks, inputs, errors, MCP server and Composio registration against a stand-in server: `pip install pytest` then `python -m pytest`.
- The first draft in `toolkit/words.json` was written by Claude. `onboard.py draft` repeats that step with Sarvam's model.
- The 16-test live run came just before transcription was made to ask first. After that change, 14 of 14 tests passed again (`evidence/live_results_after_changes.json`). That run did not include the document tools.
- The document reader was tried on one short English PDF.
- A Composio session with a real Composio key has not been tried.

## Known gaps

- Recordings over 30 seconds need Sarvam's batch service.
- Sarvam's docs do not say which Odia code the document reader wants.
- Text over 2,000 characters has to be split. Sarvam has a separate service for whole documents, at ₹5 per 1,000 characters.
- Detecting the language before translating into English adds up to ₹0.35.
- Only Sarvam has been tried. A new app needs its own shortlist, wording and special handling in `agent/triage.py`, `toolkit/words.json`, `toolkit/prices.json` and `agent/runtime.py`.
