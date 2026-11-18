# /// script
# requires-python = ">=3.10"
# dependencies = ["pyarrow==25.0.0"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Preview Parquet and Arrow IPC data in a separate process."""

from _data_preview import CELL_CHARS, COLUMNS, ROWS, PreviewError, VM_HEADROOM, decoder_input, limit_decode_memory, preview, run_reader


def read_arrow(path, extension):
    import pyarrow as arrow
    import pyarrow.ipc as ipc
    import pyarrow.parquet as parquet

    arrow.set_cpu_count(1)
    arrow.set_io_thread_count(1)
    limit_decode_memory()
    with decoder_input(path) as source:
        if extension == ".parquet":
            reader = parquet.ParquetFile(source, thrift_string_size_limit=4 << 20,
                                         thrift_container_size_limit=100_000)
            schema = reader.schema_arrow
            batches = _parquet_batches(reader, schema.names[:COLUMNS])
        else:
            schema = _ipc_reader(ipc, source, None).schema
            options = ipc.IpcReadOptions(use_threads=False,
                                         included_fields=list(range(min(COLUMNS, len(schema)))))
            reader = _ipc_reader(ipc, source, options)
            if isinstance(reader, ipc.RecordBatchFileReader):
                batches = (reader.get_batch(i) for i in range(reader.num_record_batches))
            else:
                batches = reader
        types = [schema.field(i).type for i in range(min(COLUMNS, len(schema)))]
        return preview(schema.names, types, _batch_rows(arrow, batches))


def _parquet_batches(reader, names):
    for i in range(reader.num_row_groups):
        group = reader.metadata.row_group(i)
        if group.total_byte_size > VM_HEADROOM:
            raise PreviewError("A Parquet row group exceeds the preview decode memory budget.")
        yield from reader.iter_batches(batch_size=ROWS, columns=names, row_groups=[i], use_threads=False)


def _scalar_value(arrow, scalar):
    if not scalar.is_valid:
        return None
    if isinstance(scalar, (arrow.ListScalar, arrow.StructScalar)):
        return f"<{len(scalar)} items>"
    if isinstance(scalar, arrow.BinaryScalar):
        buf = scalar.as_buffer()
        if isinstance(scalar, arrow.StringScalar):
            return buf.slice(0, min(buf.size, 4 * CELL_CHARS)).to_pybytes().decode("utf-8", errors="replace")
        return f"<{buf.size} bytes>"
    if isinstance(scalar, (arrow.DictionaryScalar, arrow.UnionScalar, arrow.RunEndEncodedScalar, arrow.ExtensionScalar)):
        return _scalar_value(arrow, scalar.value)
    return scalar.as_py()


def _batch_rows(arrow, batches):
    for batch in batches:
        columns = batch.columns[:COLUMNS]
        for i in range(min(ROWS, batch.num_rows)):
            yield [_scalar_value(arrow, column[i]) for column in columns]


def _ipc_reader(ipc, source, options):
    source.seek(0)
    magic = source.read(6)
    source.seek(0)
    if magic == b"ARROW1":
        return ipc.open_file(source, options=options)
    return ipc.open_stream(source, options=options)


if __name__ == "__main__":
    run_reader(read_arrow)
