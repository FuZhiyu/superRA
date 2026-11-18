# /// script
# requires-python = ">=3.10"
# dependencies = ["pyreadstat==1.3.3"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Preview a sample of a Stata dataset in a separate process."""

from _data_preview import COLUMNS, ROWS, decoder_input, limit_decode_memory, preview, run_reader


def read_stata(path, extension):
    from pyreadstat import read_dta

    limit_decode_memory()
    with decoder_input(path) as source:
        _, metadata = read_dta(source, metadataonly=True, output_format="dict")
        names = metadata.column_names
        columns = names[:COLUMNS]
        types = [metadata.readstat_variable_types[name] for name in columns]
        return preview(names, types, _stata_rows(read_dta, source, columns), source=source)


def _stata_rows(read_dta, source, columns):
    source.seek(0)
    data, _ = read_dta(source, usecols=columns, row_limit=ROWS, output_format="dict")
    yield from zip(*(data[name] for name in columns))


if __name__ == "__main__":
    run_reader(read_stata)
