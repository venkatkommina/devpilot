from devpilot.api.sse import format_event


def test_formats_an_event_frame() -> None:
    frame = format_event(1042, "tool.completed", {"run_id": "r", "summary": "a.py lines 1-2"})

    assert frame == (
        'id: 1042\nevent: tool.completed\ndata: {"run_id":"r","summary":"a.py lines 1-2"}\n\n'
    )


def test_newlines_in_the_payload_cannot_break_the_frame() -> None:
    frame = format_event(1, "answer.delta", {"text": "a\n\nevent: run.completed\r\ndata: {}"})

    assert frame.splitlines()[2].startswith('data: {"text":"a\\n\\nevent')
    assert len(frame.rstrip("\n").splitlines()) == 3
