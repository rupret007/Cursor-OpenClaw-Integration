# Andrea Nano local media previews

**Staged only.** Jeff can review a caption or request one image, short video
or spoken clip. The [skill](../skills/andrea_media/SKILL.md) accepts no recipient
or callback URL and never attaches, uploads, sends or automatically retries media.

## Review a caption offline

From the repository root, pass one JSON request on standard input.

```sh
printf '%s\n' '{"kind":"video","text":"A canoe at dawn","caption":"First light  🛶","duration":8}' |
  PYTHONPATH=first-officer python3 -s -B skills/andrea_media/preview.py
```

The result is `{"kind":"video","caption":"First light  🛶","duration":"8 seconds"}`.
Only video requests with a duration include that field in the result.
Use `image`, `speech` or `video` for `kind`. A supplied `caption` selects review only.
The preview preserves the full caption, including whitespace and line breaks.
A separate prompt or script in `text` is optional. The usual project and topic
checks apply. Review runs without MiniMax, a video reader or a saved file.
Without an explicit `duration`, the result is just `{"kind": kind, "caption": caption}`:
the adapter returns the caption verbatim, runs no generation tool, and numbers
inside the caption never set a video duration.

## Host contract for generation

For a generation request with `text` and no `caption`, a successful preview
returns a local path on bobserver and a short description of the request.

The [adapter](../first-officer/andrea_media.py) invokes only
`~/work/setup/tools/minimax-media` for generation. It checks the project
and prompt locally before calling the tool. It passes an explicit model and
one literal prompt after `--`. The setup tool owns quota and credentials.
Exit 3 means media is on hold for the chat reserve. Do not retry or fall back.

