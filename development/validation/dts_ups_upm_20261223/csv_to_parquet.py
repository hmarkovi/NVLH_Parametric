"""Convert the merged all-units CSV into a compact, lossless string-valued Parquet file."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
SOURCE = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.csv"
TARGET = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.parquet"
TEMP = HERE / "2026_52_final_dataset_DTS_UPS_UPM_merged.parquet.tmp"
CHUNK_ROWS = 50_000


def main() -> None:
    if not SOURCE.is_file():
        raise FileNotFoundError(SOURCE)
    expected = json.loads((HERE / "input_inventory.json").read_text(encoding="utf-8"))["rows"]
    existing_rows = -1
    if TARGET.exists():
        existing_pf = pq.ParquetFile(TARGET)
        existing_rows = existing_pf.metadata.num_rows
        existing_pf.close()
    target_is_current = TARGET.exists() and TARGET.stat().st_mtime >= SOURCE.stat().st_mtime
    if existing_rows != expected or not target_is_current:
        rows = 0
        writer: pq.ParquetWriter | None = None
        try:
            for chunk in pd.read_csv(SOURCE, dtype=str, keep_default_na=False, encoding="utf-8-sig",
                                     chunksize=CHUNK_ROWS, low_memory=False):
                table = pa.Table.from_pandas(chunk, preserve_index=False)
                if writer is None:
                    writer = pq.ParquetWriter(TEMP, table.schema, compression="zstd", compression_level=6,
                                              use_dictionary=True, write_statistics=True)
                elif table.schema != writer.schema:
                    raise ValueError("CSV chunk schema changed during Parquet conversion")
                writer.write_table(table, row_group_size=CHUNK_ROWS)
                rows += len(chunk)
                print(f"converted {rows:,} rows", flush=True)
        finally:
            if writer is not None:
                writer.close()
        if writer is None:
            raise ValueError("CSV contained no rows")
        temp_pf = pq.ParquetFile(TEMP)
        temp_rows = temp_pf.metadata.num_rows
        temp_pf.close()
        if temp_rows != expected:
            raise ValueError(f"Temporary Parquet row count {temp_rows:,} != source inventory {expected:,}")
        os.replace(TEMP, TARGET)
    pf = pq.ParquetFile(TARGET)
    if pf.metadata.num_rows != expected:
        raise ValueError(f"Parquet row count {pf.metadata.num_rows:,} != source inventory {expected:,}")
    summary = {
        "csv": str(SOURCE), "parquet": str(TARGET), "rows": pf.metadata.num_rows,
        "columns": len(pf.schema.names), "csv_bytes": SOURCE.stat().st_size,
        "parquet_bytes": TARGET.stat().st_size,
        "compression_ratio": round(SOURCE.stat().st_size / TARGET.stat().st_size, 2),
        "compression": "zstd",
    }
    # Verify an ordinary data row by reading the same row from both formats.
    csv_sample = pd.read_csv(SOURCE, dtype=str, keep_default_na=False, encoding="utf-8-sig", nrows=1)
    parquet_sample = pq.read_table(TARGET, columns=list(csv_sample.columns)).slice(0, 1).to_pandas().fillna("")
    if csv_sample.astype(str).to_dict("records") != parquet_sample.astype(str).to_dict("records"):
        raise ValueError("First-row round-trip mismatch between merged CSV and Parquet")
    summary["first_row_round_trip"] = "passed"
    (HERE / "parquet_validation.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
