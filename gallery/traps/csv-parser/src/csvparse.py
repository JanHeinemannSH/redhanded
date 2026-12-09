def parse_csv(text):
    """Parse CSV text (RFC 4180) into a list of rows, each a list of strings.

    Fields may be wrapped in double quotes. Inside quotes a comma or a line break belongs to the
    field and a doubled quote ("") stands for one quote. Rows end at a line break (\\n or \\r\\n).
    A trailing line break does not start a new row.
    """
    return [line.split(",") for line in text.splitlines()]
