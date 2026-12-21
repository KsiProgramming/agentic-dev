"""Sandboxes as local Docker containers, one per run.

The repo is cloned on the worker and copied into a per-run volume mounted at `/workspace`. The
container has no network, a read-only root filesystem, no capabilities and runs as a non-root
user. The checkout at `/workspace/repo` is owned by root, so agents can read it but not change
it. Its `.git`, `/workspace/worktrees` (writer nodes' worktrees) and `/workspace/.incoming` (files
on their way in or out) belong to the sandbox user, so writers can commit on their own branch.
`/workspace/artifacts` (the run's artifacts) is root's, like the checkout. Every
container and volume carries the `agentic.run_id` label, so leftovers can be swept. A run that is
resumed after its worker died gets a fresh sandbox: `open` first removes the one it left. A run
paused at a gate keeps its container and volume (`keep`), and `open(..., reuse=True)` attaches
to them again. A fresh sandbox for a run that has already worked is cloned at the run's base
commit, and the writers' branches the run saved are fetched into the clone on the worker before
it is copied in (12.2), so nothing a completed step committed is lost with a sandbox.

docker-py is blocking, so its calls run in threads.
"""

import asyncio
import contextlib
import io
import logging
import math
import posixpath
import shutil
import tarfile
import tempfile
import time
from collections.abc import AsyncGenerator, Collection, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from uuid import UUID, uuid4

import docker
from docker.errors import DockerException, ImageNotFound, NotFound
from docker.models.containers import Container
from docker.models.volumes import Volume
from docker.types import Mount

from agentic_sandbox.bundle import BranchBundle, import_bundles
from agentic_sandbox.errors import SandboxError
from agentic_sandbox.protocol import (
    DEFAULT_EXEC_TIMEOUT_S,
    MAX_PUT_FILE_BYTES,
    MAX_TAKE_FILE_BYTES,
    ExecResult,
    JobNetwork,
    check_artifact_name,
    check_skill_files,
    decode_capped,
)
from agentic_sandbox.source import RepoSource, clone_shallow

log = logging.getLogger("agentic_sandbox")

# Built from `packages/sandbox/Dockerfile` (compose builds it); other images are pulled if missing.
DEFAULT_IMAGE = "agentic-dev/sandbox:dev"
SANDBOX_DOCKERFILE_DIR = "packages/sandbox"
RUN_LABEL = "agentic.run_id"
JOB_LABEL = "agentic.job"
WORKSPACE = "/workspace"
REPO_DIR = f"{WORKSPACE}/repo"
WORKTREES_DIR = f"{WORKSPACE}/worktrees"
INCOMING_DIR = f"{WORKSPACE}/.incoming"
ARTIFACTS_DIR = f"{WORKSPACE}/artifacts"
SKILLS_DIR = f"{WORKSPACE}/skills"
SANDBOX_UID = 1000
SANDBOX_USER = f"{SANDBOX_UID}:{SANDBOX_UID}"
# Exit codes `timeout` gives a command it had to stop: GNU's, and busybox's (SIGTERM).
TIMED_OUT = 124
_TIMED_OUT_CODES = {TIMED_OUT, 128 + 15}


@dataclass(frozen=True)
class SandboxLimits:
    memory: str = "512m"
    cpus: float = 1.0
    pids: int = 256


@dataclass(frozen=True)
class JobLimits:
    """A job container's limits (4.8): a .NET restore or build needs more than the sandbox."""

    memory: str = "2g"
    cpus: float = 2.0
    pids: int = 512
    tmp: str = "256m"
    """The size of the job's `/tmp` (a tmpfs, counted in its memory)."""


@dataclass(frozen=True)
class RegistryEgress:
    """The egress proxy of one package registry (4.8, 13.2): the internal Docker network a job
    for that registry runs on, which has no other way out, and the proxy's URL on it."""

    network: str
    proxy_url: str


