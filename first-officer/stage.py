#!/usr/bin/env python3
"""Build a private First Officer candidate from a verified release inventory."""

import argparse
import hashlib
import importlib.util
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile


BASELINE = "daf8df40c3b03440d69db6b61a271362b4b442551c7d3648b0b87c6f8b046ecf"
SEGMENT1 = "ed545847333ee1691824cd8e3b0a528882b2b11c7f2479c1f63af9a0e8def456"
CAPTAIN = "2df63b9d08cb2a6741c626db5469d5fd71add93a31ed87abed9fdfbc061ac802"
ANDREA_SUMMARY = "61ff4565dd5638a886effefbd720c92a17b7388acbc6eeaffb7779f78d3f1b36"
PRO_PATCH = "5fb3271fb5c59a71d138bd8f7fbbc828a71c9519a6bf1395e310be641feadf83"
PRO_TYPING = "1faa6a4cdaddc7543b25fc8625979e1911fee5aa1ea37dfaa4ca6f4d44a97bb1"
PRO_WEATHER = "74a18ac18670ceaf02d2b726e208a504486811b622a261744d63c17ef93ccdc7"
PRO_RECEIPTS = "f07564936486600346d10ebe68bbf982d92a025f581a34d1c494ba0f03008178"
# The narrow summary release has receipt hooks but still uses the weather router adapter.
PRO_SUMMARY_RECEIPTS = "452489ce6c23093549875d3819f593a257bb2c972d9d21d7beeaa4916dba2e78"
SUPPORTED_BASES = (BASELINE, SEGMENT1, CAPTAIN, ANDREA_SUMMARY, PRO_PATCH, PRO_TYPING, PRO_WEATHER,
                   PRO_RECEIPTS, PRO_SUMMARY_RECEIPTS)
# An installed overlay is a rollback source only. Do not apply the older
# style/receipt/router transforms to code that already contains them.
PROJECT_PRIOR = "fc260b8fdc3b10ddf0444fa5ba13a8a806ccc3b042b4e470ed3af6f977458fe9"
PROJECT_TARGET = "8ca247adb8d92e104557082a6e6d9b926291945bc9cdf9a236b69a33c87bd020"
SWITCH_BASES = (*SUPPORTED_BASES, PROJECT_PRIOR)
ROLLBACK_SLOT = "4759047e8a16d1691499d55c4b6656882e67bc2275a3297d2283aa9b01538753"
RUNTIME = Path("round6/runtime")
MODULES = ("andrea-mac.mjs", "andrea-ssh.mjs", "benchmark.mjs", "captain.mjs", "captain-state.py", "continuity.mjs", "direct-receipts.mjs",
           "dispatch.mjs", "drive.mjs", "evidence-policy.mjs", "grokbot.mjs", "host-release.mjs", "model-router.mjs", "pro-socket.mjs", "project-brief.mjs", "register.mjs", "review-worker.mjs", "runner-quota.py",
           "text-drafts.mjs", "tools.mjs", "weather.mjs")
OVERLAY = Path(__file__).resolve().parent / "segment1"
QUEUE_MODULES = {
    "queue-runtime/lanes/queue.py": "lanes/queue.py",
    "queue-runtime/pinhttp.py": "pinhttp.py",
    **{f"queue-runtime/{name}.py": f"{name}.py" for name in (
        "standby", "standby_broker", "standby_channel", "standby_child", "standby_host", "standby_launch",
        "standby_memory", "standby_queue", "standby_telegram", "telegram_owner",
    )},
    "queue-runtime/workers/hatchet-review.py": "workers/hatchet-review.py",
    "queue-runtime/workers/hatchet-project.py": "workers/hatchet-project.py",
    "queue-runtime/workers/project-worker.py": "workers/project-worker.py",
    "queue-runtime/workers/restate-review.mjs": "workers/restate-review.mjs",
}


def overlay_sources():
    return {
        **{name: OVERLAY / name for name in MODULES},
        **{name: OVERLAY.parent / source for name, source in QUEUE_MODULES.items()},
    }
