"""Verify report provenance and read bounded, projected CSV slices."""
import csv
from contextlib import closing
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import pandas as pd
import streamlit as st

from customer_segmentation.m4 import OUTPUTS as M4
from customer_segmentation.marketing import OUTPUTS as M5
from customer_segmentation.migration import OUTPUTS as M6
from customer_segmentation.pipeline import OUTPUTS as M2
from customer_segmentation.schema import SCHEMAS, SCHEMA_VERSION
from customer_segmentation.segmentation import OUTPUTS as M3

RAW = {f"{name}.csv": columns for name, columns in SCHEMAS.items()}
CONTRACTS = {"raw": (SCHEMA_VERSION, RAW), "m2": ("1.0", M2), "m3": ("1.0", M3),
             "m4": ("m4-v1", M4), "m5": ("m5-v1", M5), "m6": ("m6-v1", M6)}
ROOT = Path(__file__).resolve().parents[3]
CHUNK_ROWS = 20_000
# Financial amounts with fractional semantics, such as AOV, are intentionally excluded.
INTEGER_MONEY = frozenset({
    "gross_paise", "discount_paise", "net_paise", "observed_monetary_paise",
    "recognized_revenue_paise", "cumulative_recognized_paise", "rolling_order_value_paise",
    "opening_recognized_paise", "closing_recognized_paise", "period_settled_paise",
    "period_refunded_paise", "period_journal_net_paise", "exit_balance_removed_paise",
    "delta_observed_monetary_paise", "revenue_paise",
})
STRINGS = frozenset({"customer_id", "order_id", "event_id", "anonymous_id", "exposure_id",
                     "session_id", "cluster", "segment", "segment_id", "model_version",
                     "from_segment", "to_segment", "acquisition_cohort", "run_id"})


class ReportError(ValueError):
    """An absent, corrupt or incompatible artifact."""


def signature(path):
    try:
        stat = Path(path).stat()
    except OSError as exc:
        raise ReportError(f"Missing artifact {Path(path).name} in {Path(path).parent.name}.") from exc
    return stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