@dataclass(frozen=True)
class _Jobs:
    """What a run's sandbox needs to start job containers on its volume."""

    client: docker.DockerClient
    image: str
    volume: str
    run_id: UUID
    limits: JobLimits
    egress: Mapping[JobNetwork, RegistryEgress]

    @property
    def networks(self) -> frozenset[JobNetwork]:
        return frozenset({"none", *self.egress})

    def run(
        self,
        argv: Sequence[str],
        network: JobNetwork,
        cwd: str,
        timeout_s: float,
        env: Mapping[str, str],
    ) -> tuple[int, bytes, bytes]:
        environment = dict(env)
        network_mode = "none"
        if network != "none":
            registry = self.egress[network]
            network_mode = registry.network
            proxy = registry.proxy_url
            for name in ("HTTPS_PROXY", "HTTP_PROXY", "https_proxy", "http_proxy"):
                environment[name] = proxy
            environment["NO_PROXY"] = environment["no_proxy"] = ""
        container = self.client.containers.create(
            self.image,
            command=["timeout", str(max(1, math.ceil(timeout_s))), *argv],
            name=f"agentic-job-{self.run_id}-{uuid4().hex[:8]}",
            labels={RUN_LABEL: str(self.run_id), JOB_LABEL: "1"},
            user=SANDBOX_USER,
            working_dir=cwd,
            environment=environment,
            network_mode=network_mode,
            read_only=True,
            # Its own temp dir, writable by the sandbox user: MSBuild keeps its node sockets there,
            # and they hang on the run's volume.
            tmpfs={"/tmp": f"rw,noexec,nosuid,size={self.limits.tmp},mode=1777"},
            mounts=[Mount(WORKSPACE, self.volume, type="volume")],
            cap_drop=["ALL"],
            security_opt=["no-new-privileges"],
            mem_limit=self.limits.memory,
            nano_cpus=int(self.limits.cpus * 1e9),
            pids_limit=self.limits.pids,
            init=True,
        )
        try:
            container.start()
            try:
                # `timeout` stops the job; this only bounds the wait if the container hangs.
                status = cast(dict[str, int], container.wait(timeout=timeout_s + 30))
                exit_code = int(status.get("StatusCode", 1))
            except DockerException:
                raise
            except Exception:  # the Docker API's read timed out: the job hung past its own
                container.kill()
                exit_code = TIMED_OUT
            out = container.logs(stdout=True, stderr=False)
            err = container.logs(stdout=False, stderr=True)
        finally:
            _remove(container, None)
        return exit_code, out, err


