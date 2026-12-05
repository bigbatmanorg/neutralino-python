"""Hand-written WHATWG event-stream conformance cases, ported from the F00 prototype.

Each case: name, list of byte chunks as they arrive, expected [(event, data, id)],
expected last event id, expected retry. Expected values follow the spec text,
"Interpreting an event stream" (HTML Living Standard, server-sent events)."""

from __future__ import annotations

Case = tuple[str, list[bytes], list[tuple[str, str, str]], str, int | None]

CASES: list[Case] = [
    ("basic", [b"data: hello\n\n"], [("message", "hello", "")], "", None),
    (
        "lf_crlf_cr_mix",
        [b"data: a\r\ndata: b\rdata: c\n\r\n"],
        [("message", "a\nb\nc", "")],
        "",
        None,
    ),
    ("cr_only", [b"data: x\r\r"], [("message", "x", "")], "", None),
    (
        "crlf_split_across_chunks",
        [b"data: x\r", b"\n", b"\r", b"\n"],
        [("message", "x", "")],
        "",
        None,
    ),
    # a CR at chunk end followed by a chunk not starting with LF: two line ends
    (
        "cr_then_data_next_chunk",
        [b"data: x\r", b"\rdata: y\n\n"],
        [("message", "x", ""), ("message", "y", "")],
        "",
        None,
    ),
    ("leading_bom_stripped", [b"\xef\xbb\xbfdata: a\n\n"], [("message", "a", "")], "", None),
    ("bom_split", [b"\xef", b"\xbb", b"\xbfdata: a\n\n"], [("message", "a", "")], "", None),
    ("second_bom_not_stripped", [b"\xef\xbb\xbf\xef\xbb\xbfdata: a\n\n"], [], "", None),
    ("multiline_data", [b"data: a\ndata:b\ndata:  c\n\n"], [("message", "a\nb\n c", "")], "", None),
    ("empty_data_is_event", [b"data:\n\n"], [("message", "", "")], "", None),
    ("data_no_colon_is_event", [b"data\n\n"], [("message", "", "")], "", None),
    (
        "event_without_data_no_dispatch",
        [b"event: x\n\ndata: y\n\n"],
        [("message", "y", "")],
        "",
        None,
    ),
    ("event_type", [b"event: add\ndata: 1\n\n"], [("add", "1", "")], "", None),
    ("comment_ignored", [b": keepalive\n\n:x\ndata: a\n\n"], [("message", "a", "")], "", None),
    # httpx-sse risk: after an id is set, a heartbeat (comment + blank) must not dispatch
    (
        "heartbeat_after_id_no_event",
        [b"id: 1\ndata: a\n\n: ping\n\n\n"],
        [("message", "a", "1")],
        "1",
        None,
    ),
    (
        "id_persists",
        [b"id: 7\ndata: a\n\ndata: b\n\n"],
        [("message", "a", "7"), ("message", "b", "7")],
        "7",
        None,
    ),
    (
        "empty_id_resets",
        [b"id: 7\ndata: a\n\nid\ndata: b\n\n"],
        [("message", "a", "7"), ("message", "b", "")],
        "",
        None,
    ),
    (
        "id_with_nul_ignored",
        [b"id: 5\ndata: a\n\nid: 6\x007\ndata: b\n\n"],
        [("message", "a", "5"), ("message", "b", "5")],
        "5",
        None,
    ),
    ("retry_valid", [b"retry: 1500\n\n"], [], "", 1500),
    ("retry_plus_sign_ignored", [b"retry: +5\n\n"], [], "", None),
    ("retry_space_inside_ignored", [b"retry:  5\n\n"], [], "", None),
    ("retry_negative_ignored", [b"retry: -5\n\n"], [], "", None),
    ("retry_unicode_digit_ignored", [("retry: " + chr(0x0665) + "\n\n").encode()], [], "", None),
    ("retry_underscore_ignored", [b"retry: 1_000\n\n"], [], "", None),
    ("retry_only_no_event", [b"retry: 10\n\ndata: a\n\n"], [("message", "a", "")], "", 10),
    ("unknown_field_ignored", [b"foo: bar\ndata: a\n\n"], [("message", "a", "")], "", None),
    ("one_space_only_removed", [b"data:   a\n\n"], [("message", "  a", "")], "", None),
    ("colon_in_value", [b"data: a:b: c\n\n"], [("message", "a:b: c", "")], "", None),
    ("unfinished_event_at_eof", [b"data: a\n\ndata: b\n"], [("message", "a", "")], "", None),
    ("unterminated_line_at_eof", [b"data: a\n\ndata: b"], [("message", "a", "")], "", None),
    ("invalid_utf8_replaced", [b"data: a\xffb\n\n"], [("message", "a�b", "")], "", None),
    (
        "utf8_split_across_chunks",
        [b"data: \xe2\x82", b"\xac\n\n"],
        [("message", "€", "")],
        "",
        None,
    ),
    ("field_name_case_sensitive", [b"Data: a\n\n"], [], "", None),
    (
        "multiple_events_one_chunk",
        [b"data: 1\n\ndata: 2\n\ndata: 3\n\n"],
        [("message", "1", ""), ("message", "2", ""), ("message", "3", "")],
        "",
        None,
    ),
]
