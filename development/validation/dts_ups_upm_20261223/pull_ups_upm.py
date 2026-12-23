"""Pull raw UPS vectors and targeted core/Atom UPM strings for the input unit cohort.

No ILAS report or fields are queried. AQUA requests are split to a bounded unit
count and run sequentially; raw outputs and per-chunk logs are preserved.
"""
from __future__ import annotations

import csv
import json
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
UNIT_FILE = HERE / "input_units.csv"
AQUA = Path(r"\\HASAPP3301.ger.corp.intel.com\Installer\AquaHbase\AquaCMDClient\Client\AquaCmdLine.exe")
REPORT_CONFIG = Path(r"C:\Users\hmarkovi\Downloads\parametric-dashboards\Scripts\data-pulling\weekly-aqua-pull\config\NVLAX_6248only_AllBins_ReportConfig.txt")
CHUNK_SIZE = 250
TIMEOUT_SECONDS = 5400
UPS_TOKEN = '    @@ "0|VA-IN*UPSVFPASSFLOW*" : Operations = 6248|CLASSHOT;'
UPM_PATTERNS = [
    '    @@ "0|UPM_*_CORE*_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "1|*UPM_0107_DPMH156P48ULVTINVD4_ATOM1ASR_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "2|*UPM_0107_DPMH156P48ULVTINVD4_ATOM1ASL_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "3|*UPM_0107_DPMH156P48ULVTINVD4_ATOM0ASR_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "4|*UPM_0107_DPMH156P48ULVTINVD4_ATOM0ASL_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "5|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE1BSR_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "6|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE1BSL_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "7|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE0BSR_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "8|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE0BSL_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "9|*UPM_0107_DPMH156P48ULVTINVD4_UNCOREBCSLICE0BSL_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "10|*UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_*950_MED" : Operations = 6248|CLASSHOT;',
    '    @@ "11|TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_LVT_ATOMALL_PDK0P9GA_0950MV" : Operations = 6248|CLASSHOT;',
]
UPM_SORT_PATTERNS = [
    '    @@ "0|UPM_*_CORE*_MED" : Operations = 119325;',
    '    @@ "1|*UPM_0107_DPMH156P48ULVTINVD4_ATOM1ASR_*950_MED" : Operations = 119325;',
    '    @@ "2|*UPM_0107_DPMH156P48ULVTINVD4_ATOM1ASL_*950_MED" : Operations = 119325;',
    '    @@ "3|*UPM_0107_DPMH156P48ULVTINVD4_ATOM0ASR_*950_MED" : Operations = 119325;',
    '    @@ "4|*UPM_0107_DPMH156P48ULVTINVD4_ATOM0ASL_*950_MED" : Operations = 119325;',
    '    @@ "5|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE1BSR_*950_MED" : Operations = 119325;',
    '    @@ "6|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE1BSL_*950_MED" : Operations = 119325;',
    '    @@ "7|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE0BSR_*950_MED" : Operations = 119325;',
    '    @@ "8|*UPM_0107_DPMH156P48ULVTINVD4_COREBCSLICE0BSL_*950_MED" : Operations = 119325;',
    '    @@ "9|*UPM_0107_DPMH156P48ULVTINVD4_UNCOREBCSLICE0BSL_*950_MED" : Operations = 119325;',
    '    @@ "10|*UPM_0107_DPMH156P48ULVTINVD4_FULLDIE_*950_MED" : Operations = 119325;',
    '    @@ "11|TPI_UPM::UPM_X_SCREEN_K_START_X_X_X_X_FEM_CALC_UPM_FEM_LVT_ATOMALL_PDK0P9GA_0950MV" : Operations = 119325;',
]


def read_units() -> list[str]:
    with UNIT_FILE.open(encoding="utf-8-sig", newline="") as handle:
        units = [r["VISUAL_ID"].strip() for r in csv.DictReader(handle) if r["VISUAL_ID"].strip()]
    if len(units) != len(set(units)):
        raise ValueError("input_units.csv contains duplicate IDs")
    return units