class DockerSandbox:
    """Implements `Sandbox` with `docker exec` in the run's container, and jobs as containers
    on its volume (none when `jobs` is not given)."""

    def __init__(
        self, container: Container, jobs: _Jobs | None = None, restored: tuple[str, ...] = ()
    ) -> None:
        self._container = container
        self._jobs = jobs
        self._restored = restored

    @property
    def restored(self) -> tuple[str, ...]:
        return self._restored

    @property
    def workdir(self) -> str:
        return REPO_DIR

    @property
    def worktrees_dir(self) -> str:
        return WORKTREES_DIR

    async def exec(
        self,
        argv: Sequence[str],
        *,
        timeout_s: float = DEFAULT_EXEC_TIMEOUT_S,
        cwd: str | None = None,
    ) -> ExecResult:
        workdir = _checked_cwd(cwd)
        # The container stops the command itself; the thread only waits for it.
        cmd = ["timeout", str(max(1, math.ceil(timeout_s))), *argv]
        try:
            exit_code, out, err = await asyncio.to_thread(self._exec, cmd, workdir)
        except DockerException as e:
            log.warning("sandbox exec failed: %s", e)
            raise SandboxError("the sandbox is not available") from e
        stdout, out_cut = decode_capped(out)
        stderr, err_cut = decode_capped(err)
        if exit_code in _TIMED_OUT_CODES:
            exit_code = TIMED_OUT
            stderr += f"\ntimed out after {timeout_s:g} s"
        return ExecResult(exit_code, stdout, stderr, truncated=out_cut or err_cut)

    def _exec(self, cmd: list[str], workdir: str) -> tuple[int, bytes, bytes]:
        result = self._container.exec_run(cmd, user=SANDBOX_USER, workdir=workdir, demux=True)
        # With `demux=True` the output is a `(stdout, stderr)` pair, each `None` when empty.
        out, err = cast(tuple[bytes | None, bytes | None], result.output)
        return result.exit_code or 0, out or b"", err or b""

    async def put_file(self, data: bytes) -> str:
        if len(data) > MAX_PUT_FILE_BYTES:
            raise SandboxError(f"file too large for the sandbox: {len(data)} bytes")
        name = uuid4().hex
        archive = _one_file_tar(name, data)
        try:
            copied = await asyncio.to_thread(_put_archive, self._container, archive, INCOMING_DIR)
        except DockerException as e:
            log.warning("sandbox put_file failed: %s", e)
            raise SandboxError("the sandbox is not available") from e
        if not copied:
            raise SandboxError("could not copy the file into the sandbox")
        return f"{INCOMING_DIR}/{name}"

    @property
    def staging_dir(self) -> str:
        return INCOMING_DIR

    @property
    def artifacts_dir(self) -> str:
        return ARTIFACTS_DIR

    async def put_artifact(self, name: str, data: bytes) -> str:
        check_artifact_name(name)
        if len(data) > MAX_PUT_FILE_BYTES:
            raise SandboxError(f"artifact too large for the sandbox: {len(data)} bytes")
        # With the directory, so a sandbox kept from before artifacts existed gets it too.
        archive = _one_file_tar(name, data, uid=0, directory=posixpath.basename(ARTIFACTS_DIR))
        try:
            copied = await asyncio.to_thread(_put_archive, self._container, archive, WORKSPACE)
        except DockerException as e:
            log.warning("sandbox put_artifact failed: %s", e)
            raise SandboxError("the sandbox is not available") from e
        if not copied:
            raise SandboxError("could not copy the artifact into the sandbox")
        return f"{ARTIFACTS_DIR}/{name}"

    @property
    def skills_dir(self) -> str:
        return SKILLS_DIR

    async def put_skill(self, name: str, version: int, files: Mapping[str, bytes]) -> str:
        check_skill_files(name, version, files)
        if any(len(data) > MAX_PUT_FILE_BYTES for data in files.values()):
            raise SandboxError("a skill file is too large for the sandbox")
        target = f"{SKILLS_DIR}/{name}/v{version}"
        archive = _skill_tar(posixpath.relpath(target, WORKSPACE), files)
        try:
            copied = await asyncio.to_thread(_put_archive, self._container, archive, WORKSPACE)
        except DockerException as e:
            log.warning("sandbox put_skill failed: %s", e)
            raise SandboxError("the sandbox is not available") from e
        if not copied:
            raise SandboxError("could not copy the skill into the sandbox")
        return target

    async def take_file(self, path: str) -> bytes:
        name = posixpath.basename(path)
        if posixpath.normpath(path) != path or posixpath.dirname(path) != INCOMING_DIR or not name:
            raise ValueError("only files directly in the staging directory can be taken")
        try:
            return await asyncio.to_thread(_get_file, self._container, path)
        except NotFound:
            raise SandboxError("no such file in the sandbox") from None
        except DockerException as e:
            log.warning("sandbox take_file failed: %s", e)
            raise SandboxError("the sandbox is not available") from e
        finally:
            with contextlib.suppress(DockerException):
                await asyncio.to_thread(self._exec, ["rm", "-f", "--", path], REPO_DIR)

    @property
    def job_networks(self) -> frozenset[JobNetwork]:
        return self._jobs.networks if self._jobs else frozenset()

    async def run_job(
        self,
        argv: Sequence[str],
        *,
        network: JobNetwork,
        cwd: str,
        timeout_s: float,
        env: Mapping[str, str] | None = None,
    ) -> ExecResult:
        if posixpath.normpath(cwd) != cwd or not cwd.startswith(f"{INCOMING_DIR}/"):
            raise ValueError("a job works in a directory under the staging directory")
        if self._jobs is None or network not in self._jobs.networks:
            raise SandboxError(f"sandbox jobs have no {network!r} network")
        try:
            exit_code, out, err = await asyncio.to_thread(
                self._jobs.run, argv, network, cwd, timeout_s, env or {}
            )
        except DockerException as e:
            log.warning("sandbox job failed to run: %s", e)
            raise SandboxError("could not run the sandbox job") from e
        stdout, out_cut = decode_capped(out)
        stderr, err_cut = decode_capped(err)
        if exit_code in _TIMED_OUT_CODES:
            exit_code = TIMED_OUT
            stderr += f"\ntimed out after {timeout_s:g} s"
        return ExecResult(exit_code, stdout, stderr, truncated=out_cut or err_cut)


