# Ollama Studio — Cloud Cat

A single-window, standard-library-only chat client for a local Ollama model.
Every turn runs a **project-scoped multi-file file-tool loop** against an active
project folder, and an **engineering SIM** records ratings, distills lessons,
and injects the most relevant ones back into future prompts. ALWAYS RUN IN VM OR DOCKER FOR SAFETY

Designed to make sustained local coding practical on memory-constrained hardware:
work incrementally, preserve progress between tasks, and renew the context when
needed instead of treating a full context window as the end of a project.

No third-party Python packages are required (tkinter + urllib and other standard
library modules). Ollama and a compatible model are required separately.

## Run

* Windows: double-click `launch.bat`, or run `py -3 gui.py` from this folder.
* macOS / Linux: from the harness folder, run `python3 gui.py` with Python,
Tkinter and Ollama installed.
* Python 3.10+ recommended.
* Node.js LTS must be installed and available on `PATH` to use `run_javascript`.
* Ollama must be running and reachable, for example via `ollama serve` in a
terminal (if an Ollama server is not already running). The default endpoint is `http://localhost:11434`;
a custom host/port can be set on the **Settings** page (persisted to
`bench_settings.json`). The `OLLAMA_HOST` environment variable takes
precedence over the saved host setting when present.

## Secret

Click the tiny *REDACTED* 

## Appearance and lightweight rendering

Large panels use four small antialiased corner images and solid-color Tk
rectangles for their straight edges and interior. Resizing reuses the corner
images. Contiguous stream fragments are combined before insertion, preserving
text and event order, and idle queue polling runs less frequently. Streaming
avoids serializing empty tool-call arrays on every token. Exact block edits
skip character-offset maps for LF files and assemble mixed-newline edits in
one pass. These optimizations do not change prompts, sampling or tool calls.

### Cloud Cat styling

- Day mode uses near-white blush pink surfaces, rose, lilac and mint accents;
  night mode uses neutral black and charcoal grey surfaces with light grey text.
  The guarded red button and orange/red context warning retain their safety colors.
- Antialiased rounded cards, pill buttons, rounded input shells and scrollbars,
  subtle shadows, a little cat mascot (its expression follows busy/idle state),
  and decorative text kittens and hearts. Native text selection, editing and
  scrolling remain available. No new background animations or model requests.
- Readable upright sans-serif UI fonts (13 pt bold by default, larger headings);
  chooses Nunito Sans, Nunito, M PLUS Rounded 1c, Andika, Cabin, Clear Sans,
  Segoe UI or DejaVu Sans when installed. No handwriting fonts or font files
  bundled. The transcript uses a 13 pt bold monospaced font for code alignment;
  thinking text uses 12 pt bold upright type rather than italics.
- Default size 1440 × 950; minimum 1080 × 720, bounded by the display size.
  The compact context meter still warns at 75% and jitters at 90%+.
  Guarded bookmark and DCR are unchanged.
- `pastel_ui.py` contains the day/night palettes; antialiasing uses small Tk PhotoImage
  corner tiles and cached corner coverage, with event-driven repainting.

## Project layout

Live modules loaded by the GUI:

* `gui.py` — the app: chat window, inline rating bar, and in-window pages for
Project, SIM, and Settings (no pop-ups), a day/night theme toggle, and a
compact day/night context meter (orange at 75%, increasingly red with a
one-pixel warning animation at 90% and above), memory controls, and
per-answer stats line (tokens, tok/s,
GPU/CPU split when reported). Owns the streamed tool loop, emergency handoffs,
voluntary context resets, and physical unload/reload orchestration. Entry point.
* `multi_file_mode.py` — always-on file-tool loop, project scanner/state,
project-root-confined file tools, Python/Node.js test runners, Canvas First
project instructions, streamed tool-argument reconstruction, and transcript
persistence.
* `sim_memory.py` — engineering SIM: ratings, compact retrospectives, diary,
summary regeneration, and relevance-gated lesson injection.
* `ollama_client.py` — shared Ollama HTTP transport (streaming line iterator +
non-streaming call), server status probe, model-info endpoint (`/api/show`),
host configuration, connection-error detection, and verified model unloading
(`/api/generate` with `keep_alive: 0`, followed by `/api/ps`).
* `paths.py` — project-root paths, atomic text writes, JSONL persistence and
legacy data migration/cleanup.
* `bookmark_delta.py` — source snapshots, verified read coverage, bookmark
source deltas and task-driven project discovery.
* `pastel_ui.py` — the Cloud Cat day/night interface and custom controls.
* `kitty_arcade.py` — menu, progress and two optional ways to pass your time.
* `trophies.py` — achievements, vault.

