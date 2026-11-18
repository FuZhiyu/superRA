# /// script
# requires-python = ">=3.10"
# dependencies = ["pyreadstat==1.3.3"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Preview a sample of a Stata dataset in a separate process."""

from _data_preview import COLUMNS, ROWS, preview, run_reader


def read_stata(path):
    from pyreadstat import read_dta

    _, metadata = read_dta(path, metadataonly=True, output_format="dict")
    names = metadata.column_names
    data, _ = read_dta(path, usecols=names[:COLUMNS], row_limit=ROWS, output_format="dict")
    return preview(names, zip(*(data[name] for name in names[:COLUMNS])))


if __name__ == "__main__":
    run_reader(read_stata)
