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
The skill reads and writes UTF-8 JSON. It preserves the full caption, including
accented letters, non-Latin text, whitespace and line breaks.
For example, `{"kind":"image","caption":"Ready?"}` returns exactly the same JSON object.
The question mark is part of the caption. Any surrounding quotation marks are preserved too.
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

A video request may include `"duration"` as a whole number of seconds from
1 to 600. For unitless seconds use a JSON integer or a zero-padded string
such as `"008"`. Both `"008"` and `"008 seconds"` mean eight seconds.
With units, `"90 seconds"` and `"1.5 minutes"` both give `"duration":"90 seconds"`
in a local caption review. For generation, both pass `--duration=90` before
the literal prompt separator `--`. The preview description shows the requested
length, not a measurement of the saved MP4. Without a duration, the adapter
omits the option and makes no length claim. Other kinds and invalid values
are refused before the tool runs. A rejected duration never triggers a retry.

For a submitted video the adapter saves the decimal task ID in an owner-only
`.video-<reference>.pending` file in the media directory. Only requests with
a duration add a second line containing the normalized seconds. Older ID-only
receipts still work. If the bounded checks run out or retrieval fails, Jeff
gets a random 12-letter local reference. On his explicit follow-up, the
[skill](../skills/andrea_media/SKILL.md)
passes only `{"kind":"video","resume":"<reference>"}`. This checks the
existing job without running the generation tool. A missing or invalid
reference cannot trigger generation. The adapter removes the receipt on
a verified save or a confirmed job failure. Resumed previews include the
requested seconds in a generic description. The receipt never stores the prompt.

## Unapplied wiring

1. Stage [SKILL.md](../skills/andrea_media/SKILL.md),
   [preview.py](../skills/andrea_media/preview.py),
   [andrea_media.py](../first-officer/andrea_media.py) and
   [pinhttp.py](../first-officer/pinhttp.py) together in a trusted
   `andrea_media/` skill directory for the private owner only. Keep the
   directory outside model-writable storage. The host must verify the
   owner and require the existing execution approval for the specific request.
2. The current setup CLI rejects `--duration`. The unapplied
   [setup patch](../skills/andrea_media/minimax-media.diff) adds the video
   option and sends integer seconds in the [generation payload](https://platform.minimax.io/docs/api-reference/video-generation-t2v).
   The offline parser range is wider than the [documented H3 range](https://platform.minimax.io/docs/api-reference/video-generation-v2-create)
   of 4 to 15 seconds. The patch allows the 90-second example in a dry run
   and refuses it before a paid submission. The setup owner must verify H3
   duration support on the configured v1 endpoint before enabling generation.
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
The Unicode check reads `tests/fixtures/media_caption_unicode.json` through an
ASCII input stream and verifies that the parsed caption equals `Café 東京`
before the skill writes its reply. No paid generation or live OpenClaw turn
is part of this check.
