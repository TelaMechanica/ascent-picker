"""Bounded legacy Picker upgrade fence. RF switching remains receiver-owned.

Older engines have no QUIESCE command. Hold the existing configuration CAS lock,
temporarily publish an empty bank, and require the owner to report disabled/idle
before the existing installer can stop it. Preserve and restore exact config.
"""
from contextlib import contextmanager
import base64,hashlib,secrets,time
import caddx_picker_runtime
ROOT='/usrdata/ascent/widgets/picker'
DISABLED='ascent_picker_rt v1\nrc_enabled 0\n'

@contextmanager
def paused_upgrade(session,operations,check):
    check()
    # Older native installs can run with the owner's built-in disabled state
    # and no saved configuration. Lock verified absence without inventing one.
    inspect_digest = getattr(operations, 'picker_config_digest', None)
    if inspect_digest is not None and inspect_digest() is None:
        check()
        reply=session.transport.run(
            f'set -e; test ! -L {ROOT}; mkdir -p {ROOT}; '
            f'mkdir {ROOT}/.config-lock; '
            f'if [ -e {ROOT}/config.txt ] || [ -L {ROOT}/config.txt ]; then '
            f'rmdir {ROOT}/.config-lock; exit 8; fi; echo PICKER_ABSENCE_FENCED',timeout=15)
        if reply.get('stdout','').strip()!='PICKER_ABSENCE_FENCED':
            raise ValueError('Picker configuration absence was not fenced; software was not stopped')
        try:
            check();owner=caddx_picker_runtime.request(session)['runtime']
            if owner.get('enabled') is not False or owner.get('busy') is not False or owner.get('faulted'):
                raise ValueError('Unconfigured Picker did not confirm disabled and idle; software was not stopped')
            yield
        finally:
            check()
            reply=session.transport.run(
                f'set -e; test ! -e {ROOT}/config.txt; test ! -L {ROOT}/config.txt; '
                f'rmdir {ROOT}/.config-lock; echo PICKER_ABSENCE_RETAINED',timeout=15)
            if reply.get('stdout','').strip()!='PICKER_ABSENCE_RETAINED':
                raise ValueError('Picker configuration absence changed during upgrade; lock retained for inspection')
        return
    original=operations.picker_config_text()
    if len(original.encode('ascii'))>16384:raise ValueError('Picker config exceeds upgrade fence bound')
    digest=hashlib.sha256(original.encode()).hexdigest()
    disabled_digest=hashlib.sha256(DISABLED.encode()).hexdigest()
    encoded=base64.b64encode(DISABLED.encode()).decode()
    backup=ROOT+'/.lifecycle-config-'+secrets.token_hex(8)+'.bak'
    check()
    command=(f'set -e; mkdir {ROOT}/.config-lock; '
             f'test "$(sha256sum {ROOT}/config.txt | cut -d\' \' -f1)" = {digest} || '
             f'{{ rmdir {ROOT}/.config-lock; exit 8; }}; '
             f'cp {ROOT}/config.txt {backup}; printf %s {encoded} | base64 -d > {ROOT}/config.lifecycle-new; '
             f'mv {ROOT}/config.lifecycle-new {ROOT}/config.txt; echo PICKER_UPGRADE_FENCED')
    response=session.transport.run(command,timeout=15)
    if response.get('stdout','').strip()!='PICKER_UPGRADE_FENCED':
        raise ValueError('Picker upgrade fence was not confirmed. Inspect configuration before retrying.')
    try:
        idle=False
        for _ in range(6):
            check();owner=caddx_picker_runtime.request(session)['runtime']
            if owner.get('faulted'):
                raise ValueError('Picker owner reports an unresolved RF fault; software was not stopped')
            if owner.get('busy') is False and owner.get('enabled') is False:
                idle=True;break
            time.sleep(.5)
        if not idle:raise ValueError('Picker owner did not confirm disabled and idle; software was not stopped')
        yield
    finally:
        # A lost identity or concurrent external edit must not be overwritten.
        # Keep the backup/lock as evidence if restore cannot be established.
        check()
        response=session.transport.run(
            f'set -e; test "$(sha256sum {ROOT}/config.txt | cut -d\' \' -f1)" = {disabled_digest}; '
            f'test "$(sha256sum {backup} | cut -d\' \' -f1)" = {digest}; '
            f'cp {backup} {ROOT}/config.lifecycle-new; mv {ROOT}/config.lifecycle-new {ROOT}/config.txt; '
            f'test "$(sha256sum {ROOT}/config.txt | cut -d\' \' -f1)" = {digest}; '
            f'rmdir {ROOT}/.config-lock; echo PICKER_CONFIG_RESTORED',timeout=15)
        if response.get('stdout','').strip()!='PICKER_CONFIG_RESTORED':
            raise ValueError('Original Picker configuration restore is unconfirmed. Backup retained; inspect before retrying.')
