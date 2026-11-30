"""Picker payload lifecycle, invoked through authenticated widget Service Mode."""
from pathlib import Path
from contextlib import contextmanager
import base64
import hashlib
import io
import json
import shlex
import tempfile
import zipfile

ROOT = '/usrdata/ascent/widgets/picker'
BOOT_SCRIPT = '/etc/init.d/S99zascentpicker'
PAYLOAD = Path(__file__).parent / 'device_tools' / 'aarch64'
FILES = ('ascent_picker_rt', 'ascent_picker_overlay', 'libascent_uart_mirror_tap.so',
         'libascent_frame_overlay.so', 'picker-start.sh')
MAX_BUNDLE_SHA256 = '5731ec078c88fbae460a29070f00e18f585c89728ca7b5100c18b9604097fe7a'
MAX_BUNDLE_NAME = 'ascent-picker-1.2.1-bundle.zip'


@contextmanager
def _max_bundle_payload(bundle, *, sha256=MAX_BUNDLE_SHA256):
    # Only the exact reviewed release reaches ZIP parsing. Read its fixed
    # member names without extracting paths from the archive.
    limit = 2 * 1024 * 1024
    with Path(bundle).open('rb') as source:
        data = source.read(limit + 1)
    if len(data) > limit or hashlib.sha256(data).hexdigest() != sha256:
        raise ValueError('Picker bundle digest does not match the approved release.')
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as outer:
            variant = outer.read('variants/max.zip')
        with zipfile.ZipFile(io.BytesIO(variant)) as archive:
            payload = {name: archive.read(f'payload/{name}') for name in FILES}
    except (KeyError, zipfile.BadZipFile) as exc:
        raise ValueError('Picker bundle is missing its reviewed MAX payload.') from exc
    with tempfile.TemporaryDirectory(prefix='ascent-picker-') as directory:
        paths = {name: Path(directory) / name for name in FILES}
        for name, path in paths.items():
            path.write_bytes(payload[name])
        yield paths


def max_bundle_digests(bundle, *, sha256=MAX_BUNDLE_SHA256):
    with _max_bundle_payload(bundle, sha256=sha256) as paths:
        return {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in paths.items()}


def config_command(text: str, expected_digest: str | None) -> str:
    """Create-only seed or compare-and-swap explicit apply. Reconnect never calls this."""
    if expected_digest is not None and (len(expected_digest) != 64 or any(c not in '0123456789abcdef' for c in expected_digest)):
        raise ValueError('expected config digest required')
    # printf is a POSIX shell builtin. Native receivers need not ship the
    # external base64 applet used by the MAX packaging scripts. Quote the whole
    # ASCII document as data; never interpret its names or other contents.
    text.encode('ascii')
    quoted = shlex.quote(text)
    expected = expected_digest or 'absent'
    return (f"set -e; mkdir -p {ROOT}; mkdir {ROOT}/.config-lock || exit 9; "
            f"trap 'rmdir {ROOT}/.config-lock' EXIT; old=absent; "
            f"if [ -f {ROOT}/config.txt ]; then old=$(sha256sum {ROOT}/config.txt | cut -d' ' -f1); fi; "
            f"[ \"$old\" = {expected} ] || {{ echo PICKER_CONFIG_CONFLICT; exit 8; }}; "
            f'[ "$old" != {hashlib.sha256(text.encode("ascii")).hexdigest()} ] || {{ echo PICKER_CONFIG_OK unchanged=1; exit 0; }}; '
            f"printf '%s' {quoted} > {ROOT}/config.new; "
            f"mv {ROOT}/config.new {ROOT}/config.txt; "
            f'[ "$(sha256sum {ROOT}/config.txt | cut -d\' \' -f1)" = {hashlib.sha256(text.encode("ascii")).hexdigest()} ] '
            '|| { echo PICKER_CONFIG_READBACK_FAILED; exit 7; }; '
            "sync; echo PICKER_CONFIG_OK")


def install(session, *, max_bundle=None, bundle_sha256=MAX_BUNDLE_SHA256):
    if max_bundle is None:
        return _install(session)
    with _max_bundle_payload(max_bundle, sha256=bundle_sha256) as paths:
        return _install(session, paths)


