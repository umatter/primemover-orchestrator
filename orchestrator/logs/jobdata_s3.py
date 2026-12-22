"""Read runner job data from the object store it is actually written to.

The runner writes every job's HAR, page source and lambda payload as a zip to
an S3-compatible store. Despite the ``awsS3.*`` config keys this is not AWS:
``awsS3.endpoint`` in the runner's ``secrets.properties`` is
``https://s3.qamelab.org``, which resolves to the box itself and terminates at
the local MinIO.

Local disk copies stopped in ``primemover_runner`` cadb15e, which set
``storage.local.enabled=false`` to run "S3-only on the VM". The write moved and
no reader followed: ``LogAggregator`` still looked in
``out/har``, a directory that is never created any more, so every HAR-backed
query returned an empty list rather than an error.

**The layout is flat, not a directory per job.** Objects live under two
prefixes and carry the job id as the last dash-separated token::

    reports/lambda-jobdata-lambdaselectjob-youtube_video_select-12691
    reports/static-jobdata-lambdaselectjob-youtube_video_select-12691
    reports/static-captcha-lambdaselectjob-youtube_video_select-12691
    finalsource/20260828-230139-page-finalsource-lambdaselectjob-...-12691

There is no prefix that selects one job, so finding a job's objects means
listing and matching the suffix. Listings are cached per instance because a
debug session asks for several jobs in a row and the bucket already holds tens
of thousands of keys.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import zipfile
import zlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - import only for type checking
    pass

logger = logging.getLogger(__name__)

CAPTURE_ARTIFACTS: tuple[str, ...] = ("html", "screenshot", "har", "cookies", "storage")

_CAPTURE_ENTRY = re.compile(r"_capture_\d+\.json$")


@dataclass(frozen=True)
class CaptureManifest:
    """What an experiment asked a job to store, and what the runner actually stored.

    Written by the runner into the job's ZIP only when the capture setting is in force.
    A job without one is a job where the setting was not used: readers claim nothing.
    """

    requested: tuple[str, ...]
    unavailable: tuple[str, ...]
    stored: tuple[str, ...]
    source: str
    profile: str

    def label(self, artifact: str) -> str:
        if artifact in self.stored:
            return "stored"
        if artifact not in self.requested:
            return "not requested"
        if artifact in self.unavailable:
            return "not recorded by this runner for this job"
        return "requested, missing"

    def labels(self) -> dict[str, str]:
        names = list(CAPTURE_ARTIFACTS)
        for name in (*self.requested, *self.unavailable, *self.stored):
            if name not in names:
                names.append(name)
        return {name: self.label(name) for name in names}

    def to_dict(self) -> dict[str, Any]:
        return {
            "requested": list(self.requested),
            "unavailable": list(self.unavailable),
            "stored": list(self.stored),
            "source": self.source,
            "profile": self.profile,
            "labels": self.labels(),
        }


def parse_capture_manifest(raw: bytes | str) -> CaptureManifest | None:
    """Parse a manifest; None (one WARNING, never an exception) when unreadable.

    An unreadable manifest reads like an absent one -- never as "nothing was requested".
    """
    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        logger.warning("capture manifest is not valid JSON; ignored")
        return None
    if not isinstance(data, dict) or not isinstance(data.get("requested"), list):
        logger.warning("capture manifest is not an object with a 'requested' list; ignored")
        return None

    def names(key: str) -> tuple[str, ...]:
        value = data.get(key)
        if not isinstance(value, list):
            return ()
        return tuple(item for item in value if isinstance(item, str))

    def text(key: str) -> str:
        value = data.get(key)
        return value if isinstance(value, str) else "unknown"

    return CaptureManifest(
        requested=names("requested"),
        unavailable=names("unavailable"),
        stored=names("stored"),
        source=text("source"),
        profile=text("profile"),
    )


def read_capture_manifest(archive: bytes) -> CaptureManifest | None:
    """The manifest of a static-jobdata ZIP, or None (no manifest is the normal case).

    A ZIP or a member that cannot be read is None and one WARNING, like an unreadable
    manifest: a broken deflate stream raises ``zlib.error``, a member flagged encrypted
    ``RuntimeError``, an unsupported compression method ``NotImplementedError``.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as zf:
            for name in zf.namelist():
                if _CAPTURE_ENTRY.search(name):
                    return parse_capture_manifest(zf.read(name))
    except zipfile.BadZipFile:
        logger.warning("job data is not a zip; no capture manifest read")
    except (zlib.error, RuntimeError, NotImplementedError, EOFError, OSError) as exc:
        logger.warning("capture manifest could not be read from the job data (%s); ignored", exc)
    return None


