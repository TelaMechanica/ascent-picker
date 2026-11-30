"""Concrete `Receiver` adapter for the standalone Picker widget.

`picker_app.Receiver` is an interface; the standalone widget ships without one so
every receiver-dependent operation gates honestly. This module supplies a real
one, built from the already-vendored host modules, that drives a single
configured receiver over one transport:

  * ``SshTransport`` runs a shell command on the receiver over SSH using the
    managed Service Mode Ed25519 key (mirrors the Netrunner widget's transport).
  * ``ConfiguredReceiver`` implements the five adapter methods
    (`picker_status`, `read_t2`, `picker_config_digest`, `compare_and_swap`,
    `request`) through the vendored Picker modules, plus a sixth, `deploy`, that
    installs the Picker runtime payload onto the receiver.

Nothing here invents device state. A transport that cannot reach the receiver
raises; the `picker_app` callers turn that into a typed "receiver required /
unreadable" answer rather than a fabricated reading. Only the exact BbId ever
reaches the picker/RF layer (frozen naming architecture); a nickname is resolved
host-side in `picker_app` before any method here is called.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

import caddx_picker_device as cpd
import caddx_picker_runtime as picker_runtime
import picker_app
import picker_deploy


class ReceiverOperationError(Exception):
    """A receiver read/write could not be completed or returned an invalid reply."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class ReceiverBundleNotInstalled(ReceiverOperationError):
    """Deploy was requested but the hash-pinned receiver binaries are not staged.

    The binaries are built by ``receiver/build-max.sh`` and are deliberately not
    committed, so a source checkout cannot deploy until they are staged. This is
    reported honestly rather than pretending a deploy happened.
    """

    def __init__(self, message: str):
        super().__init__("RECEIVER_BUNDLE_NOT_INSTALLED", message)
        self.effects = "NONE"


class ConfigCASResult:
    """Compare-and-swap outcome for the Picker config write (shape picker_app reads)."""

    def __init__(self, ok: bool, sha256: str | None, unchanged: bool = False):
        self.ok = ok
        self.sha256 = sha256
        self.unchanged = unchanged


# --------------------------------------------------------------------------- #
# Transport
# --------------------------------------------------------------------------- #

