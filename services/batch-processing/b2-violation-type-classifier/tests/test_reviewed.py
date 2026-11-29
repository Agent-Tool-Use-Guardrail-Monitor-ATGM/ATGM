from b2_classifier.adapters.dataset import from_review_rows


def test_only_supported_confirmed_reviews_are_used():
    calls = {str(i): [{"session_call_index": 2}, {"session_call_index": 1}] for i in range(5)}
    rows = [("0", "attack", "unsafe_args"), ("1", "false_alarm", None),
            ("2", "attack", None), ("3", "unknown", "unsafe_args"),
            ("4", "attack", "new_type")]
    result = from_review_rows(rows, calls)
    assert [(s, labels) for s, _, labels in result] == [("0", ["unsafe_args"]), ("1", [])]
    assert result[0][1][0]["session_call_index"] == 1