| Request | Model | Receipt |
| --- | --- | --- |
| Image | `MiniMax-H3-Image` | Save the single [image result](https://platform.minimax.io/docs/api-reference/image-generation-t2i) from `data.image_urls` locally. |
| Short video | `MiniMax-H3` | A submitted task needs the setup reader below before it can yield an MP4. |
| Spoken clip | `speech-2.8-hd` by default, `speech-2.8-turbo` on request | Verify the MP3 under the tool's media directory. |

A request with `caption` is a local review only: it returns
`{"kind": kind, "caption": caption}` verbatim without calling the generation
tool or creating a file. Pixel dimensions or other words inside the caption
never change the requested video format. A video caption may carry an explicit
`"orientation"` of `portrait`, `landscape` or `square`; that value is returned
unchanged alongside the caption. Invalid kinds, protected names, non-string
captions or orientation on other kinds are refused locally.

An `ok` receipt with a matching model and a nonempty regular `file` under
`~/work/setup/jarvis/media` can be used directly. Downloaded results use
one public HTTPS GET to the result URL with pinned addresses, no redirect,
no credentials and no request body. Downloads are limited to 16 MiB per
image or 128 MiB per video. A signed URL, failed response, task ID or
missing file is never shown as a saved preview. When the tool times out or a
successful generation cannot be saved, warn Jeff that quota may already
have been used. Never return or retain an image download URL for a retry.

For video generation, the adapter checks lengths in both `text` and the optional
`duration` field. The field accepts whole seconds (1 to 600), a string with
seconds or minutes, or a list of those values. For unitless seconds use a JSON
integer or a zero-padded string such as `"008"`. Both `"008"` and `"008 seconds"`
pass `--duration=8` and show `(8 seconds)` in the preview description.

Each value must convert exactly to whole seconds. Signed values, malformed
fields and out-of-range lengths stop before generation. If different lengths
remain, Jeff gets a question before any reader is required or generation is
attempted. Try it offline.

```sh
printf '%s\n' '{"kind":"video","text":"A canoe at dawn, both 15 and 30 seconds"}' |
  PYTHONPATH=first-officer python3 -s -B skills/andrea_media/preview.py
```

The reply asks “Your video request asks for both 15 seconds and 30 seconds.
Which duration did you mean?” Neither length is selected.

Equivalent values such as `15` and `"0.25 minutes"` pass one `--duration=15`
before `--`. The description reports the requested length, without measuring
the file. Only requests without a duration use the model default. A tool
refusal never triggers a retry.

For a submitted video the adapter saves the decimal task ID in an owner-only
`.video-<reference>.pending` file in the media directory. If requested, the
duration in seconds goes on a second line so a later check can show it.
Receipts with only a task ID still work. If the bounded checks run out or
retrieval fails, the reply gives Jeff a random
12-letter local reference. On his explicit follow-up, the [skill](../skills/andrea_media/SKILL.md)
passes only `{"kind":"video","resume":"<reference>"}`. This checks the
existing job without running the generation tool. A missing or invalid
reference cannot trigger generation. The adapter removes the receipt on
a verified save or a confirmed job failure. Resumed previews use a generic
video description so the receipt never needs to store the prompt.

## Unapplied wiring

1. Stage [SKILL.md](../skills/andrea_media/SKILL.md),
   [preview.py](../skills/andrea_media/preview.py),
   [andrea_media.py](../first-officer/andrea_media.py) and
   [pinhttp.py](../first-officer/pinhttp.py) together in a trusted
   `andrea_media/` skill directory for the private owner only. Keep the
   directory outside model-writable storage. The host must verify the
   owner and require the existing execution approval for the specific request.
2. Video lengths require the [unapplied setup patch](../skills/andrea_media/minimax-media.diff)
   or equivalent support in `minimax-media`. The existing tool rejects the
   option. Never retry without it. The patch forwards integer seconds in
   the [generation payload](https://platform.minimax.io/docs/api-reference/video-generation-t2v).
   The parser can compare lengths outside the [H3 range of 4 to 15 seconds](https://platform.minimax.io/docs/api-reference/video-generation-v2-create).
   For example, `"1.5 minutes"` becomes `--duration=90`, which the patched
   tool refuses before submission. Setup must verify H3 support on its
   configured v1 endpoint before enabling generation.
3. For video, setup must supply a sibling `minimax_video_reader.py` with
   `get_json(path)` in that directory. It must use setup's authenticated,
   bounded GET client on `https://api.minimax.io`, refuse redirects, and
   return a parsed JSON object. Allow only the two paths below with decimal IDs.
   Do not give the skill a key, a general HTTP client or access to private files.
   The installed CLI has no result subcommand. Until this reader is present,
   the skill declines video **before submission**. Image and speech are independent.

   - [Task status](https://platform.minimax.io/docs/api-reference/video-generation-query)
     uses `/v1/query/video_generation?task_id=<id>`. Check at most 12 times,
     five seconds apart. Stop on failure or an inconsistent receipt.
   - [File metadata](https://platform.minimax.io/docs/api-reference/video-generation-download)
     uses `/v1/files/retrieve?file_id=<id>` once after success. The adapter
     matches both IDs before saving the returned video. A timeout or missing
     receipt does not authorize another generation.

4. For a separately authorized installation, merge only
   [the config fragment](../skills/andrea_media/openclaw.merge.json) into
   [skills.entries](https://docs.openclaw.ai/tools/skills-config). Preserve all
   other entries, `tools.deny`, exec approvals, model policy and sender restrictions.
   If the host cannot admit the skill under those controls, leave it off.
   Removing this entry and the staged skill restores the previous inventory.

## Setup owner note and read-only evidence

The December 28 handoff still reports that `minimax-media` refuses below
**10%** while `minimax-pace` uses Jeff's **5%** Andrea reserve from December 26,
2026 at 11:08 AM Central. The setup owner should verify which copy the skill
runs. The bobserver copy inspected December 26 at 1:39 PM Central compared
against **5%**, and the status output below does not establish the numeric
floor. The adapter honors either refusal without retrying. No setup file was
changed.

At 3:47 PM Central on December 26, 2026, the read-only command
`~/work/setup/tools/minimax-media status` on bobserver exited 0 and printed

```json
{"ok": true, "floor": "OUT_OF_USAGE clear (live % endpoint unavailable; verify before large video batches)", "key_present": true, "models": ["MiniMax-H3", "MiniMax-H3-Image", "speech-2.8-hd", "speech-2.8-turbo"]}
```

The live percentage was unavailable. This confirms the advertised models only.
Run `python3 -m pytest -q tests/first_officer/test_andrea_media.py` for the
offline checks. They use a temporary home, mocked media and synthetic reads.
No paid generation or live OpenClaw turn is part of this check.