def _install(session, paths=None):
    """Verify local staged bytes, then serialize lifecycle updates on the receiver."""
    layout = session.transport.run(
        'if test -f /tmp/fpvdata/bin/GlassesUI; then echo NATIVE_QT_LAYOUT; '
        'else echo LEGACY_LAYOUT; fi').get('stdout', '').strip()
    if layout == 'NATIVE_QT_LAYOUT':
        if paths is not None:
            raise ValueError('The MAX Picker bundle requires a MAX receiver.')
        # The MAX payload patches a different startup script and uses dynamic
        # Qt exports absent on Gnd485. Never let reinstall overwrite the exact
        # native profile with that payload, even when a previous install exists.
        native = '/usrdata/ascent/native-widgets-v1'
        verified = session.transport.run(
            'if test "$(sha256sum /tmp/fpvdata/bin/GlassesUI | cut -d \' \' -f 1)" = '
            '4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06 && '
            f'test -x {native}/ascent_picker_ipc_client && '
            f'(cd {native} && sha256sum -c payload.sha256 >/dev/null 2>&1); '
            'then echo NATIVE_PAYLOAD_VERIFIED; else echo NATIVE_PAYLOAD_REQUIRED; fi')
        if verified.get('stdout', '').strip() != 'NATIVE_PAYLOAD_VERIFIED':
            raise ValueError('This receiver requires its exact native Qt widget qualification installer. '
                             'The MAX Picker payload cannot be installed here.')
        import caddx_picker_runtime
        runtime = caddx_picker_runtime.request(session)['runtime']
        return {'ok': True, 'outcome': 'ALREADY_INSTALLED', 'widget_id': 'picker',
                'payload_installed': True, 'startup_requested': False,
                'runtime_available': True, 'runtime': runtime,
                'note': 'Exact native Qt payload verified; existing receiver runtime answered STATUS.'}
    if paths is None:
        manifest = json.loads((PAYLOAD.parent / 'picker_payload.json').read_text())
        paths = {}
        for name in FILES:
            path = (PAYLOAD.parent / 'install' / name) if name.endswith('.sh') else PAYLOAD / name
            key = 'runtime/' + path.relative_to(Path(__file__).parent).as_posix()
            if not path.is_file() or manifest.get('files', {}).get(key) != hashlib.sha256(path.read_bytes()).hexdigest():
                raise ValueError(f'Picker staged payload mismatch: {name}')
            paths[name] = path
    lock = f'{ROOT}/.install-lock'
    acquired = session.transport.run(
        f'set -e; test ! -L {ROOT}; mkdir -p {ROOT}; '
        f'test "$(readlink -f {ROOT})" = {ROOT}; mkdir {lock}; echo PICKER_INSTALL_LOCKED',
        timeout=12)
    if acquired.get('exit', 0) != 0 or acquired.get('stdout', '').strip() != 'PICKER_INSTALL_LOCKED':
        raise ValueError('Picker installation lock was not acquired.')
    try:
        return _install_locked(session, paths)
    finally:
        session.transport.run(f'rmdir {lock}', timeout=12)


def _replace_command(encoded, was_running):
    root, boot = shlex.quote(ROOT), shlex.quote(BOOT_SCRIPT)
    names = ' '.join((*FILES, 'ascent.manifest'))
    moves = '\n'.join(f'mv "$root/{name}.new" "$root/{name}"' for name in FILES)
    return f"""set -e
root={root}
boot={boot}
backup="$root/.replace-backup"
mkdir "$backup"
replacing=no
starting=no
cleanup() {{
    result=$?
    trap - EXIT
    if [ "$result" -ne 0 ] && [ "$replacing" = yes ]; then
        if [ "$starting" = yes ]; then
            "$root/picker-start.sh" stop || exit 1
        fi
        for name in {names}; do
            if [ -f "$backup/$name" ]; then
                mv -f "$backup/$name" "$root/$name" || exit 1
            else
                rm -f "$root/$name" || exit 1
            fi
        done
        if [ -f "$backup/boot" ]; then
            cp -p "$backup/boot" "$boot" || exit 1
        else
            rm -f "$boot" || exit 1
        fi
        if [ {'yes' if was_running else 'no'} = yes ] && [ -x "$root/picker-start.sh" ]; then
            "$root/picker-start.sh" start || exit 1
        fi
    fi
    rm -rf "$backup"
    exit "$result"
}}
trap cleanup EXIT
for name in {names}; do
    if [ -f "$root/$name" ]; then cp -p "$root/$name" "$backup/$name"; fi
done
if [ -f "$boot" ]; then cp -p "$boot" "$backup/boot"; fi
replacing=yes
if [ -x "$root/picker-start.sh" ]; then
    "$root/picker-start.sh" stop
else
    killall ascent_picker_rt ascent_picker_overlay 2>/dev/null || true
fi
{moves}
printf %s {shlex.quote(encoded)} | base64 -d > "$root/ascent.manifest"
cp "$root/picker-start.sh" "$boot"
chmod 755 "$boot"
starting=yes
"$root/picker-start.sh" start
echo PICKER_PAYLOAD_REPLACED"""