INVENTORY = "SHA256SUMS"
SAFE_NAME = re.compile(r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*")
COMMIT = re.compile(r"[0-9a-f]{40}")


def digest(payload):
    return hashlib.sha256(payload).hexdigest()


def verify_inventory(root, expected):
    inventory = root / INVENTORY
    if not inventory.is_file() or inventory.is_symlink():
        raise ValueError("Missing release inventory")
    payload = inventory.read_bytes()
    if digest(payload) != expected:
        raise ValueError("Release inventory does not match its pin")
    entries = {}
    for line in payload.decode("utf-8").splitlines():
        checksum, separator, name = line.partition("  ")
        path = PurePosixPath(name)
        if separator != "  " or not re.fullmatch(r"[0-9a-f]{64}", checksum) or not SAFE_NAME.fullmatch(name):
            raise ValueError("Invalid release inventory")
        if "." in name.split("/") or ".." in path.parts or name == INVENTORY or name in entries:
            raise ValueError("Unexpected path in release inventory")
        entries[name] = checksum
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ValueError("Unexpected file type in release")
        if path.is_file():
            actual.add(path.relative_to(root).as_posix())
    if actual != {*entries, INVENTORY}:
        raise ValueError("Release files do not match the inventory")
    for name, checksum in entries.items():
        if digest((root / name).read_bytes()) != checksum:
            raise ValueError("Release file does not match the inventory")


def replace_once(text, original, updated):
    if text.count(original) != 1:
        raise ValueError("Round 13 source did not match the expected edit")
    return text.replace(original, updated, 1)


def write_source(path, text):
    mode = stat.S_IMODE(path.stat().st_mode)
    path.chmod(mode | stat.S_IWUSR)
    path.write_text(text, encoding="utf-8", newline="\n")
    path.chmod(mode)


def wire_dispatch(root):
    conductor = root / RUNTIME / "first-officer-conductor.mjs"
    text = conductor.read_text(encoding="utf-8")
    text = replace_once(text, "import incumbent from '../../first-officer-conductor.mjs';", """\
import incumbent, { statusTopic } from '../../first-officer-conductor.mjs';
import { controlIntent, routeFor } from '../../intent.mjs';
import { redacted } from '../../trace.mjs';
import { createAndreaReader, readPrivateConfig } from './andrea.mjs';
import { registerSegmentOne } from './segment1/register.mjs';""")
    text = replace_once(text, "import { incomingOwner } from './owner.mjs';",
                        "import { incomingOwner, telegramOwner } from './owner.mjs';")
    text = replace_once(text, "    registerMemory(api);", """\
    const memoryCommands = registerMemory(api);
    registerSegmentOne(api, memoryCommands, {
      statusTopic, controlIntent, routeFor, redacted, createAndreaReader, readPrivateConfig,
      incomingOwner, telegramOwner, parseRequest, gateStatus, quotaStatus, githubReply,
    });""")
    write_source(conductor, text)


def wire_memory(root):
    memory = root / RUNTIME / "memory.mjs"
    text = memory.read_text(encoding="utf-8")
    text = replace_once(text, "  const pending = new Map();", "  const pending = new Map();\n  const commands = new Map();")
    text = replace_once(text, "    api.registerCommand({", "    const command = {")
    text = replace_once(text, "\n    });\n  }\n", "\n    };\n    commands.set(kind, command);\n    api.registerCommand(command);\n  }\n")
    ending = "\n  } });\n}\n"
    text = replace_once(text, ending, "\n  } });\n  return commands;\n}\n")
    write_source(memory, text)


def wire_captain(root):
    conductor = root / RUNTIME / "first-officer-conductor.mjs"
    text = conductor.read_text(encoding="utf-8")
    text = replace_once(text, "import { githubReply } from './github.mjs';",
                        "import { get as getGithub, githubReply } from './github.mjs';")
    text = replace_once(text, "parseRequest, gateStatus, quotaStatus, githubReply,",
                        "parseRequest, gateStatus, quotaStatus, githubReply, getGithub,")
    write_source(conductor, text)

    gate = root / "status-replies.mjs"
    text = gate.read_text(encoding="utf-8")
    # The publisher uses sparse counts. A current, explicitly idle lock
    # and a missing running count support the same reading as zero.
    text = replace_once(text, "snapshot.gate_counts?.running === 0",
                        "snapshot.gate_counts && (snapshot.gate_counts.running ?? 0) === 0")
    write_source(gate, text)


def wire_telegram_style(root):
    """Leave explicit status and approval handlers alone. Keep ordinary answers conversational."""
    replies = root / "telegram-replies.mjs"
    text = replies.read_text(encoding="utf-8")
    text = replace_once(text, "start every final answer with the current acting conductor line below, ",
                        "you are Andrea, Jeff’s personal assistant. Omit conductor labels and links, ")
    start = text.index("function cleanFallback(")
    end = text.index("export function createTelegramReplies", start)
    body = text[start:end].replace(r"${roleLine(lease)}\n", "")
    body = replace_once(body, "content.trim().replace(roleStart, '')",
                        r"content.trim().replace(roleStart, '').replace(/\[([^\]\r\n]+)\]\(https?:\/\/[^\s)]+\)/gi, '$1')")
    write_source(replies, text[:start] + body + text[end:])


def wire_direct_receipts(root):
    """Reuse the owner's final-only delivery queue, including its expiry."""
    replies = root / "telegram-replies.mjs"
    text = replies.read_text(encoding="utf-8")
    text = replace_once(text, "  function rememberFinal(turn, text) {",
                        "  bindDirectReceipts(api, ownerDm, trace, rememberFinal);\n"
                        "  function rememberFinal(turn, text) {")
    text = replace_once(text, "trace.event(turn, 'reply', { text });",
                        "trace.event(turn, 'reply', { text: turn.direct ? undefined : text });")
    text = replace_once(text, "trace.event(turn, 'delivery', { text: event.content,",
                        "trace.event(turn, 'delivery', { text: turn.direct ? undefined : event.content,")
    write_source(replies, "import { bindDirectReceipts } from './round6/runtime/segment1/direct-receipts.mjs';\n" + text)


def wire_route_trace(root):
    """Trace the provider selected by the same router used for the host override."""
    replies = root / "telegram-replies.mjs"
    text = replies.read_text(encoding="utf-8")
    text = replace_once(text, "turn.route = `litellm/${selection.model}`;",
                        "turn.route = `${fastProvider}/${selection.model}`;")
    text = replace_once(text, "name: selection.model, provider: 'litellm',",
                        "name: selection.model, provider: fastProvider,")
    source = "import { fastProvider } from './round6/runtime/segment1/model-router.mjs';\n"
    write_source(replies, source + text)


def wire_model_router(root, *, already_wired):
    conductor = root / "first-officer-conductor.mjs"
    text = conductor.read_text(encoding="utf-8")
    marker = "import { ownerFallbacks } from './round6/runtime/model-failover.mjs';"
    if already_wired:
        text = replace_once(text, marker + "\n", "")
        text = replace_once(text, "await routeOwnerModel(event, api.config, routeFor, ownerFallbacks)",
                            "routeOwnerModel(event, api.config, routeFor)")
        write_source(conductor, text)
        return
    text = replace_once(text, marker, "import { fastProvider, routeOwnerModel } from './round6/runtime/segment1/model-router.mjs';")
    original = """\
      const route = routeFor(event.prompt, event.attachments);
      const configured = api.config?.agents?.defaults?.model?.fallbacks ?? [];
      const selection = {
        ...route,
        fallbacks: [...new Set([...configured.filter((id) => id.startsWith('litellm/gemini-')),
          ...route.fallbacks, ...configured])].filter((id) => id !== `litellm/${route.model}`),
      };
      traceRoute(event, ctx, selection);
      return { modelOverride: selection.model, providerOverride: 'litellm', fallbacksOverride: await ownerFallbacks(api.config, `litellm/${selection.model}`, selection.fallbacks) };"""
    updated = """\
      const selection = routeOwnerModel(event, api.config, routeFor);
      traceRoute(event, ctx, selection);
      return { modelOverride: selection.model, providerOverride: fastProvider, fallbacksOverride: selection.fallbacks };"""
    write_source(conductor, replace_once(text, original, updated))


PACKAGED_CANARY = Path("round6/runtime/addons/index.mjs")
PACKAGED_SKILLS = (
    (Path("round6/runtime/addons/skills/security-ship-gate/SKILL.md"),
     "the dashboard verify allowlist address Jeff already set"),
    (Path("round6/runtime/addons/skills/instinct-with-bob-and-andrea/SKILL.md"),
     "the Instinct legal opt-out address in their terms"),
)


def _packaged_scanner():
    """The files-only scanner. Exemptions stay exact strings in that module."""
    cached = getattr(_packaged_scanner, "module", None)
    if cached is not None:
        return cached
    path = Path(__file__).resolve().parent / "privacy" / "scan.py"
    spec = importlib.util.spec_from_file_location("fo_stage_scan", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _packaged_scanner.module = module
    return module


def _rewrite_log_canary(text, scanner):
    """Point the packaged log canary at the existing bearer fixture."""
    if "FO_ADDONS_LOG_CANARY" not in text:
        return text
    lines = text.splitlines(keepends=True)
    found = 0
    rewritten = []
    fixture = scanner.BEARER_FIXTURE
    for line in lines:
        if "FO_ADDONS_LOG_CANARY" not in line:
            rewritten.append(line)
            continue
        found += 1
        matches = list(scanner.BEARER.finditer(line))
        if len(matches) != 1:
            raise ValueError("Packaged log canary did not match the expected bearer")
        start, end = matches[0].span(1)
        if line[start:end] != fixture:
            line = line[:start] + fixture + line[end:]
        rewritten.append(line)
    if found != 1:
        raise ValueError("Packaged log canary did not match the expected bearer")
    return "".join(rewritten)


def _rewrite_skill_emails(text, placeholder, scanner):
    """Replace every email address in one packaged skill document."""
    if scanner.EMAIL.search(placeholder):
        raise ValueError("Packaged skill placeholder is an email address")
    updated = scanner.EMAIL.sub(lambda _match, replacement=placeholder: replacement, text)
    if scanner.EMAIL.search(updated):
        raise ValueError("Packaged skill document still contains an email address")
    return updated


def sanitize_packaged_prior_bundle(root):
    """Rewrite packaged canary and skill files before the candidate inventory is sealed.

    Only the log-canary bearer and emails in the two skill documents change.
    Any other bearer-shaped token or email remains for the files-only scan.
    """
    scanner = _packaged_scanner()
    canary = root / PACKAGED_CANARY
    if canary.is_file() and not canary.is_symlink():
        text = canary.read_text(encoding="utf-8")
        updated = _rewrite_log_canary(text, scanner)
        if updated != text:
            write_source(canary, updated)
    for name, placeholder in PACKAGED_SKILLS:
        path = root / name
        if not path.is_file() or path.is_symlink():
            continue
        text = path.read_text(encoding="utf-8")
        updated = _rewrite_skill_emails(text, placeholder, scanner)
        if updated != text:
            write_source(path, updated)


def _reviewed_overlay(head):
    repo = OVERLAY.parents[1]

    def git(*args):
        try:
            return subprocess.run(["git", "-C", str(repo), *args], check=True,
                                  capture_output=True, encoding="utf-8").stdout
        except (OSError, subprocess.SubprocessError):
            raise ValueError("Could not read the reviewed checkout") from None

    if not COMMIT.fullmatch(head) or git("rev-parse", "--verify", "HEAD").strip() != head:
        raise ValueError("The checkout does not match the reviewed head")
    if git("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none"):
        raise ValueError("The reviewed checkout must be clean")
    return {name: git("show", f"{head}:{path.relative_to(repo).as_posix()}")
            for name, path in overlay_sources().items()}


def wire_native_evidence(root):
    """Opt-in only. The original approval-backed exec branch is left intact."""
    conductor = root / "first-officer-conductor.mjs"
    text = conductor.read_text(encoding="utf-8")
    anchor = "  register(api) {"
    text = replace_once(text, anchor, anchor + "\n    const evidence = evidencePolicy(api, telegramOwner);"
                        "\n    api.on('before_agent_run', (event, ctx) => evidence.beforeRun(event, ctx));")
    text = replace_once(text, "        toolsAllow: [],",
                        "        toolsAllow: evidence.offer(ctx, allowedOwner && !approvalPlans.has(ctx.runId)),")
    anchor = "      const state = approvalPlans.get(event.runId ?? ctx.runId);"
    text = replace_once(text, anchor, anchor + """
      if (event.toolName === 'andrea_project_progress') {
        return evidence.check(event, ctx, Boolean(state));
      }""")
    anchor = "      approvalPlans.delete(runId);"
    text = replace_once(text, anchor, anchor + "\n      evidence.end(runId);")
    imports = ("import { evidencePolicy } from './round6/runtime/segment1/evidence-policy.mjs';\n"
               "import { telegramOwner } from './round6/runtime/owner.mjs';\n")
    runtime = root / RUNTIME / "first-officer-conductor.mjs"
    anchor = "    registerSegmentOne(api, memoryCommands, {"
    wired = replace_once(runtime.read_text(encoding="utf-8"), anchor, anchor + "\n      nativeEvidence: true,")
    replies = root / "telegram-replies.mjs"
    delivery = replies.read_text(encoding="utf-8")
    delivery = replace_once(delivery, "  const finals = new Map();",
                            "  const finals = new Map();\n  const receipts = createFinalReceipts(owner);")
    delivery = replace_once(delivery, "records.push({ text, turn });",
                            "records.push({ text, turn, confirm: takeDeferred(api, ctx) });")
    anchor = "    runs.set(ctx.runId, record.turn);"
    delivery = replace_once(delivery, anchor, anchor + """
    receipts.bind(record, records, prompt, ctx);""")
    delivery = replace_once(delivery, "    queue.push(turn);", """    queue.push(turn);
    receipts.queued(queue);""")
    anchor = "    const turn = rows?.shift();"
    delivery = replace_once(delivery, anchor, "    const turn = receipts.take(rows, event, ctx);")
    write_source(conductor, imports + text)
    write_source(runtime, wired)
    write_source(replies, "import { createFinalReceipts, takeDeferred } from './round6/runtime/segment1/evidence-policy.mjs';\n" + delivery)


def stage_release(baseline, destination, *, reviewed_head=None, native_evidence=False):
    baseline = baseline.resolve(strict=True)
    destination = destination.resolve(strict=True)
    if not destination.is_dir() or destination.is_relative_to(baseline):
        raise ValueError("Choose a staging directory outside the release")
    pin = digest((baseline / INVENTORY).read_bytes())
    if pin not in SUPPORTED_BASES:
        raise ValueError("Choose a verified First Officer bundle from a supported release")
    verify_inventory(baseline, pin)
    sources = (_reviewed_overlay(reviewed_head) if reviewed_head is not None else
               {name: path.read_text(encoding="utf-8") for name, path in overlay_sources().items()})
    with tempfile.TemporaryDirectory(prefix=".fo-stage-", dir=destination) as temp:
        working = Path(temp) / "bundle"
        shutil.copytree(baseline, working, symlinks=True)
        verify_inventory(working, pin)
        # copytree preserves the immutable store's 0555 directory modes.
        # Only the verified private copy may receive new overlay files.
        for directory in (working, working / RUNTIME, working / RUNTIME / "segment1"):
            if directory.is_dir():
                directory.chmod(stat.S_IMODE(directory.stat().st_mode) | stat.S_IWUSR)
        install = working / RUNTIME / "segment1"
        install.mkdir(exist_ok=True)
        for name, source in sources.items():
            target = install / name
            target.parent.mkdir(exist_ok=True, parents=True)
            if target.exists():
                write_source(target, source)
            else:
                target.write_text(source, encoding="utf-8", newline="\n")
        if pin == BASELINE:
            wire_dispatch(working)
            wire_memory(working)
        if pin not in (PRO_WEATHER, PRO_RECEIPTS, PRO_SUMMARY_RECEIPTS) and (working / "telegram-replies.mjs").is_file():
            wire_telegram_style(working)
        if pin not in (PRO_RECEIPTS, PRO_SUMMARY_RECEIPTS) and (working / "telegram-replies.mjs").is_file():
            wire_direct_receipts(working)
        if pin != PRO_RECEIPTS:
            wire_model_router(working, already_wired=pin != BASELINE)
        if (working / "telegram-replies.mjs").is_file():
            wire_route_trace(working)
        if pin in (BASELINE, SEGMENT1):
            wire_captain(working)
        if native_evidence:
            wire_native_evidence(working)
        sanitize_packaged_prior_bundle(working)
        names = sorted(file.relative_to(working).as_posix() for file in working.rglob("*")
                       if file.is_file() and file.name != INVENTORY)
        manifest = "".join(f"{digest((working / name).read_bytes())}  {name}\n" for name in names).encode("utf-8")
        write_source(working / INVENTORY, manifest.decode("utf-8"))
        release = digest(manifest)
        verify_inventory(working, release)
        candidate = destination / f"first-officer-{release}"
        if candidate.exists() or candidate.is_symlink():
            raise ValueError("Candidate already exists in the staging directory")
        working.chmod(0o700)
        working.rename(candidate)
    return release


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path, help="Verified First Officer release directory")
    parser.add_argument("staging_directory", type=Path, help="Private directory for the candidate")
    parser.add_argument("--native-evidence", action="store_true",
                        help="Stage the opt-in OpenClaw read-only evidence hook. Does not activate it.")
    parser.add_argument("--reviewed-head", help="Full approved Git commit for the overlay")
    args = parser.parse_args()
    os.umask(0o077)
    try:
        print(stage_release(args.baseline, args.staging_directory, reviewed_head=args.reviewed_head,
                            native_evidence=args.native_evidence))
    except (OSError, ValueError) as error:
        # OS exceptions can disclose local paths or unexpected filenames.
        print(str(error) if type(error) is ValueError else "Could not read or stage the release", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
