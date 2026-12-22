"""The capture manifest: each artifact of a job gets one label.

With a manifest (``<prefix>_capture_<jobId>.json`` in the static-jobdata ZIP) a person
debugging a job can tell "not asked for" from "asked for and missing". Without one the
readers claim nothing about absent artifacts.
"""

import io
import json
import logging
import zipfile
from unittest.mock import patch

import pytest

from orchestrator.cli import cli
from orchestrator.debug.job_debugger import Artifacts, JobDebugger, JobDebugReport
from orchestrator.logs.jobdata_s3 import (
    CAPTURE_ARTIFACTS,
    CaptureManifest,
    JobDataStore,
    parse_capture_manifest,
    read_capture_manifest,
)

JOB = 4242
MANIFEST = {
    "requested": ["html", "screenshot", "har"],
    "unavailable": ["har"],
    "stored": ["html"],
    "source": "job",
    "profile": "compact",
}


def _zip(entries: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, payload in entries.items():
            zf.writestr(name, payload)
    return buf.getvalue()


def _manifest_zip(manifest=MANIFEST, job=JOB) -> bytes:
    return _zip(
        {
            f"20261222-1000_page_finalsource_{job}.html": b"<html/>",
            f"20261222-1000_capture_{job}.json": json.dumps(manifest).encode(),
        }
    )


class FakeS3Client:
    def __init__(self, objects):
        self.objects = objects

    def list_objects_v2(self, Bucket, Prefix, ContinuationToken=None, MaxKeys=None):  # noqa: N803
        keys = [k for k in self.objects if k.startswith(Prefix)]
        return {"Contents": [{"Key": k, "Size": len(self.objects[k])} for k in keys]}

    def get_object(self, Bucket, Key):  # noqa: N803
        return {"Body": io.BytesIO(self.objects[Key])}


def _store(objects) -> JobDataStore:
    return JobDataStore(
        "https://s3.qamelab.org", "primemoverrunner", "k", "s", client=FakeS3Client(objects)
    )


class TestLabels:
    def test_the_four_labels(self):
        m = parse_capture_manifest(json.dumps(MANIFEST))
        assert m is not None
        assert m.labels() == {
            "html": "stored",
            "screenshot": "requested, missing",
            "har": "not recorded by this runner for this job",
            "cookies": "not requested",
            "storage": "not requested",
        }
        assert tuple(m.labels()) == CAPTURE_ARTIFACTS

    def test_stored_beats_everything_and_not_requested_beats_unavailable(self):
        m = CaptureManifest(("a",), ("a", "b"), ("a",), "job", "full")
        assert m.label("a") == "stored"
        assert m.label("b") == "not requested"

    def test_unknown_artifact_and_extra_key(self):
        raw = dict(MANIFEST, requested=["html", "video"], runner_version="9")
        m = parse_capture_manifest(json.dumps(raw))
        assert m is not None
        assert m.labels()["video"] == "requested, missing"
        assert list(m.labels())[-1] == "video"

    def test_missing_optional_keys_and_non_string_items(self):
        m = parse_capture_manifest(json.dumps({"requested": ["html", 3, None]}))
        assert m is not None
        assert m.requested == ("html",)
        assert m.unavailable == () and m.stored == ()
        assert m.source == "unknown" and m.profile == "unknown"

    def test_to_dict_carries_labels(self):
        m = parse_capture_manifest(json.dumps(MANIFEST))
        d = m.to_dict()
        assert d["labels"]["har"] == "not recorded by this runner for this job"
        assert d["source"] == "job" and d["requested"] == ["html", "screenshot", "har"]


class TestParseAndRead:
    @pytest.mark.parametrize("raw", [b"not json", b"[1, 2]", b'{"stored": ["html"]}'])
    def test_unreadable_is_none_and_logged(self, raw, caplog):
        with caplog.at_level(logging.WARNING):
            assert parse_capture_manifest(raw) is None
        assert any(r.levelno == logging.WARNING for r in caplog.records)

    def test_archive_without_manifest_is_none_and_silent(self, caplog):
        with caplog.at_level(logging.WARNING):
            assert read_capture_manifest(_zip({"x_page_finalsource_1.html": b"a"})) is None
        assert not caplog.records

    def test_not_a_zip_is_none_and_logged(self, caplog):
        with caplog.at_level(logging.WARNING):
            assert read_capture_manifest(b"plain bytes") is None
        assert any(r.levelno == logging.WARNING for r in caplog.records)

    def test_reads_manifest_from_archive(self):
        m = read_capture_manifest(_manifest_zip())
        assert m is not None and m.stored == ("html",)

    def test_lookalike_entries_are_not_the_manifest(self):
        archive = _zip(
            {
                "x_page_sessionstorage_ref_12.json": json.dumps(MANIFEST).encode(),
                "x_trafic_har_12.json": json.dumps(MANIFEST).encode(),
            }
        )
        assert read_capture_manifest(archive) is None


@pytest.fixture
def debugger(mock_settings, tmp_path):
    dbg = JobDebugger(har_path=str(tmp_path / "nonexistent-out-har"))
    dbg.jobdata_cache = tmp_path / "cache"
    return dbg


class TestDebugger:
    def test_manifest_sets_capture(self, debugger):
        debugger.jobdata_store = _store(
            {f"reports/static-jobdata-visitjob-NULL-{JOB}": _manifest_zip()}
        )
        art = debugger._find_artifacts(JOB)
        assert art.capture is not None
        assert art.to_dict()["capture"]["labels"]["har"]

    def test_no_manifest_leaves_none(self, debugger):
        debugger.jobdata_store = _store(
            {
                f"reports/static-jobdata-visitjob-NULL-{JOB}": _zip(
                    {f"20261222-1000_page_finalsource_{JOB}.html": b"<html/>"}
                )
            }
        )
        art = debugger._find_artifacts(JOB)
        assert art.capture is None
        assert art.to_dict()["capture"] is None

    def test_prefers_the_manifest_named_for_this_job(self, debugger):
        other = dict(MANIFEST, source="crawler")
        debugger.jobdata_store = _store(
            {
                f"reports/static-jobdata-visitjob-NULL-{JOB}": _zip(
                    {
                        "a_capture_1.json": json.dumps(other).encode(),
                        f"b_capture_{JOB}.json": json.dumps(MANIFEST).encode(),
                    }
                )
            }
        )
        assert debugger._find_artifacts(JOB).capture.source == "job"


def _run_cli(cli_runner, capture):
    report = JobDebugReport(job_id=JOB, artifacts=Artifacts(capture=capture))
    with patch("orchestrator.debug.JobDebugger") as dbg:
        dbg.return_value.debug_job.return_value = report
        return cli_runner.invoke(cli, ["debug", "job", str(JOB)])


class TestCli:
    def test_prints_labels(self, cli_runner):
        result = _run_cli(cli_runner, parse_capture_manifest(json.dumps(MANIFEST)))
        assert result.exit_code == 0, result.output
        assert "Capture (job, compact profile):" in result.output
        assert "cookies: not requested" in result.output
        assert "har: not recorded by this runner for this job" in result.output

    def test_without_manifest_prints_no_capture_line(self, cli_runner):
        result = _run_cli(cli_runner, None)
        assert result.exit_code == 0, result.output
        assert "Capture" not in result.output
        assert "not requested" not in result.output