def _runtime_for_replacement(session):
    """Confirm the receiver owner is quiescent before touching the supervisor."""
    reply = session.transport.run(
        'command -v pidof >/dev/null || exit 8; '
        'if pidof ascent_picker_rt >/dev/null; then echo PICKER_PROCESS_RUNNING; '
        'elif [ "$?" -eq 1 ]; then echo PICKER_PROCESS_STOPPED; fi', timeout=20)
    probe = reply.get('stdout', '').strip()
    if probe == 'PICKER_PROCESS_RUNNING':
        import caddx_picker_runtime
        owner = caddx_picker_runtime.request(session)['runtime']
        safe = (owner.get('loaded') == 0 if owner.get('lifecycle') == 1
                else owner.get('enabled') is False)
        if owner.get('busy') or owner.get('faulted') or not safe:
            raise ValueError('Picker replacement requires its receiver-owned unload/upgrade barrier; software was not stopped')
    elif probe != 'PICKER_PROCESS_STOPPED':
        raise ValueError('Picker process state is unknown; payload was not replaced')
    return probe == 'PICKER_PROCESS_RUNNING'


def _install_locked(session, paths):
    _runtime_for_replacement(session)
    # Fixed file allowlist. Config is deliberately excluded from payload updates.
    digests = {name: hashlib.sha256(paths[name].read_bytes()).hexdigest() for name in FILES}
    for name in FILES:
        digest = digests[name]
        uploaded = session.transport.upload(paths[name], 'picker-' + name)
        staged = uploaded.get('remote_path') or '/tmp/picker-' + name
        # Validate returned path; never trust transport output as shell syntax.
        if staged != '/tmp/picker-' + name:
            raise ValueError('unexpected staged path')
        reply = session.transport.run(
            f"set -e; [ \"$(sha256sum {staged} | cut -d' ' -f1)\" = {digest} ]; "
            f"chmod 755 {staged}; mv {staged} {ROOT}/{name}.new; echo PICKER_FILE_STAGED")
        if reply.get('stdout', '').strip() != 'PICKER_FILE_STAGED':
            raise ValueError(f'Picker staging was not confirmed: {name}')
    # Digest manifest covers immutable payload only; config/layout persist independently.
    manifest = ''.join(f'{digests[name]}  {name}\n' for name in FILES)
    encoded = base64.b64encode(manifest.encode()).decode()
    # Recheck the owner after staging, before stopping the supervisor.
    was_running = _runtime_for_replacement(session)
    stopped=session.transport.run(f'set -e; /bin/sh {ROOT}/picker-start.sh.new supervise-stop; echo PICKER_SUPERVISOR_STOPPED',timeout=12)
    if stopped.get('stdout','').strip()!='PICKER_SUPERVISOR_STOPPED':
        raise ValueError('Picker supervisor stop is unconfirmed; payload was not replaced')
    # Stop the supervisor before replacing executable files. Persistent config survives.
    replaced = session.transport.run(
        _replace_command(encoded, was_running), timeout=60)
    if replaced.get('stdout', '').splitlines()[-1:] != ['PICKER_PAYLOAD_REPLACED']:
        raise ValueError('Picker payload replacement was not confirmed.')
    # Same narrowly matched boot tap hook as INSTALL_TO_VRX.sh; no live Ground restart.
    session.transport.run(_tap_hook_command(install=True))
    if session.transport.run(f'if [ -f {ROOT}/.unloaded ]; then echo PICKER_UNLOADED; fi').get('stdout','').strip()=='PICKER_UNLOADED':
        return {'ok':True,'outcome':'INSTALLED','widget_id':'picker','payload_installed':True,
                'startup_requested':False,'runtime_available':False,
                'note':'Picker software verified. It remains unloaded; configuration is retained.'}
    # File transfer and a start request are not evidence of a responding engine.
    # STATUS is read-only: never SELECT, retry a switch, or seed configuration.
    import caddx_picker_runtime
    try:
        runtime = caddx_picker_runtime.request(session)['runtime']
    except Exception as exc:
        return {'ok': False, 'outcome': 'INSTALLED_RUNTIME_UNAVAILABLE',
                'widget_id': 'picker', 'payload_installed': True,
                'startup_requested': True, 'runtime_available': False,
                'runtime_error': getattr(exc, 'code', type(exc).__name__),
                'note': 'Picker files were installed, but the runtime did not answer STATUS. '
                        'Inspect startup logs before retrying. '+str(exc)}
    return {'ok': True, 'outcome': 'INSTALLED', 'widget_id': 'picker',
            'payload_installed': True, 'startup_requested': True,
            'runtime_available': True, 'runtime': runtime,
            'note': 'Picker payload verified and runtime STATUS received. '
                    'Configuration and physical switching are separate checks.'}