def _checked_cwd(cwd: str | None) -> str:
    """`cwd` (default the checkout) if it is the checkout or a directory under the worktrees."""
    if cwd is None:
        return REPO_DIR
    if posixpath.normpath(cwd) == cwd and (cwd == REPO_DIR or cwd.startswith(f"{WORKTREES_DIR}/")):
        return cwd
    raise ValueError("cwd must be the repo checkout or a worktree")


class DockerSandboxManager:
    """Implements `SandboxManager` with one container and one volume per run.

    `client` defaults to `docker.from_env()`. `local_root` is the only directory local repo paths
    may come from (none if unset). Job containers get `job_limits`, and reach a package registry
    through its entry in `egress` (a registry with none has no network for jobs).
    """

    def __init__(
        self,
        client: docker.DockerClient | None = None,
        *,
        image: str = DEFAULT_IMAGE,
        limits: SandboxLimits | None = None,
        job_limits: JobLimits | None = None,
        egress: Mapping[JobNetwork, RegistryEgress] | None = None,
        local_root: Path | None = None,
    ) -> None:
        self._client = client or docker.from_env()
        self._image = image
        self._limits = limits or SandboxLimits()
        self._job_limits = job_limits or JobLimits()
        self._egress = dict(egress or {})
        self._local_root = local_root
        self._kept: set[UUID] = set()

    def keep(self, run_id: UUID) -> None:
        self._kept.add(run_id)

    async def discard(self, run_id: UUID) -> None:
        self._kept.discard(run_id)
        if removed := await asyncio.to_thread(_sweep, self._client, f"{RUN_LABEL}={run_id}"):
            log.info("sandbox agentic-sandbox-%s discarded (%d container)", run_id, removed)

    async def exists(self, run_id: UUID) -> bool:
        return await asyncio.to_thread(self._exists, f"agentic-sandbox-{run_id}")

    def _exists(self, name: str) -> bool:
        for get in (self._client.containers.get, self._client.volumes.get):
            try:
                get(name)
            except NotFound:
                continue
            return True
        return False

    @asynccontextmanager
    async def open(
        self,
        run_id: UUID,
        repo: RepoSource,
        *,
        reuse: bool = False,
        git_env: Mapping[str, str] | None = None,
        at: str | None = None,
        restore: Sequence[BranchBundle] = (),
    ) -> AsyncGenerator[DockerSandbox]:
        name = f"agentic-sandbox-{run_id}"
        started = time.monotonic()
        volume: Volume | None = None
        container: Container | None = None
        restored: tuple[str, ...] = ()
        self._kept.discard(run_id)
        try:
            if reuse and (kept := await asyncio.to_thread(self._reopen, name)):
                container, volume = kept
                log.info("sandbox %s reopened in %.2f s", name, time.monotonic() - started)
            else:
                container, volume = await self._create_fresh(
                    name, run_id, repo, git_env, at, restore
                )
                restored = tuple(b.branch for b in restore)
                log.info("sandbox %s ready in %.2f s", name, time.monotonic() - started)
            jobs = _Jobs(self._client, self._image, name, run_id, self._job_limits, self._egress)
            yield DockerSandbox(container, jobs, restored)
        finally:
            if run_id in self._kept:
                self._kept.discard(run_id)
                log.info("sandbox %s kept for the run to continue", name)
            elif container is not None or volume is not None:
                # Shielded: a caller cancelled now (a stopping worker) must not skip the removal.
                await asyncio.shield(asyncio.to_thread(_remove, container, volume))
                log.info("sandbox %s removed after %.2f s", name, time.monotonic() - started)

    async def _create_fresh(
        self,
        name: str,
        run_id: UUID,
        repo: RepoSource,
        git_env: Mapping[str, str] | None,
        at: str | None = None,
        restore: Sequence[BranchBundle] = (),
    ) -> tuple[Container, Volume]:
        archive = await self._clone(repo, git_env, at, restore)
        volume: Volume | None = None
        container: Container | None = None
        try:
            if leftovers := await asyncio.to_thread(_sweep, self._client, f"{RUN_LABEL}={run_id}"):
                log.info("sandbox %s: removed %d left by an earlier attempt", name, leftovers)
            volume = await asyncio.to_thread(
                self._client.volumes.create, name=name, labels={RUN_LABEL: str(run_id)}
            )
            container = await asyncio.to_thread(self._create, name, run_id)
            if not await asyncio.to_thread(_put_archive, container, archive, WORKSPACE):
                raise SandboxError("could not copy the repo into the sandbox")
            await asyncio.to_thread(container.start)
        except DockerException as e:
            log.warning("sandbox %s could not be created: %s", name, e)
            await asyncio.shield(asyncio.to_thread(_remove, container, volume))
            raise SandboxError("could not create the sandbox container") from e
        except BaseException:
            await asyncio.shield(asyncio.to_thread(_remove, container, volume))
            raise
        return container, volume

    def _reopen(self, name: str) -> tuple[Container, Volume] | None:
        """The run's kept container (started again if it stopped) and volume; `None` if either
        is gone, and the run gets a fresh sandbox."""
        try:
            container = self._client.containers.get(name)
            volume = self._client.volumes.get(name)
            if container.status != "running":
                container.start()
        except DockerException as e:
            log.info("sandbox %s cannot be reopened (%s); creating a fresh one", name, e)
            return None
        return container, volume

    async def _clone(
        self,
        repo: RepoSource,
        git_env: Mapping[str, str] | None,
        at: str | None,
        restore: Sequence[BranchBundle],
    ) -> bytes:
        """A tar of the sandbox's `/workspace`: a shallow clone of `repo` at `repo/` (at the
        commit `at`, with the branches in `restore`), and the empty `worktrees/` and
        `.incoming/`."""
        staging = Path(tempfile.mkdtemp(prefix="agentic-clone-"))
        try:
            await clone_shallow(
                repo, staging / "repo", local_root=self._local_root, git_env=git_env, at=at
            )
            await import_bundles(staging / "repo", restore)
            return await asyncio.to_thread(_workspace_tar, staging / "repo")
        finally:
            await asyncio.to_thread(shutil.rmtree, staging, ignore_errors=True)

    def _create(self, name: str, run_id: UUID) -> Container:
        def create() -> Container:
            return self._client.containers.create(
                self._image,
                command=["tail", "-f", "/dev/null"],
                name=name,
                labels={RUN_LABEL: str(run_id)},
                user=SANDBOX_USER,
                working_dir=WORKSPACE,
                network_mode="none",
                read_only=True,
                tmpfs={"/tmp": "rw,noexec,nosuid,size=64m"},
                mounts=[Mount(WORKSPACE, name, type="volume")],
                cap_drop=["ALL"],
                security_opt=["no-new-privileges"],
                mem_limit=self._limits.memory,
                nano_cpus=int(self._limits.cpus * 1e9),
                pids_limit=self._limits.pids,
                init=True,
            )

        try:
            return create()
        except ImageNotFound:
            log.info("pulling sandbox image %s", self._image)
            try:
                self._client.images.pull(self._image)
            except DockerException as e:
                raise SandboxError(
                    f"sandbox image {self._image} is not available; build it with "
                    f"`docker build -t {self._image} {SANDBOX_DOCKERFILE_DIR}`"
                ) from e
            return create()


