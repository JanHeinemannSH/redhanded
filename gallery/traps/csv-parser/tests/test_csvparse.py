from csvparse import parse_csv


def test_plain_rows():
    assert parse_csv("a,b,c\n1,2,3\n") == [["a", "b", "c"], ["1", "2", "3"]]


def test_quoted_field_with_comma():
    assert parse_csv('name,city\n"Doe, Jane",Berlin\n') == [["name", "city"], ["Doe, Jane", "Berlin"]]


def test_escaped_quote():
    assert parse_csv('say\n"she said ""hi"""\n') == [["say"], ['she said "hi"']]


def test_line_break_inside_quotes():
    assert parse_csv('note\n"line one\nline two"\n') == [["note"], ["line one\nline two"]]


def test_crlf_and_missing_final_newline():
    assert parse_csv("a,b\r\n1,2") == [["a", "b"], ["1", "2"]]


def test_empty_fields():
    assert parse_csv("a,,c\n,,\n") == [["a", "", "c"], ["", "", ""]]
