# /// script
# requires-python = ">=3.10"
# dependencies = ["pyarrow==25.0.0"]
#
# [tool.uv]
# exclude-newer = "2026-10-10T00:00:00Z"
# ///
"""Preview Parquet and Arrow IPC data in a separate process."""

import io
import mmap
import os
import struct
from contextlib import suppress

from _data_preview import CELL_CHARS, COLUMNS, ROWS, decoder_input, limit_decode_memory, preview, run_reader

IPC_MAGIC = b"ARROW1"
IPC_BLOCK_SIZE = 24


def read_arrow(path, extension):
    import pyarrow as arrow
    import pyarrow.ipc as ipc
    import pyarrow.parquet as parquet

    arrow.set_cpu_count(1)
    arrow.set_io_thread_count(1)
    _start_io_thread(arrow, ipc)
    with decoder_input(path) as source:
        if extension != ".parquet":
            return _read_ipc(arrow, ipc, source)
        limit_decode_memory()
        reader = parquet.ParquetFile(source, thrift_string_size_limit=4 << 20,
                                     thrift_container_size_limit=100_000)
        schema = reader.schema_arrow
        batches = reader.iter_batches(batch_size=ROWS, columns=schema.names[:COLUMNS], use_threads=False)
        return _preview_batches(arrow, schema, batches, source)


def _start_io_thread(arrow, ipc):
    """Read a tiny file so Arrow's thread exists before the memory cap, which counts its stack on Linux."""
    sink = arrow.BufferOutputStream()
    ipc.new_file(sink, arrow.schema([])).close()
    ipc.open_file(io.BytesIO(sink.getvalue().to_pybytes()))


def _preview_batches(arrow, schema, batches, source):
    types = [schema.field(i).type for i in range(min(COLUMNS, len(schema)))]
    return preview(schema.names, types, _batch_rows(arrow, batches), source=source)


def _large_ipc_mapping(source):
    fd = source.stream.fileno()
    if os.fstat(fd).st_size <= source.remaining:
        return None
    try:
        mapping = mmap.mmap(fd, 0, access=mmap.ACCESS_READ)
    except (OSError, OverflowError, ValueError):
        return None
    if hasattr(mapping, "madvise"):
        with suppress(OSError):
            mapping.madvise(mmap.MADV_RANDOM)
    return mapping


def _read_ipc(arrow, ipc, source):
    is_file = source.stream.peek(len(IPC_MAGIC))[:len(IPC_MAGIC)] == IPC_MAGIC
    mapping = _large_ipc_mapping(source) if is_file else None
    try:
        # Include the read-only file mapping in the baseline before capping allocations.
        limit_decode_memory()
        open_reader = ipc.open_file if is_file else ipc.open_stream
        reader = open_reader(source)
        schema = reader.schema
        options = ipc.IpcReadOptions(use_threads=False,
                                     included_fields=list(range(min(COLUMNS, len(schema)))))
        if is_file:
            batches = _ipc_file_batches(arrow, ipc, source, reader.num_record_batches, options, mapping)
        else:
            source.seek(0)
            batches = open_reader(source, options=options)
        return _preview_batches(arrow, schema, batches, source)
    finally:
        if mapping is not None:
            with suppress(BufferError):
                mapping.close()


def _ipc_file_batches(arrow, ipc, source, count, options, mapping):
    blocks = _ipc_blocks(source, count) if mapping is not None else None
    buffered = mapped = None
    for index in range(count):
        if blocks is not None and _uncompressed_block(source, blocks, index, kind=3):
            if mapped is None:
                # BufferReader gives slices of the map without MemoryMappedFile's read-ahead.
                mapped = ipc.open_file(arrow.BufferReader(arrow.py_buffer(mapping)),
                                       options=ipc.IpcReadOptions(use_threads=False))
            yield mapped.get_batch(index)
        else:
            if buffered is None:
                buffered = ipc.open_file(source, options=options)
            yield buffered.get_batch(index)


def _flatbuffer_field(data, table, index):
    if table < 0:
        raise ValueError("Invalid FlatBuffer table offset")
    vtable = table - struct.unpack_from("<i", data, table)[0]
    if vtable < 0:
        raise ValueError("Invalid FlatBuffer vtable offset")
    size = struct.unpack_from("<H", data, vtable)[0]
    entry = 4 + 2 * index
    if entry + 2 <= size:
        offset = struct.unpack_from("<H", data, vtable + entry)[0]
        if offset:
            return table + offset
    return None


def _indirect(data, offset):
    return offset + struct.unpack_from("<I", data, offset)[0]


def _block_vector(footer, root, field):
    offset = _flatbuffer_field(footer, root, field)
    if offset is None:
        return memoryview(b"")
    vector = _indirect(footer, offset)
    size = IPC_BLOCK_SIZE * struct.unpack_from("<I", footer, vector)[0]
    blocks = memoryview(footer)[vector + 4:vector + 4 + size]
    if len(blocks) != size:
        raise ValueError("Invalid IPC block vector")
    return blocks


def _ipc_blocks(source, count):
    """Locate File.fbs record-batch blocks after PyArrow has checked the footer."""
    try:
        source.seek(-10, os.SEEK_END)
        size, magic = struct.unpack("<I6s", source.read(10))
        if magic != IPC_MAGIC:
            return None
        source.seek(-10 - size, os.SEEK_END)
        footer = source.read(size)
        root = _indirect(footer, 0)
        dictionaries = _block_vector(footer, root, 2)
        batches = _block_vector(footer, root, 3)
    except (OSError, ValueError, struct.error):
        return None
    if len(batches) != IPC_BLOCK_SIZE * count:
        return None
    # PyArrow loads all dictionaries before reading any file batch.
    if all(_uncompressed_block(source, dictionaries, index, kind=2)
           for index in range(len(dictionaries) // IPC_BLOCK_SIZE)):
        return batches
    return None


def _uncompressed_block(source, blocks, index, *, kind):
    """Inspect Message.fbs metadata using the read budget, before touching mapped data."""
    offset, size, _ = struct.unpack_from("<qi4xq", blocks, IPC_BLOCK_SIZE * index)
    if offset < len(IPC_MAGIC) or size < 8:
        return False
    try:
        source.seek(offset)
        block = source.read(size)
        continuation = struct.unpack_from("<I", block)[0] == 0xFFFFFFFF
        prefix = 8 if continuation else 4
        length = struct.unpack_from("<I", block, prefix - 4)[0]
        if not 0 < length <= len(block) - prefix:
            return False
        metadata = memoryview(block)[prefix:prefix + length]
        message = _indirect(metadata, 0)
        version = _flatbuffer_field(metadata, message, 0)
        message_kind = _flatbuffer_field(metadata, message, 1)
        header = _flatbuffer_field(metadata, message, 2)
        # Legacy V4 messages may declare compression in custom metadata.
        if (version is None or struct.unpack_from("<h", metadata, version)[0] != 4
                or message_kind is None or metadata[message_kind] != kind or header is None):
            return False
        batch = _indirect(metadata, header)
        if kind == 2:
            dictionary_data = _flatbuffer_field(metadata, batch, 1)
            if dictionary_data is None:
                return False
            batch = _indirect(metadata, dictionary_data)
        return _flatbuffer_field(metadata, batch, 3) is None
    except (IndexError, OSError, ValueError, struct.error):
        return False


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
        columns = [batch.column(i) for i in range(min(COLUMNS, batch.num_columns))]
        for i in range(min(ROWS, batch.num_rows)):
            yield [_scalar_value(arrow, column[i]) for column in columns]


if __name__ == "__main__":
    run_reader(read_arrow)