@dataclass(frozen=True)
class JobDataObject:
    """One stored object, with the job it belongs to."""

    key: str
    job_id: int
    size: int

    @property
    def kind(self) -> str:
        """Coarse type of the object, from its name.

        ``lambda-jobdata`` carries the decision payload, ``page-finalsource``
        the rendered HTML, ``static-jobdata`` the HAR.
        """
        name = self.key.rsplit("/", 1)[-1]
        for marker in ("lambda-jobdata", "static-jobdata", "static-captcha", "page-finalsource"):
            if marker in name:
                return marker
        return "unknown"


# The job id is the trailing token: "...-youtube_video_select-12691".
_JOB_ID_SUFFIX = re.compile(r"-(\d+)$")


class JobDataStore:
    """Lists and fetches runner job data from the MinIO bucket.

    Constructed with explicit values rather than reading settings itself so
    tests can drive it without touching the settings cache.
    """

    def __init__(
        self,
        endpoint: str,
        bucket: str,
        access_key: str | None,
        secret_key: str | None,
        prefixes: tuple[str, ...] = ("reports/", "finalsource/"),
        client: Any | None = None,
    ) -> None:
        self.endpoint = endpoint
        self.bucket = bucket
        self.access_key = access_key
        self.secret_key = secret_key
        self.prefixes = prefixes
        self._client = client
        self._listing: list[JobDataObject] | None = None

    @property
    def configured(self) -> bool:
        """True when credentials are present, so the store can be used."""
        return bool(self.access_key and self.secret_key)

    def _get_client(self) -> Any:
        if self._client is None:
            import boto3  # lazy: keeps CLI startup fast, matches the CLI convention

            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key,
            )
        return self._client

    def list_objects(self, refresh: bool = False) -> list[JobDataObject]:
        """List every job-data object under the configured prefixes.

        Objects whose name does not end in a job id are skipped rather than
        guessed at -- an unparseable key is not evidence about any job.
        """
        if self._listing is not None and not refresh:
            return self._listing

        client = self._get_client()
        found: list[JobDataObject] = []
        for prefix in self.prefixes:
            token: str | None = None
            while True:
                kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": prefix}
                if token:
                    kwargs["ContinuationToken"] = token
                response = client.list_objects_v2(**kwargs)
                for item in response.get("Contents", []):
                    key = item["Key"]
                    match = _JOB_ID_SUFFIX.search(key)
                    if not match:
                        continue
                    found.append(
                        JobDataObject(key=key, job_id=int(match.group(1)), size=item.get("Size", 0))
                    )
                if not response.get("IsTruncated"):
                    break
                token = response.get("NextContinuationToken")
                if not token:
                    break

        self._listing = found
        return found

    def objects_for_job(self, job_id: int) -> list[JobDataObject]:
        """Every stored object belonging to one job."""
        return [obj for obj in self.list_objects() if obj.job_id == job_id]

    def recent_job_ids(self, limit: int = 50) -> list[int]:
        """Job ids present in the store, highest first.

        Ids ascend with time, so this stands in for the mtime ordering the
        local-directory reader used.
        """
        return sorted({obj.job_id for obj in self.list_objects()}, reverse=True)[:limit]

    def reachable(self) -> bool:
        """Cheap liveness probe for `orchestrator doctor`.

        One list call capped at a single key -- confirms the endpoint answers
        and the credentials are accepted, without pulling the whole bucket
        (which holds tens of thousands of objects). Raises are the caller's to
        catch; a False here would hide the reason.
        """
        client = self._get_client()
        prefix = self.prefixes[0] if self.prefixes else ""
        resp = client.list_objects_v2(Bucket=self.bucket, Prefix=prefix, MaxKeys=1)
        return "Contents" in resp or resp.get("KeyCount", 0) == 0

    def read(self, key: str) -> bytes:
        """Fetch one object's bytes."""
        response = self._get_client().get_object(Bucket=self.bucket, Key=key)
        body = response["Body"]
        try:
            data: bytes = body.read()
        finally:
            close = getattr(body, "close", None)
            if close is not None:
                close()
        return data

    def resolve_session_storage(self, pointer: bytes | str) -> bytes | None:
        """The session storage a compact capture's pointer stands for.

        A runner crawler with ``capture_profile=compact`` stores an unchanged
        session storage as ``_page_sessionstorage_ref_<id>.json`` =
        ``{"same_as_job_id", "same_as_object", "sha256"}``: the earlier job of
        the same session that holds it in full, by its ``static-jobdata``
        identifier. The runner never chains pointers, so one hop suffices.

        Returns the stored bytes only when the object is found under one of
        the configured prefixes, holds that job's session-storage entry, and
        the entry hashes to ``sha256``. Anything else is None, logged: a
        pointer that cannot be followed is missing evidence, and handing back
        some other storage as this job's would be worse than none.
        """
        try:
            ref = json.loads(pointer)
            job_id = int(ref["same_as_job_id"])
            identifier = str(ref["same_as_object"])
            expected = str(ref["sha256"]).lower()
        except (ValueError, KeyError, TypeError) as e:
            logger.warning("session storage pointer not understood (%s): %r", e, pointer[:200])
            return None

        payload = None
        for prefix in self.prefixes:
            try:
                payload = self.read(prefix + identifier)
                break
            except Exception:  # noqa: S112 - NoSuchKey under this prefix: try the next
                continue
        if payload is None:
            logger.warning(
                "session storage pointer names %s, which is not in the store", identifier
            )
            return None

        entry_suffix = f"_page_sessionstorage_{job_id}.json"
        try:
            with zipfile.ZipFile(io.BytesIO(payload)) as zf:
                names = [n for n in zf.namelist() if n.endswith(entry_suffix)]
                if not names:
                    logger.warning("%s holds no session storage for job %s", identifier, job_id)
                    return None
                content = zf.read(names[0])
        except zipfile.BadZipFile:
            logger.warning("%s is not a zip; session storage pointer not followed", identifier)
            return None

        if hashlib.sha256(content).hexdigest() != expected:
            logger.warning("session storage of job %s does not match the pointer's hash", job_id)
            return None
        return content


def store_from_settings(settings: Any) -> JobDataStore:
    """Build a store from a Settings instance.

    Read with ``getattr`` defaults rather than attribute access: callers pass
    lightweight settings stand-ins (a ``SimpleNamespace`` carrying only the few
    fields a test needs), and a store that is merely unconfigured must not
    become an ``AttributeError`` in code that never touches job data.
    """
    raw_prefixes = getattr(settings, "jobdata_s3_prefixes", "") or ""
    prefixes = tuple(p.strip() for p in raw_prefixes.split(",") if p.strip())
    return JobDataStore(
        endpoint=getattr(settings, "jobdata_s3_endpoint", "https://s3.qamelab.org"),
        bucket=getattr(settings, "jobdata_s3_bucket", "primemoverrunner"),
        access_key=getattr(settings, "jobdata_s3_access_key", None),
        secret_key=getattr(settings, "jobdata_s3_secret_key", None),
        prefixes=prefixes or ("reports/", "finalsource/"),
    )