## Data location

Settings and application data are saved beside `gui.py`; Multi-file transcripts
and their archives are grouped in `multi_file_memory/`:

* `bench_settings.json` — model, server host, sampling options, system prompt,
night mode, Continuous Loop Mode, and all SIM settings.
* `sim_diary.jsonl` — one JSON record per rated generation (rating first, then
the retrospective's lessons once it completes).
* `sim_summary.txt` — a small, deduplicated, frequency-ranked distillation of
the diary; this is what gets injected into prompts.
* `sim_error.txt` — diagnostics for a failed retrospective call.
* `multi_file_memory/multi_file_state.json` — active project root and the current
active conversation/tool transcript or latest handoff. It is saved but never
restored automatically;
use **Load memory** to import an older JSON archive manually. Previous sessions
and pre-reset transcripts are kept as timestamped JSON archives in the same
folder. Existing root-level `multi_file_state*.json` files are migrated there
automatically on startup without overwriting files.
* `thinking_logs/` — per-turn diagnostic logs with the assembled system prompt, streamed thinking and tool boundaries. Excluded from normal project scanning and context.
* `bench_source_context.txt` — legacy single-file source memory from the old
mode; deleted when a project session starts.

## Engineering SIM

After each answer, an inline rating bar appears at the bottom of the chat:
a 1–4 score plus an optional note. The flow is:

1. **Rating saved first.** The score and note are written to `sim_diary.jsonl`
before any model call, so a failed review never loses your feedback.
2. **Compact retrospective.** A short, token-bounded Ollama call reviews the
final answer and returns a small JSON object of
evidence, likely causes, successful methods, and concrete lessons. The
diary entry is updated and `sim_summary.txt` is regenerated with the most
repeated lessons ranked by frequency.
3. **Relevance-gated injection.** On each new prompt, `retrieve_sim_lessons()`
reads **only** the "MOST REPEATED LESSONS" section of `sim_summary.txt` and
scores each lesson against keywords in the current prompt. Only lessons that
actually match are injected (frequency breaks ties), capped by *max lessons
injected* and *max lesson characters*; if nothing matches, nothing is
injected so those tokens stay available for context. It does not load
full-sized reflections from the diary, so prompt context stays small no
matter how many entries exist.

SIM can be turned on/off from the **Settings** page; injection limits and the
retrospective token budget are adjustable there too. A **SIM…** page in the
top bar shows rating statistics and the ten most recent diary entries.

SIM is feedback-based memory, not model fine-tuning. Model weights are unchanged.
The retrospective is a separate bounded request after a rating, not a background
summarizer running during coding.

## Canvas First workflow

The project instructions encourage the model to think about intent and architecture
in natural language, inspect first, plan once, write concrete implementations promptly into project files,
and refine them through targeted edits. Files serve as the working canvas rather
than a separate scratch-memory system. Batch editing remains available, but the
model is not instructed to delay useful work to prepare a batch. Tests use small deterministic fixtures and actual source; control direction must be conventional and verified.

## Multi-file project mode

### Task-driven project discovery

Choosing a project folder archives the previous conversation (if any), starts
an empty project session, and returns to Chat. No model request, recursive
source preload, or synthetic STANDBY message occurs. The context meter starts
at zero for the new conversation; the existing runner is not forcibly unloaded.
The bookmark is available immediately, even before the first prompt. Taking a
bookmark still captures the disk snapshot locally for DCR; it does not send the
source to the model.

Before the first model request (or an immediate bookmark), the harness collects
an initial file inventory using the existing root-confined scanner. It includes
relative paths and sizes, not file contents, and is bounded to about 12,000
characters. The inventory is attached to the existing system message, not sent
as a separate model request or stored in conversation history. It stays fixed
for the session so the prompt prefix remains stable; use list_project_files
when current contents or a more complete listing are needed. The model can
consult relevant README/roadmap/project-map files, search, and read specific
source sections. Full-project reads remain available when justified by the task.
Startup and manual Load memory behavior are unchanged.

Tool-loop guidance is advisory: a per-turn bounded fingerprint tracker notices
identical calls with identical results (every third occurrence without a
confirmed file edit), and consecutive execution timeouts (every second one).
It appends a short diagnostic suggestion to the actual tool result. It does not
skip tools, impose a round cap, or make extra inference requests. Execution
output compresses identical conventional Python tracebacks and long runs of
identical lines, preserving distinct diagnostics and retaining both the head and
tail if the existing stdout/stderr size limits are exceeded. Source reads are
not compressed. GUI tests should terminate automatically and use bounded waits.

Streamed calls are assembled by call identity/index, including Ollama's nested
function index. A partial final chunk cannot replace earlier arguments. Malformed
calls produce a diagnostic without executing. Edit mismatches return a bounded
excerpt of the actual file; replacements remain exact and transactional. Stop
skips pending calls. Test subprocess output uses temporary files to avoid hangs
from descendant-owned output pipes; timeout/cancellation kills the direct test
process, not necessarily all its descendants. Very long inline snippets use stdin
to avoid Windows command-line limits. For JavaScript tests, use the direct Node
runner; if wrapping a test in Python, propagate the child process exit status.

Multi-file mode is **always on** in this client. Every chat turn runs the
file-tool loop against the active project folder (it defaults to the app's own
folder; use **Project…** in the top bar to point it at a different one). The
model receives these tools (file operations are confined to the selected folder):

* `list_project_files` — list files relative to the root (build/dependency/VCS
directories excluded).
* `read_file` — read a text file with explicit completion/EOF reporting. Files under
100,000 characters are read normally; files at or above 100,000 characters
default to two balanced parts split near the character midpoint, preferring a
nearby line boundary when one is available. Request `part=2` to retrieve the
second half. Explicit line ranges remain available.
* `search_project` — case-insensitive literal search across text files.
* `write_file` — create a new file anywhere under the root (parent folders are
created automatically), or replace an existing one with `overwrite=true`.
Writes are atomic.
* `replace_in_file` — replace an exact text block (preferred for small edits;
by default the target must occur exactly once, or set `replace_all=true`).
* `batch_edit_files` — apply many exact-block replacements in a single call,
across any number of files. Edits are staged in order per file and committed
with one atomic write only when every edit for that file succeeds. A failed
edit rolls back that file's staged changes; other files remain independent.
Results identify applied, failed, rolled-back, and skipped edits.
* `run_python` — execute a Python snippet in the project with the same
interpreter and print stdout/stderr and the exit code (with a timeout).
* `run_javascript` — execute a project-relative JavaScript file or inline
JavaScript with Node.js, optional script arguments, captured output, and a timeout.

The file tools block absolute paths, directory traversal, symlink escapes, and excluded dependency
directories. **Important:** Python and Node.js subprocess execution is not sandboxed; code runs with the same OS permissions as the harness. Only run trusted project code and inspect scripts before executing them.
Complete tool-call/tool-result pairs are persisted after each tool round for
manual recovery. A new application instance always starts with empty chat
history; use **Load memory** when you explicitly want to resume an older JSON
transcript.

## Live intervention and conversation scrolling

During a normal generation, a Live intervention entry appears immediately above
Your message. Type a correction or extra instruction and press Enter or
**Interrupt & resume**. The worker closes the current response stream, keeps
available draft text in the transcript, discards unexecuted streamed tool calls,
and appends the correction as a new user message. It then continues the same
turn with the existing messages and tools. It does not unload the runner or
make a separate summarization request. Actual context-cache reuse depends on
Ollama and the model's chat template. During a committed tool-call batch or a
Continuous Loop handoff, a correction waits for that safe boundary; already
executed operations are not undone. Stop still stops rather than auto-resuming.
One intervention can be queued at a time, and unsent drafts are retained in the
intervention entry. An intervention is logged once it is persisted.

The chat follows streamed text only while the end is visible. Scroll up using
the mouse, keyboard or scrollbar to read older output without being pulled back.
Return to the bottom or click **↓ Latest** to follow the live response again.
Neither scrolling nor the intervention UI adds background model polling.

## Renewable context and Continuous Loop Mode

The live meter estimates context from serialized messages and tool definitions
(roughly three characters per token, plus a 128-token allowance) and streamed
thinking, content and tool-call data. Thinking counts even if hidden in the UI.
The meter is refreshed during generation and uses Ollama's reported prompt and
output counts when available at completion. No tokenizer dependency or Ollama
console-log monitor is required.

There are two planned reset paths:

* **Voluntary reset:** the model calls `reset_context` at a useful task boundary.
It supplies its own handoff, then continues with the remaining work.
* **Emergency handoff:** with **Continuous Loop Mode** enabled, the harness
checks the estimated context before requests and during streaming. At the
configured safety margin, it interrupts the stream, preserves available partial
output, and sends an emergency instruction to the same model with the current
conversation. Tools and thinking are disabled for this handoff request; its
output budget adapts to the estimated space remaining (up to 4,096 tokens).
The outgoing context selects what its successor needs to know.

For either path, the harness:

1. Persists and archives the previous transcript before replacing it.
2. Saves the handoff and original user requests as the new active history,
retaining the current system instructions and project root.
3. Closes the stream and requests a physical model unload via Ollama's
`/api/generate` endpoint with `keep_alive: 0`.
4. Waits for `/api/ps` to confirm that the selected model is no longer loaded
(90-second default timeout; Stop can cancel the wait). The Ollama server
itself is not restarted.
5. Continues the same turn; the next chat request reloads the model using the
compact handoff. The successor may reread relevant files as needed.

The physical reset is intended to reclaim runner allocations between contexts.
It adds model reload time but no extra generated tokens by itself. Confirmation
from `/api/ps` is not a measurement of physical RAM or VRAM reclamation. An
unload or persistence failure stops automatic continuation; the saved handoff
or archive is available for recovery.

An eligible unexpected stream failure can also trigger one automatic recovery
per user turn when Continuous Loop is enabled. This path carries forward the
partial output already generated (including thinking) rather than requesting
another summary. Incomplete tool calls are not executed. A server that is
unreachable or a failed emergency handoff is not automatically retried in this
way. A 50-reset guard limits repeated resets in a single turn.

Clearing the visible chat is not the same as clearing the active context.

### Experimental guarded bookmark + Differential Context Restoration (private build)

The small covered red switch next to **Continuous Loop Mode** takes two clicks:
open the animated safety cover, then press the red switch. The cover closes
after each activation. The first activation displays **Bookmarked** and
captures the active conversation (including tool calls/results), system prompt,
visible chat, and a RAM-only snapshot of project files. Bookmark only while idle
and after any SIM review finishes. The initial file scan may take longer on
large projects.

Make changes normally, including through Continuous Loop handoffs. Open the
cover and press red again to **Revert**. If a chat is running, the harness
requests Stop and waits for its worker to exit. It compares the current files
with the original snapshot, unloads the model and verifies its absence through
`/api/ps`, replaces the active JSON with the original bookmarked history plus
one cumulative source delta, and replays that history on a fresh runner with a
one-token output budget. The output is discarded and replay tools never execute.
An empty bookmark with no source changes leaves the runner unloaded. The meter
uses Ollama's reported replay counts, not saved or fabricated counts. A replay
failure leaves the restored transcript available for the next prompt. A scan,
unload or persistence failure retains the bookmark for retry.

**Differential Context Restoration (DCR):** SHA-256 detects net changes on disk;
Python produces unified text diffs with two context lines, complete new-file
contents when they fit, deletion notices, and identical-content rename notices.
Unchanged files are not reinjected. Full, ranged and two-part `read_file`
results are checked against the bookmarked source to distinguish verified
source coverage from unseen or stale code. Stale source is flagged for rereading.
Files larger than 2 MiB, binary and non-UTF-8 files are fingerprinted but their
contents are not retained for diffing. Dependency/build directories, links and
harness-generated settings/SIM/transcript data are excluded. The snapshot never
writes to project files. No model calls are needed to calculate changes.

If the changes are too large for the estimated remaining context, the harness
prioritizes the changed-file inventory and tells the model to read omitted
source as needed. A very large inventory is replaced by a compact warning.
Replay is skipped if the restored transcript is estimated near the context
limit. Estimates are not exact tokenizer measurements; the actual model and
Ollama version determine final token usage.

The original bookmark remains reusable after every revert. Subsequent reverts
replace, rather than accumulate, delta messages. Use **Release** to discard the
bookmark and keep the current conversation and file edits; you can then place a
new bookmark. While a bookmark is active, SIM rating/learning and new automatic
handoff archives are suppressed. The branch still uses the active recovery JSON,
which is overwritten on revert. Project switching, Load memory and model/server
settings remain locked until Release. Existing archives and SIM lessons are
preserved. The bookmark is lost when the application restarts.

This is context rollback, not filesystem undo: file edits, subprocess side
effects and other external changes remain. It does not securely erase disk
sectors or server logs. Runner unload affects other clients sharing that model.
Ollama stays running; exact checkpoint logs and GPU behavior depend on its
version. The full runner is unloaded rather than directly editing internal KV
checkpoints. Avoid external file edits during snapshot/replay; this is not a
filesystem transaction.

### Tuning the emergency margin

This version uses a 1,000-token Continuous Loop safety margin in `gui.py`
(`ChatApp.worker`). The margin is not a Settings field. To change it, adjust
both checks (`base >= limit - 1000` and `used >= limit - 1000`) and the matching
warning text. LINES 1675, 1742, 1838. The separate DCR reserve is 2,000 tokens. The context window itself is adjustable in Settings (`num_ctx`). LINE 1694 FOR MAX GENERATED HANDOFF TOKENS.

Choose a context size and safety margin appropriate to your model and hardware. Smaller margins
reduce the room for estimation errors and handoff generation. Extremely large
tool results or accumulated history can leave insufficient space for a safe
handoff; in that case the harness stops and retains history.

Continuous Loop extends the duration of a project, not the model's actual
context capacity. Handoffs are lossy, and individual tasks must still fit into
a usable context. Long-run reliability and cross-platform behavior require
further testing.

## Settings page fields

Ollama server address with a live reachability probe, model, context
(`num_ctx`), temperature, top-p, repeat penalty, max output tokens, system
prompt, SIM enabled, show thinking stream, SIM retrospective tokens, SIM max
lessons injected, and SIM max lesson characters. A **Night** toggle in the top
bar switches the whole window between day/night themes (persisted as
`night_mode`). After each answer, a stats line shows token count, tok/s, and
the GPU/CPU layer split when available from Ollama's `/api/show`. Continuous
Loop Mode is toggled in the chat window and persisted in settings.
