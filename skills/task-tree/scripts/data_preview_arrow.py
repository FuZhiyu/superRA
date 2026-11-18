# /// script
# requires-python = ">=3.10"
# dependencies = ["pyarrow==25.0.0"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Preview Parquet and Arrow IPC data in a separate process."""

from pathlib import Path

from _data_preview import COLUMNS, ROWS, preview, run_reader


def read_arrow(path):
    import pyarrow as arrow
    import pyarrow.ipc as ipc
    import pyarrow.parquet as parquet

    arrow.set_cpu_count(1)
    arrow.set_io_thread_count(1)
    with arrow.OSFile(path, "rb") as source:
        if Path(path).suffix.lower() == ".parquet":
            reader = parquet.ParquetFile(source, thrift_string_size_limit=4 << 20,
                                         thrift_container_size_limit=100_000)
            names = reader.schema_arrow.names
            batches = reader.iter_batches(batch_size=ROWS, columns=names[:COLUMNS], use_threads=False)
        else:
            names = _ipc_reader(ipc, source, None).schema.names
            options = ipc.IpcReadOptions(use_threads=False,
                                         included_fields=list(range(min(COLUMNS, len(names)))))
            reader = _ipc_reader(ipc, source, options)
            if isinstance(reader, ipc.RecordBatchFileReader):
                batches = (reader.get_batch(i) for i in range(reader.num_record_batches))
            else:
                batches = reader
        return preview(names, _batch_rows(batches))


def _batch_rows(batches):
    for batch in batches:
        yield from zip(*(column[:ROWS].to_pylist() for column in batch.columns[:COLUMNS]))


def _ipc_reader(ipc, source, options):
    source.seek(0)
    if source.read(6) == b"ARROW1":
        source.seek(0)
        return ipc.open_file(source, options=options)
    source.seek(0)
    return ipc.open_stream(source, options=options)


if __name__ == "__main__":
    run_reader(read_arrow)