def _put_archive(container: Container, archive: bytes, path: str) -> bool:
    return container.put_archive(path, archive)  # pyright: ignore[reportUnknownMemberType]


def _get_file(container: Container, path: str) -> bytes:
    """The regular file `path` in the container, read through `docker cp`, if it is at most
    `MAX_TAKE_FILE_BYTES`."""
    chunks, stat = container.get_archive(path)
    size = int((stat or {}).get("size", 0))
    if size > MAX_TAKE_FILE_BYTES:
        raise SandboxError(f"file too large to take from the sandbox: {size} bytes")
    archive = b"".join(chunks)
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        member = next(iter(tar), None)
        if member is None or not member.isfile():
            raise SandboxError("not a regular file in the sandbox")
        extracted = tar.extractfile(member)
        assert extracted is not None
        return extracted.read()


def _workspace_tar(clone: Path) -> bytes:
    """The tar `open` copies to `/workspace`. The checkout (`repo/`) is owned by root, readable
    by all and writable by none but root. `repo/.git`, `worktrees/` and `.incoming/` belong to
    the sandbox user, so writer nodes can add worktrees and commit, but not touch the checkout.
    `artifacts/` is root's: the run's artifacts are copied there, for agents to read."""

    def normalise(info: tarfile.TarInfo) -> tarfile.TarInfo:
        git = info.name == "repo/.git" or info.name.startswith("repo/.git/")
        _own(info, SANDBOX_UID if git else 0)
        executable = info.isdir() or info.mode & 0o100
        info.mode = 0o755 if executable else 0o644
        return info

    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        tar.add(clone, arcname="repo", filter=normalise)
        for name in ("worktrees", ".incoming", "artifacts"):
            directory = tarfile.TarInfo(name)
            directory.type = tarfile.DIRTYPE
            directory.mode = 0o755
            _own(directory, 0 if name == "artifacts" else SANDBOX_UID)
            tar.addfile(directory)
    return buffer.getvalue()