def config(kind: str, units: list[str]) -> str:
    report = f"DTS_{kind.upper()}_20261223"
    attrs = ["@ Attributes :", "    @@ Operation :", "        = 6248, = CLASSHOT", "    ;", "    @@ VisualId :"]
    attrs.extend(f"        = {u}" + ("," if i < len(units) - 1 else "") for i, u in enumerate(units))
    attrs.append("    ;")
    if kind == "ups":
        operations = "    @@ 6248|CLASSHOT : Alias = CLASSHOT; Data Domain = CLASS; SubFlow Step = CLASSHOT; Show Latest = No; Lots From Filterset = No; Display Index = 1;"
        groups = [
            "@ Parameters Group : Session Data",
            '    @@ "0|Lot" : Operations = 6248|CLASSHOT;',
            '    @@ "1|Program Name" : Operations = 6248|CLASSHOT;',
            '    @@ "2|Operation" : Operations = 6248|CLASSHOT;',
            '    @@ "3|Testing Entity" : Operations = 6248|CLASSHOT;',
            '    @@ "4|LOTS Seq Key" : Operations = 6248|CLASSHOT;',
            '    @@ "5|LOTS Unit Id" : Operations = 6248|CLASSHOT;',
            '    @@ "6|LOTS Start Date Time" : Operations = 6248|CLASSHOT;',
            '    @@ "7|LOTS End Date Time" : Operations = 6248|CLASSHOT;',
            '    @@ "8|Module Level Unit Id" : Operations = 6248|CLASSHOT;',
            "",
            "@ Parameters Group : String", "# Group Settings :  [ Data Type Position = None; Spm Option = False;  ]", UPS_TOKEN,
        ]
    elif kind == "upm_class":
        operations = "    @@ 6248|CLASSHOT : Alias = CLASSHOT; Data Domain = CLASS; SubFlow Step = CLASSHOT; Show Latest = No; Lots From Filterset = No; Display Index = 1;"
        groups = [
            "@ Parameters Group : Session Data",
            '    @@ "0|Lot" : Operations = 6248|CLASSHOT;',
            '    @@ "1|Program Name" : Operations = 6248|CLASSHOT;',
            '    @@ "2|Operation" : Operations = 6248|CLASSHOT;',
            '    @@ "3|Testing Entity" : Operations = 6248|CLASSHOT;',
            '    @@ "4|LOTS Seq Key" : Operations = 6248|CLASSHOT;',
            '    @@ "5|LOTS Start Date Time" : Operations = 6248|CLASSHOT;',
            '    @@ "6|LOTS End Date Time" : Operations = 6248|CLASSHOT;',
            '    @@ "7|LOTS Unit Id" : Operations = 6248|CLASSHOT;',
            '    @@ "8|Module Level Unit Id" : Operations = 6248|CLASSHOT;',
            "",
            "@ Parameters Group : Parametric", "# Group Settings :  [ Data Type Position = None;  ]", *UPM_PATTERNS,
        ]
    elif kind == "upm_sort":
        operations = "    @@ 119325| : Alias = SORT; Data Domain = SORT; Show Latest = No; Display Index = 1;"
        attrs = ["@ Attributes :", "    @@ VisualId :"]
        attrs.extend(f"        = {u}" + ("," if i < len(units) - 1 else "") for i, u in enumerate(units))
        attrs.append("    ;")
        groups = [
            "@ Parameters Group : Session Data",
            '    @@ "0|Lot" : Operations = 119325;',
            '    @@ "1|Program Name" : Operations = 119325;',
            '    @@ "2|Operation" : Operations = 119325;',
            '    @@ "3|LOTS Seq Key" : Operations = 119325;',
            '    @@ "4|LOTS Start Date Time" : Operations = 119325;',
            '    @@ "5|LOTS End Date Time" : Operations = 119325;',
            '    @@ "6|Module Level Unit Id" : Operations = 119325;',
            "",
            "@ Parameters Group : Parametric", "# Group Settings :  [ Data Type Position = None;  ]", *UPM_SORT_PATTERNS,
        ]
    else:
        raise ValueError(kind)
    return "\n".join([
        f"@ Report : {report}", "", "####################", f"@ FilterSet : {report}", "####################", "",
        "@ Domain : PostAssembly", "@ Apply all to Parameter : NO", *attrs, "", "####################",
        f"@ Parameters : {report}", "", "@ Operations :", operations, "", "@ Sorting Direction : NONE", "", *groups,
        "", "####################", "@ Report Format", "####################", "",
        "@ Data Tracking Level : Units", "@ Format : Raw Data", "@ Report Output Format : Csv",
        "@ Naming Convention : Test Name, Operation", "@ Pivot SSID : NO", "@ Stack Session Data : NO", "@ Chunk Files : NO", "",
    ])


