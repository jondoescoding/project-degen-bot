from degenbot.curve.telegram import extract_chat_candidates, format_chat_candidates


def test_extract_chat_candidates_from_message_updates():
    payload = {
        "ok": True,
        "result": [
            {
                "update_id": 10,
                "message": {
                    "chat": {
                        "id": 12345,
                        "type": "private",
                        "first_name": "Jonathan",
                    }
                },
            },
            {
                "update_id": 11,
                "message": {
                    "chat": {
                        "id": -100,
                        "type": "group",
                        "title": "Curve Alerts",
                    }
                },
            },
        ],
    }

    candidates = extract_chat_candidates(payload)

    assert [candidate.chat_id for candidate in candidates] == [12345, -100]
    assert candidates[0].title == "Jonathan"
    assert candidates[1].title == "Curve Alerts"


def test_extract_chat_candidates_deduplicates_by_chat_id():
    payload = {
        "ok": True,
        "result": [
            {
                "update_id": 10,
                "message": {
                    "chat": {
                        "id": 12345,
                        "type": "private",
                        "first_name": "Old",
                    }
                },
            },
            {
                "update_id": 12,
                "edited_message": {
                    "chat": {
                        "id": 12345,
                        "type": "private",
                        "first_name": "New",
                    }
                },
            },
        ],
    }

    candidates = extract_chat_candidates(payload)

    assert len(candidates) == 1
    assert candidates[0].chat_id == 12345
    assert candidates[0].title == "New"
    assert candidates[0].update_id == 12


def test_format_chat_candidates_shows_next_step_when_empty():
    output = format_chat_candidates(())

    assert "No Telegram chat IDs found" in output
    assert "Send any message to the bot" in output


def test_format_chat_candidates_lists_chat_ids_without_token():
    payload = {
        "ok": True,
        "result": [
            {
                "update_id": 10,
                "message": {
                    "chat": {
                        "id": 12345,
                        "type": "private",
                        "first_name": "Jonathan",
                    }
                },
            }
        ],
    }

    output = format_chat_candidates(extract_chat_candidates(payload))

    assert "chat_id=12345" in output
    assert "type=private" in output
    assert "Jonathan" in output
