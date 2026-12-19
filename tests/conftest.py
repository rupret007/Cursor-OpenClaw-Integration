"""Keep the offline pytest suite away from a live OpenClaw install.

On a host where the OpenClaw CLI is installed (bobserver), server paths such as
runtime skill resolution ran the real `openclaw` binary: `skills install` wrote
into the live ~/.openclaw workspace and `gateway restart` restarted the live
gateway. Put a stub named openclaw first on PATH for the whole pytest session so
those calls fail locally, the same way they already fail on CI runners that have
no OpenClaw CLI. Production code is unchanged.
"""

from __future__ import annotations

import os
import shutil
import tempfile

STUB = """#!/bin/sh
# Test stub installed by tests/conftest.py. Never touches a live OpenClaw.
echo "openclaw: disabled in the offline pytest suite (tests/conftest.py)" >&2
exit 127
"""


def pytest_configure(config):
    directory = tempfile.mkdtemp(prefix="andrea-pytest-openclaw-stub-")
    stub = os.path.join(directory, "openclaw")
    with open(stub, "w", encoding="utf-8") as handle:
        handle.write(STUB)
    os.chmod(stub, 0o755)
    config._andrea_openclaw_stub_dir = directory
    config._andrea_original_path = os.environ.get("PATH")
    os.environ["PATH"] = directory + os.pathsep + (os.environ.get("PATH") or os.defpath)


def pytest_unconfigure(config):
    original = getattr(config, "_andrea_original_path", None)
    if original is None:
        os.environ.pop("PATH", None)
    else:
        os.environ["PATH"] = original
    directory = getattr(config, "_andrea_openclaw_stub_dir", None)
    if directory:
        shutil.rmtree(directory, ignore_errors=True)