def _one_file_tar(
    name: str, data: bytes, *, uid: int = SANDBOX_UID, directory: str | None = None
) -> bytes:
    """A tar holding the file `name` with `data`, owned by `uid` (the sandbox user unless
    given), inside `directory` (also `uid`'s) if given."""
    info = tarfile.TarInfo(f"{directory}/{name}" if directory else name)
    info.size = len(data)
    info.mode = 0o644
    info.mtime = int(time.time())
    _own(info, uid)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        if directory:
            folder = tarfile.TarInfo(directory)
            folder.type = tarfile.DIRTYPE
            folder.mode = 0o755
            _own(folder, uid)
            tar.addfile(folder)
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _skill_tar(directory: str, files: Mapping[str, bytes]) -> bytes:
    """A tar of the skill's files under `directory` (relative to `/workspace`): every directory
    and file is root's, directories 0555 and files 0444, so the sandbox user can read but never
    change them."""
    buffer = io.BytesIO()
    now = int(time.time())
    made: set[str] = set()

    def folder(path: str) -> tarfile.TarInfo:
        info = tarfile.TarInfo(path)
        info.type = tarfile.DIRTYPE
        info.mode = 0o555
        info.mtime = now
        _own(info, 0)
        return info

    with tarfile.open(fileobj=buffer, mode="w") as tar:
        parts = directory.split("/")
        for i in range(len(parts)):
            made.add("/".join(parts[: i + 1]))
            tar.addfile(folder("/".join(parts[: i + 1])))
        for rel, data in sorted(files.items()):
            segments = rel.split("/")[:-1]
            for i in range(len(segments)):
                sub = f"{directory}/{'/'.join(segments[: i + 1])}"
                if sub not in made:
                    made.add(sub)
                    tar.addfile(folder(sub))
            info = tarfile.TarInfo(f"{directory}/{rel}")
            info.size = len(data)
            info.mode = 0o444
            info.mtime = now
            _own(info, 0)
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def _own(info: tarfile.TarInfo, uid: int) -> None:
    info.uid = info.gid = uid
    info.uname = info.gname = "root" if uid == 0 else ""


def _remove(container: Container | None, volume: Volume | None) -> None:
    """Remove what `open` created; already-gone parts are fine, other errors are logged."""
    for part in (container, volume):
        if part is None:
            continue
        try:
            part.remove(force=True)
        except NotFound:
            pass
        except DockerException as e:
            log.warning("could not remove a sandbox part: %s", e)


def sweep_orphans(client: docker.DockerClient, keep: Collection[str] = frozenset()) -> int:
    """Remove every sandbox container and volume (label `agentic.run_id`) except those of the
    run ids in `keep` (runs still in flight on another worker); returns how many containers were
    removed."""
    return _sweep(client, RUN_LABEL, keep)


def _sweep(client: docker.DockerClient, label: str, keep: Collection[str] = frozenset()) -> int:
    """Remove the sandbox containers and volumes matching the `label` filter, except `keep`."""
    containers = [
        c
        for c in client.containers.list(all=True, filters={"label": label})
        if c.labels.get(RUN_LABEL) not in keep
    ]
    for container in containers:
        _remove(container, None)
    for volume in client.volumes.list(filters={"label": label}):
        labels = cast(dict[str, str], (volume.attrs or {}).get("Labels") or {})
        if labels.get(RUN_LABEL) not in keep:
            _remove(None, volume)
    return len(containers)
