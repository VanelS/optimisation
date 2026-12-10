from app.main_pipeline_control.step1_data_ingestion.easymorph import read_dset


def _block(name: bytes, body: bytes) -> bytes:
    return b"\x00" + bytes([len(name)]) + name + b"\x1bEasyMorph.CompressedField.0\x00" + body


def test_compressed_column_followed_closely_by_constant_column(tmp_path):
    # Regression: the 500-byte lookahead used to hit the next block's Column.Constant.
    content = (
        b'<FileMetadata TotalRows="3" TotalColumns="2" />'
        b'<ColumnsMetadata><MetaColumn OriginalName="a" /><MetaColumn OriginalName="b" /></ColumnsMetadata>'
        + _block(b"a", b"Column.Compressed\x00\x20\x01x\x20\x01yT\x00\x00\x00\x00\x01\x00")
        + _block(b"b", b"Column.Constant\x00")
    )
    path = tmp_path / "t.dset"
    path.write_bytes(content)

    df = read_dset(path)

    assert df["a"].tolist() == ["x", "y", "x"]
    assert df["b"].tolist() == ["", "", ""]
