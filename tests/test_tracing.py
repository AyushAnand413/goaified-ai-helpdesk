from app.tracing import emit


def test_opt_in():
    events = []
    emit(False, "ollama", "leave", 22, "answered", 1, events.append)
    assert not events
    emit(True, "ollama", "leave", 22, "answered", 1, events.append)
    assert len(events) == 1 and set(events[0]) == {
        "id",
        "provider",
        "route",
        "elapsed_ms",
        "status",
        "tool_calls",
        "stage",
    }
    emit(True, "ollama", "leave", 22, "answered", 1, lambda e: 1 / 0)
