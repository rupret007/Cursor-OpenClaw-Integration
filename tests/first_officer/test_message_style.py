import subprocess
import sys
from importlib import import_module
from pathlib import Path

import pytest

style = import_module("first-officer.message_style")


@pytest.mark.parametrize(("raw", "expected"), [
    ("Yes—tomorrow – after sound-check - OK?", "Yes, tomorrow, after sound-check, OK?"),
    ("Thanks! — See you then.", "Thanks! See you then."),
    ("— First\n– Second —", "First\nSecond."),
    ("7–9, 12-15, 2 - 4, +1-202-555-0123", "7–9, 12-15, 2 - 4, +1-202-555-0123"),
    ("See https://example.test/a—b?q=x–y — later", "See https://example.test/a—b?q=x–y, later"),
    ("Run `a - b` — then\n```py\nx = a - b  # —\n```", "Run `a - b`, then\n```py\nx = a - b  # —\n```"),
    ("~~~\nx - y\n~~~ and ``a ` - b``", "~~~\nx - y\n~~~ and ``a ` - b``"),
])
def test_punctuation_protects_literals(raw, expected):
    assert style.normalize_punctuation(raw) == expected
    assert style.normalize_punctuation(expected) == expected


def test_identity_is_added_once_before_binding_and_removed_for_edits():
    body = "All set — see you soon.\n– Andrea, Jeff's personal assistant"
    expected = "Hi Travis, this is Andrea, Jeff's personal assistant. All set, see you soon."
    assert style.outbound_text(body, recipient="Travis") == expected
    assert style.outbound_text(expected) == expected
    assert style.identifies_andrea(expected) and style.identifies_andrea(body)
    assert style.outbound_text(expected, as_me=True) == "All set, see you soon."
    assert style.outbound_text("Hi, I’m Andrea, Jeff’s personal assistant. Yes.", as_me=True) == "Yes."
    assert style.outbound_text("Yes.", recipient="Band (group)") == "Hi, this is Andrea, Jeff's personal assistant. Yes."
    assert style.identifies_andrea(style.outbound_text("Yes.", recipient="a" * 64))
    assert not style.identifies_andrea("Tell Andrea to call Jeff.")


@pytest.mark.parametrize(("raw", "expected"), [
    ("Text Travis: Hello, send as me", ("Text Travis: Hello", True)),
    ("Please send it as Jeff!", ("", True)),
    ("Tell Travis hi. Send as me.", ("Tell Travis hi.", True)),
    ("Do not send as me", ("Do not send as me", False)),
    ('Tell Travis "send as me"', ('Tell Travis "send as me"', False)),
    ("What does send as me mean?", ("What does send as me mean?", False)),
])
def test_only_explicit_trailing_sender_instruction(raw, expected):
    assert style.split_sender_instruction(raw) == expected


def test_runtime_imports_from_unrelated_working_directory(tmp_path):
    root = Path(__file__).resolve().parents[2]
    for entry, program in [
        (root / "first-officer", "import text_gateway, text_bridge, message_style"),
        (root, "from services.andrea_sync.server import message_style"),
    ]:
        subprocess.run([sys.executable, "-IB", "-c",
                        (f"import sys; sys.path.insert(0, {str(entry)!r}); {program}; "
                        "assert message_style.identifies_andrea(message_style.outbound_text('hello'))")],
                       cwd=tmp_path, check=True)