@st.cache_data(show_spinner=False, max_entries=48)
def manifest_file(path, stamp):
    file = Path(path)
    try:
        raw_bytes = file.read_bytes()
        data = json.loads(raw_bytes.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected JSON object")
        digest = hashlib.sha256(raw_bytes).hexdigest()
        if signature(file) != stamp:
            raise ReportError(f"{file.name} changed while it was being read.")
        return data, digest
    except ReportError:
        raise
    except (OSError, ValueError) as exc:
        raise ReportError(f"Invalid manifest in {file.parent.name}.") from exc


def _hash_and_header(file, *, read_header):
    hasher = hashlib.sha256()
    header = None
    with file.open("rb") as handle:
        if read_header:
            first_line = handle.readline()
            hasher.update(first_line)
            if first_line:
                header = tuple(next(csv.reader([first_line.decode("utf-8")]), ()))
            else:
                header = ()
        for block in iter(lambda: handle.read(1 << 20), b""):
            hasher.update(block)
    return hasher.hexdigest(), header


@st.cache_data(show_spinner=False, max_entries=100)
def verify_file(path, stamp, digest, size, header=None):
    file = Path(path)
    if not isinstance(digest, str) or stamp[0] != (size if size is not None else stamp[0]):
        raise ReportError(f"Invalid manifest entry or size mismatch for {file.name}.")
    try:
        actual_digest, found_header = _hash_and_header(file, read_header=header is not None)
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise ReportError(f"Unable to read {file.name}.") from exc
    if actual_digest != digest:
        raise ReportError(f"Checksum mismatch for {file.name}.")
    if header and found_header != header:
        raise ReportError(f"Schema mismatch for {file.name}.")
    if signature(path) != stamp:
        raise ReportError(f"{file.name} changed during verification.")


@dataclass(frozen=True)
class Bundle:
    kind: str
    directory: Path
    manifest: dict
    digest: str

    def artifact(self, name, header=None):
        details = self.manifest.get("tables", {}).get(name)
        if not isinstance(details, dict):
            raise ReportError(f"{self.kind.upper()} manifest is missing {name}.")
        path = str(self.directory / name)
        stamp = signature(path)
        verify_file(path, stamp, details.get("sha256"), details.get("bytes"), header)
        return path, stamp, details["sha256"]

    def read(self, name, columns=None, *, where=None, offset=0, limit=None, sample=None):
        try:
            header = CONTRACTS[self.kind][1][name]
        except KeyError as exc:
            raise ReportError(f"Unknown table {name}.") from exc
        if columns is None:
            columns = header
        where = tuple((where or {}).items())
        if (set(columns) | {key for key, _ in where}) - set(header):
            raise ReportError(f"Unsupported columns in {name}.")
        return read_csv(*self.artifact(name, header), tuple(columns), where, offset, limit, sample)

    def read_json(self, name):
        path, stamp, _ = self.artifact(name)
        return manifest_file(path, stamp)[0]


def open_bundle(kind, directory):
    path = Path(directory).resolve()
    manifest_path = str(path / "manifest.json")
    manifest, digest = manifest_file(manifest_path, signature(manifest_path))
    if (manifest.get("schema_version") != CONTRACTS[kind][0]
            or (kind == "m2" and manifest.get("rules_version") != "m2-rfm-v1")
            or not isinstance(manifest.get("tables"), dict)):
        raise ReportError(f"Unsupported {kind.upper()} manifest in {path.name}.")
    return Bundle(kind, path, manifest, digest)


def require(condition, relation):
    if not condition:
        raise ReportError(f"Incompatible report provenance. {relation}.")


def verify_lineage(bundles):
    raw, m2, m3, m4, m5, m6 = (bundles.get(kind) for kind in CONTRACTS)
    if raw and m2:
        require(m2.manifest.get("input_manifest") == raw.manifest, "M2 must use the selected raw export")
    for report in (m3, m4, m5):
        if report:
            require(m2 and report.manifest.get("input_manifest_sha256") == m2.digest,
                    f"{report.kind.upper()} requires its exact M2 manifest")
            features = m2.manifest["tables"].get("customer_features.csv", {}).get("sha256")
            if report.kind == "m3":
                source = report.manifest.get("input_tables", {})
                require(features and source.get("customer_features.csv") ==
                        m2.manifest["tables"].get("customer_features.csv")
                        and source.get("rfm_segments.csv") == m2.manifest["tables"].get("rfm_segments.csv"),
                        "M3 feature or RFM fingerprints differ")
            else:
                require(features and report.manifest.get("input_features_sha256") == features,
                        f"{report.kind.upper()} feature fingerprint differs")
    if m5 and m5.manifest.get("m4_manifest_sha256"):
        require(m4 and m5.manifest["m4_manifest_sha256"] == m4.digest,
                "M5 ML eligibility requires its exact M4 manifest")
    if m6:
        raw_tables = m6.manifest.get("input_table_sha256", {})
        source_tables = (raw.manifest if raw else m2.manifest.get("input_manifest", {})
                         if m2 else {}).get("tables", {})
        require(raw_tables and raw_tables == {key: value["sha256"] for key, value in source_tables.items()},
                "M6 requires the matching raw export or M2 source fingerprints")
        if raw:
            require(m6.manifest.get("input_manifest_sha256") == raw.digest,
                    "M6 raw manifest fingerprint differs")
        evidence = m6.manifest.get("cumulative_inputs")
        if evidence:
            require(m2 and m4 and evidence.get("m2_manifest_sha256") == m2.digest
                    and evidence.get("m4_manifest_sha256") == m4.digest
                    and evidence.get("m2_features_sha256") ==
                    m2.manifest["tables"].get("customer_features.csv", {}).get("sha256"),
                    "M6 cumulative replay requires its exact M2 and M4 inputs")
        if m2:
            snapshots = m2.manifest["snapshots"]
            for cutoff, balance in m6.manifest["snapshots"].items():
                if cutoff in snapshots:
                    require(all(balance[key] == snapshots[cutoff][key] for key in
                                ("customers", "recognized_revenue_paise")),
                            f"M2 and M6 ledger totals differ at {cutoff}")


def open_dataset(paths):
    bundles = {}
    for kind, directory in paths.items():
        if kind not in CONTRACTS:
            raise ReportError(f"Unknown bundle type {kind}.")
        if Path(directory).exists():
            bundles[kind] = open_bundle(kind, directory)
    try:
        verify_lineage(bundles)
    except (KeyError, TypeError, AttributeError) as exc:
        raise ReportError("A report manifest is missing required lineage or ledger metadata.") from exc
    return bundles


def csv_chunks(path, columns, where=()):
    projected = set(columns) | {key for key, _ in where}
    dtypes = {key: "Int64" if key in INTEGER_MONEY else "string"
              for key in projected if key in INTEGER_MONEY | STRINGS}
    try:
        with (Path(path).open("r", encoding="utf-8", newline="") as handle,
              pd.read_csv(handle, usecols=sorted(projected), dtype=dtypes,
                          keep_default_na=False, na_values=[""], chunksize=CHUNK_ROWS) as reader):
            for frame in reader:
                for key, value in where:
                    frame = frame.loc[frame[key].eq(value).fillna(False)]
                yield frame.loc[:, list(columns)]
    except OSError as exc:
        raise ReportError(f"Cannot read {Path(path).name}.") from exc
    except ValueError as exc:
        raise ReportError(f"Cannot parse {Path(path).name}.") from exc


@st.cache_data(show_spinner=False, max_entries=48)
def read_csv(path, stamp, digest, columns, where, offset, limit, sample):
    if offset < 0 or (limit is not None and limit < 1) or (sample is not None and sample < 1):
        raise ReportError("Invalid pagination or sampling parameters.")
    result = []
    with closing(csv_chunks(path, columns, where)) as chunks:
        for frame in chunks:
            if offset:
                frame, offset = frame.iloc[offset:], max(0, offset - len(frame))
            if sample and len(frame):
                # Keep the smallest stable row-position hashes across all chunks.
                frame = frame.assign(_sample=pd.util.hash_array(frame.index.to_numpy()))
                result = [pd.concat([*result, frame]).nsmallest(sample, "_sample")]
            elif limit is not None:
                result.append(frame.head(limit))
                limit -= len(result[-1])
                if limit == 0:
                    break
            else:
                result.append(frame)
    if signature(path) != stamp:
        raise ReportError(f"{Path(path).name} changed while it was being read.")
    if not result:
        return pd.DataFrame(columns=columns)
    return pd.concat(result, ignore_index=True).loc[:, list(columns)]


@st.cache_data(show_spinner=False, max_entries=24)
def _digital_coverage(path, stamp, digest, cutoff):
    resolved, anonymous = 0, 0
    with closing(csv_chunks(path, ("event_ts", "customer_id"))) as chunks:
        for frame in chunks:
            visible = frame[frame["event_ts"] < cutoff]
            resolved += int(visible.customer_id.notna().sum())
            anonymous += int(visible.customer_id.isna().sum())
    if signature(path) != stamp:
        raise ReportError("Digital event data changed while it was being read.")
    return resolved, anonymous


def digital_coverage(bundle, cutoff):
    name = "digital_events.csv"
    return _digital_coverage(*bundle.artifact(name, RAW[name]), cutoff)
