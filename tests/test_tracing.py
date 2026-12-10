from voiceops.observability.tracing import (
    get_trace_channel,
    reset_trace_channel,
    set_trace_channel,
)


def test_trace_channel_defaults_to_text() -> None:
    assert get_trace_channel() == "text"


def test_trace_channel_can_be_set_and_restored() -> None:
    original_channel = get_trace_channel()

    token = set_trace_channel("voice")

    try:
        assert get_trace_channel() == "voice"
    finally:
        reset_trace_channel(token)

    assert get_trace_channel() == original_channel


def test_trace_channel_supports_nested_context() -> None:
    outer_token = set_trace_channel("voice")

    try:
        assert get_trace_channel() == "voice"

        inner_token = set_trace_channel("text")

        try:
            assert get_trace_channel() == "text"
        finally:
            reset_trace_channel(inner_token)

        assert get_trace_channel() == "voice"
    finally:
        reset_trace_channel(outer_token)

    assert get_trace_channel() == "text"