def _tap_hook_command(*, install: bool):
    """Fixed vendor-init edit; never copy a 0600 staging file over boot code.

    HF1128's BusyBox cp propagated the staging file's mode, making the vendor
    boot script non-executable. Stage beside the destination, validate and set
    its executable mode BEFORE atomic replacement. A dot-prefixed temporary
    name cannot be run by rcS's S??* scan if interrupted.
    """
    prefix = f"LD_PRELOAD={ROOT}/libascent_uart_mirror_tap.so "
    if install:
        condition = '! grep -q libascent_uart_mirror_tap "$init"'
        prepare = ("grep -q 'nice -n -6 /ar8030soc/ar_ldy_gnd' \"$init\"; "
                   f"[ -f {ROOT}/S99ar8030.orig ] || cp \"$init\" {ROOT}/S99ar8030.orig; ")
        edit = f"s|nice -n -6 /ar8030soc/ar_ldy_gnd|{prefix}nice -n -6 /ar8030soc/ar_ldy_gnd|"
        verify = f"grep -q 'LD_PRELOAD={ROOT}/libascent_uart_mirror_tap.so' \"$tmp\"; "
    else:
        condition = f"grep -q 'LD_PRELOAD={ROOT}/libascent_uart_mirror_tap.so' \"$init\""
        prepare = ''
        edit = f"s|{prefix}||"
        verify = f"! grep -q 'LD_PRELOAD={ROOT}/libascent_uart_mirror_tap.so' \"$tmp\"; "
    return ("set -e; init=/etc/init.d/S99ar8030; "
            f"if {condition}; then {prepare}"
            "tmp=$(mktemp /etc/init.d/.ascent-picker-init.XXXXXX); "
            "trap 'rm -f \"$tmp\"' EXIT; "
            f"sed '{edit}' \"$init\" > \"$tmp\"; "
            f"test -s \"$tmp\"; {verify}"
            "chmod 755 \"$tmp\"; test -x \"$tmp\"; "
            "mv \"$tmp\" \"$init\"; fi; "
            # Also repair an already-present hook with a damaged file mode.
            "chmod 755 \"$init\"; test -x \"$init\"; sync")


def stop_command():
    # Remove only our hook/prefix; preserve a Mapster tap hook owned elsewhere.
    native = '/usrdata/ascent/native-widgets-v1/native-start.sh'
    return (f"set -e; if [ -f {native} ]; then /bin/sh {native} stop; else "
            f"if [ -x {ROOT}/picker-start.sh ]; then {ROOT}/picker-start.sh stop; fi; "
            "rm -f /etc/init.d/S99zascentpicker; "
            + _tap_hook_command(install=False) + '; fi')