class SshTransport:
    """Run one shell command on the receiver over SSH; return a result dict.

    The reply shape matches what the vendored Picker modules expect:
    ``{"ok", "exit", "stdout", "stderr"}``. ``ok`` means SSH connected and ran
    the command; ``exit`` is the remote command's own exit status. SSH's own
    connection failure (code 255), a spawn error, or a timeout raise ``OSError``
    so a dead transport is never mistaken for an empty or failed device reply.
    """

    def __init__(self, host, *, user="root", port=22, key=None, ssh="ssh",
                 scp="scp", connect_timeout=8):
        self.host = host
        self.user = user
        self.port = port
        self.key = key
        self.ssh = ssh
        self.scp = scp
        self.connect_timeout = connect_timeout

    def _base_opts(self):
        opts = ["-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new",
                "-o", "ConnectTimeout=%d" % self.connect_timeout]
        if self.key:
            opts += ["-o", "IdentitiesOnly=yes"]
        return opts

    def run(self, command, timeout=30):
        argv = [self.ssh, "-T", *self._base_opts(), "-p", str(self.port)]
        if self.key:
            argv += ["-i", self.key]
        argv += ["%s@%s" % (self.user, self.host), command]
        try:
            proc = subprocess.run(argv, input=b"", stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=timeout)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise OSError("Receiver transport failed: %s" % exc) from exc
        # 255 is ssh's own connection failure; any remote command uses its own code.
        if proc.returncode == 255:
            raise OSError("Receiver is not reachable over SSH")
        return {"ok": True, "exit": proc.returncode,
                "stdout": proc.stdout.decode("utf-8", "replace"),
                "stderr": proc.stderr.decode("utf-8", "replace")}

    def upload(self, local_path, remote_name):
        """Copy a staged file to /tmp/<remote_name> on the receiver.

        Only reached by the deploy payload path once local binaries are staged;
        returns the remote path the device-side staging shell then validates.
        """
        remote_path = "/tmp/" + remote_name
        argv = [self.scp, *self._base_opts(), "-P", str(self.port)]
        if self.key:
            argv += ["-i", self.key]
        argv += [str(local_path), "%s@%s:%s" % (self.user, self.host, remote_path)]
        try:
            proc = subprocess.run(argv, input=b"", stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise OSError("Receiver upload failed: %s" % exc) from exc
        if proc.returncode != 0:
            raise OSError("Receiver upload failed (scp exit %d)" % proc.returncode)
        return {"remote_path": remote_path}


class _Session:
    """Minimal session object the vendored Picker modules expect (``.transport``)."""

    def __init__(self, transport, *, device_id=None):
        self.transport = transport
        self.device_id = device_id


# --------------------------------------------------------------------------- #
# Receiver adapter
# --------------------------------------------------------------------------- #

MAX_CONFIG_BYTES = 64 * 1024


class ConfiguredReceiver(picker_app.Receiver):
    """A single configured receiver reached over one transport.

    Mirrors the desktop host's private receiver operations using only vendored
    modules, so the standalone widget drives the exact same host-side logic.
    """

    def __init__(self, transport, *, device_id=None):
        self._transport = transport
        self._session = _Session(transport, device_id=device_id)

    # -- runtime reads ----------------------------------------------------- #
    def picker_status(self) -> dict:
        """Receiver Picker runtime STATUS; raises on an unreadable/absent runtime."""
        return picker_runtime.request(self._session)["runtime"]

    def read_t2(self) -> dict:
        """Persistent receiver candidate membership from /factory/user_cfg.json.

        Returns ``{"ok": True, "candidates": [...]}`` when the receiver answered,
        or ``{"ok": False, "reason": ...}`` when the transport could not reach it.
        """
        device = cpd.PickerDevice(lambda cmd: self._transport.run(cmd).get("stdout", ""))
        try:
            candidates = device.candidates()
        except OSError as exc:
            return {"ok": False, "candidates": [], "reason": str(exc)}
        return {"ok": True, "candidates": candidates}

    # -- Picker configuration ---------------------------------------------- #
    def picker_config_digest(self) -> str | None:
        """sha256 of the deployed Picker config, or None when none is deployed.

        An arbitrary non-empty reply is reported unavailable, never silently
        converted into verified absence (mirrors the desktop host).
        """
        reply = self._transport.run(
            f"if [ ! -e {picker_deploy.ROOT}/config.txt ]; then echo PICKER_CONFIG_ABSENT; "
            f"else sha256sum {picker_deploy.ROOT}/config.txt; fi")
        if reply.get("ok") is False:
            raise ReceiverOperationError("RECEIVER_TRANSPORT_FAILED",
                                         "Receiver transport did not complete.")
        text = reply.get("stdout", "")
        if text.strip() == "PICKER_CONFIG_ABSENT":
            return None
        fields = text.split()
        if (len(fields) != 2 or not text.endswith("\n")
                or fields[1] != picker_deploy.ROOT + "/config.txt"
                or not re.fullmatch(r"[0-9a-f]{64}", fields[0])):
            raise ReceiverOperationError("INVALID_RECEIVER_REPLY",
                                         "Picker config digest is unavailable.")
        return fields[0]

    def compare_and_swap(self, text, expected_digest):
        """Create-only seed or compare-and-swap apply of the Picker config.

        Never reports ``ok`` unless the receiver confirmed ``PICKER_CONFIG_OK``.
        A conflict, a lock contention, or an unreachable transport all come back
        as ``ok=False`` rather than raising past the caller.
        """
        if (not isinstance(text, str) or not text.startswith("ascent_picker_rt v1\n")
                or not text.endswith("\n") or "\0" in text):
            raise ValueError("complete Picker configuration required")
        raw = text.encode("ascii")
        if len(raw) > MAX_CONFIG_BYTES:
            raise ValueError("Picker configuration too large")
        sha = hashlib.sha256(raw).hexdigest()
        command = picker_deploy.config_command(text, expected_digest)
        try:
            reply = self._transport.run(command)
        except OSError:
            return ConfigCASResult(ok=False, sha256=sha)
        if reply.get("ok") is False:
            return ConfigCASResult(ok=False, sha256=sha)
        lines = reply.get("stdout", "").splitlines()
        ok = lines == ["PICKER_CONFIG_OK"] or lines == ["PICKER_CONFIG_OK unchanged=1"]
        return ConfigCASResult(ok=ok, sha256=sha,
                               unchanged=lines == ["PICKER_CONFIG_OK unchanged=1"])

    # -- one SELECT dispatch ----------------------------------------------- #
    def request(self, target: str) -> dict:
        """Submit one SELECT to the receiver-owned Picker engine. No retry."""
        return picker_runtime.request(self._session, target)

    # -- payload deploy ---------------------------------------------------- #
    def unload(self) -> dict:
        return picker_deploy.unload(self._session)

    def removal_status(self) -> dict:
        return picker_deploy.removal_status(self._session)

    def deploy(self, body=None) -> dict:
        """Install the Picker runtime payload onto the receiver.

        Uses the vendored ``picker_deploy.install`` (same call the desktop host
        makes). The hash-pinned binaries are built by ``receiver/build-max.sh``
        and are not committed; when they are not staged this raises
        ``ReceiverBundleNotInstalled`` before any device state is changed, rather
        than claiming a deploy that could not happen.
        """
        body = body or {}
        max_bundle = body.get("max_bundle")
        try:
            return picker_deploy.install(self._session, max_bundle=max_bundle)
        except (FileNotFoundError, ModuleNotFoundError) as exc:
            raise ReceiverBundleNotInstalled(
                "The hash-pinned Picker receiver binaries are not staged in this "
                "build. Build them with receiver/build-max.sh before deploying.") from exc
        except ValueError as exc:
            message = str(exc)
            if ("staged payload mismatch" in message or "bundle" in message.lower()
                    or "payload" in message.lower()):
                raise ReceiverBundleNotInstalled(
                    "The Picker receiver payload is missing or does not match its "
                    "pinned digests; nothing was deployed.") from exc
            raise


def build_receiver(*, host=None, user="root", port=22, key=None, ssh="ssh",
                   scp="scp", device_id=None):
    """Construct a ConfiguredReceiver from connection settings, or None.

    With no ``host`` there is no configured receiver and the widget gates every
    receiver-dependent operation honestly.
    """
    if not host:
        return None
    transport = SshTransport(host, user=user, port=port, key=key, ssh=ssh, scp=scp)
    return ConfiguredReceiver(transport, device_id=device_id)
