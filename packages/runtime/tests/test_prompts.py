"""Team prompts (15.9): filling a version's slots, and turning a rendered prompt back into one."""

from dataclasses import dataclass

from agentic_runtime.prompts import (
    fill,
    make_markers,
    messages_text,
    place_slots,
    refused_arguments,
    unmark,
)


@dataclass(frozen=True)
class Message:
    role: str = "user"
    type: str = "text"
    text: str | None = None
    uri: str | None = None
    mime_type: str | None = None


def test_fill_is_one_pass_over_the_declared_slots() -> None:
    text = "Review {{area}} like {{area}}, {{tone}}; keep {{other}}."

    filled = fill(text, ["area", "tone"], {"area": "{{tone}}"})

    assert filled == "Review {{tone}} like {{tone}}, ; keep {{other}}."


def test_markers_are_distinct_and_alphanumeric() -> None:
    markers = make_markers(["a", "b", "c"])

    assert list(markers) == ["a", "b", "c"]
    assert len(set(markers.values())) == 3
    assert all(m.isalnum() and len(m) == len(markers["a"]) for m in markers.values())


def test_markers_become_slots_wherever_they_came_back() -> None:
    markers = make_markers(["area", "tone"])

    text, placed = place_slots(f"{markers['area']} and {markers['area']}", markers)

    assert (text, placed) == ("{{area}} and {{area}}", {"area"})


def test_a_refusal_is_about_the_arguments_it_repeats_or_all_of_them() -> None:
    markers = make_markers(["area", "tone"])
    said = f"unknown area {markers['area']}"

    assert refused_arguments(said, markers) == {"area"}
    assert refused_arguments("nope", markers) == {"area", "tone"}
    assert unmark(said, markers) == "unknown area area"


def test_message_text_names_other_roles_and_lists_what_is_left_out() -> None:
    text, omitted = messages_text(
        [
            Message(text="One"),
            Message(role="assistant", text="Two"),
            Message(type="resource", text="Embedded", uri="docs://a"),
            Message(type="resource", uri="bin://b", mime_type="image/png"),
            Message(type="image", mime_type="image/png"),
            Message(role="assistant", type="resource_link", uri="docs://c"),
            Message(type="audio", mime_type="audio/wav"),
        ]
    )

    assert text == "One\n\nassistant:\nTwo\n\nEmbedded"
    assert [(o.type, o.role, o.uri, o.mime_type) for o in omitted] == [
        ("resource", "user", "bin://b", "image/png"),
        ("image", "user", None, "image/png"),
        ("resource_link", "assistant", "docs://c", None),
        ("audio", "user", None, "audio/wav"),
    ]