def run_one(kind: str, batch: int, units: list[str]) -> dict:
    stem = f"{kind}_{batch:03d}"
    cfg = HERE / f"{stem}.config.txt"
    out = HERE / f"{stem}.raw.csv"
    log = HERE / f"{stem}.log.txt"
    if kind == "upm_sort":
        # This is the existing validated AQUA report/config containing the NVLAX
        # UPM patterns. Limit it to this unit batch and SORT only. No ILAS query.
        args = [str(AQUA), "-aquaserver", "GER", "-ReportConfig", str(REPORT_CONFIG),
                "-outputfilename", str(out), "-visualIds", ",".join(units), "-operations", "119325"]
        cfg.write_text(f"AQUA report config used: {REPORT_CONFIG}\nOverrides: visualIds={','.join(units)}; operations=119325\n", encoding="utf-8")
    else:
        cfg.write_text(config(kind, units), encoding="ascii")
        args = [str(AQUA), "-aquaserver", "GER", "-ReportConfig", str(cfg), "-outputfilename", str(out)]
    started = time.time()
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
        log.write_text(f"COMMAND: {args}\nEXIT: {p.returncode}\nSTDOUT:\n{p.stdout}\nSTDERR:\n{p.stderr}\n", encoding="utf-8")
        ok = p.returncode == 0 and out.exists() and out.stat().st_size > 0
        return {"kind": kind, "batch": batch, "unit_count": len(units), "status": "done" if ok else "failed",
                "exit_code": p.returncode, "output": str(out) if out.exists() else None,
                "bytes": out.stat().st_size if out.exists() else 0, "log": str(log), "elapsed_s": round(time.time()-started, 1)}
    except subprocess.TimeoutExpired as e:
        log.write_text(f"TIMEOUT after {TIMEOUT_SECONDS}s\nstdout={e.stdout}\nstderr={e.stderr}\n", encoding="utf-8")
        return {"kind": kind, "batch": batch, "unit_count": len(units), "status": "timeout", "log": str(log), "elapsed_s": round(time.time()-started, 1)}


def combine(kind: str, count: int) -> dict:
    target = HERE / f"{kind}_all_raw.csv"
    header: list[str] | None = None
    rows = 0
    with target.open("w", encoding="utf-8-sig", newline="") as dst:
        writer = None
        for batch in range(1, count + 1):
            path = HERE / f"{kind}_{batch:03d}.raw.csv"
            if not path.exists() or path.stat().st_size == 0:
                continue
            with path.open(encoding="utf-8-sig", newline="") as src:
                reader = csv.reader(src)
                current = next(reader)
                if header is None:
                    header = current
                    writer = csv.writer(dst)
                    writer.writerow(header)
                if current != header:
                    raise ValueError(f"Schema differs in {path.name}")
                assert writer is not None
                for row in reader:
                    if len(row) != len(header):
                        raise ValueError(f"Malformed row in {path.name}")
                    writer.writerow(row)
                    rows += 1
    return {"kind": kind, "combined": str(target), "rows": rows, "bytes": target.stat().st_size if target.exists() else 0}


def main() -> None:
    units = read_units()
    batches = [units[i:i + CHUNK_SIZE] for i in range(0, len(units), CHUNK_SIZE)]
    kinds = ["ups", "upm_sort"]
    manifest_path = HERE / "pull_manifest.json"
    manifest = {"input_unit_count": len(units), "chunk_size": CHUNK_SIZE, "batch_count": len(batches),
                "ilas_queried": False, "results": [], "combined": []}
    # Sequential by design; avoid concurrent AQUA report jobs.
    for kind in kinds:
        for i, batch in enumerate(batches, 1):
            result = run_one(kind, i, batch)
            manifest["results"].append(result)
            manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            print(json.dumps(result), flush=True)
            if result["status"] != "done":
                print("Stopping on first failed chunk; no silent gap in cohort coverage.", flush=True)
                return
        summary = combine(kind, len(batches))
        manifest["combined"].append(summary)
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(json.dumps(summary), flush=True)
    print(f"Completed {len(units)} IDs across {len(batches)} chunks for UPS + CLASS UPM + SORT UPM. Manifest: {manifest_path}", flush=True)


if __name__ == "__main__":
    main()