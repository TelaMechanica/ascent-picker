"""Thin Service Mode client for the VRX-owned Picker. No RF or verification logic."""
from __future__ import annotations
import shlex
import re

PORT = 50126
# Match the reserved unlinked value in a_posd_observe.
_NO_PEER = bytes((0x66, 0, 0, 0)).hex(":").upper()


class PickerRequestError(ValueError):
    """A missing reply cannot establish non-execution of a sent command."""
    def __init__(self, code, message, *, effects='UNKNOWN', evidence=None, transport_result='unconfirmed'):
        super().__init__(message)
        self.code, self.effects, self.evidence = code, effects, evidence or {}
        self.transport_result = transport_result

def command(line: str) -> str:
    if line not in ('STATUS','QUIESCE') and not re.fullmatch(r'SELECT BBID (?:[0-9A-F]{2}:){3}[0-9A-F]{2}', line):
        raise ValueError('invalid Picker command')
    # Entire conversation bounded on the receiver AND by SshTransport.run. No retry.
    script = (f'exec 3<>/dev/tcp/127.0.0.1/{PORT} || exit 7; '
              f"printf '%s\\n' {shlex.quote(line)} >&3; cat <&3")
    prerequisites = ("for tool in timeout bash; do command -v \"$tool\" >/dev/null 2>&1 || "
                     "{ printf 'PICKER_IPC_UNAVAILABLE missing=%s\\n' \"$tool\"; exit 0; }; done; ")
    legacy = prerequisites + f'timeout {3 if line in ("STATUS", "QUIESCE") else 45} bash -c ' + shlex.quote(script)
    # Exact-profile native installations carry a tiny bounded loopback client.
    # It transports this same single-owner protocol; it owns no RF state and
    # never retries an operation. Older/MAX installations keep their path.
    root = '/usrdata/ascent/native-widgets-v1'
    helper = root + '/ascent_picker_ipc_client'
    # Full UI attestation belongs at startup/install and before a mutating
    # request. STATUS is a read-only observation and can be polled: hashing a
    # 20MB UI on every status read would unnecessarily load the receiver.
    attest = ('' if line == 'STATUS' else
              'test "$(sha256sum /tmp/fpvdata/bin/GlassesUI | cut -d \' \' -f 1)" = '
              '4da6a97374139187246fd7b0869720ccafb5c8cf531951d72a5c1c03b5022b06 || exit 8; ')
    return (f'if [ -x {helper} ]; then ' + attest +
            f'(cd {root} && sha256sum -c payload.sha256 >/dev/null 2>&1) || exit 8; '
            f"printf '%s\\n' {shlex.quote(line)} | {helper}; "
            f'else {legacy}; fi')

def parse(text: str) -> dict:
    prerequisite = re.fullmatch(r'PICKER_IPC_UNAVAILABLE missing=(timeout|bash)\n', text)
    if prerequisite:
        raise ValueError('Receiver Picker IPC requires ' + prerequisite.group(1)
                         + ', which is unavailable. Runtime installation state is unknown; no Picker command was sent.')
    if len(text) > 4096:
        raise ValueError('oversized Picker reply')
    lines = [s for s in text.splitlines(keepends=True) if s.startswith('STATUS ')]
    if len(lines) != 1 or not lines[0].endswith('\n'):
        raise ValueError('Picker runtime did not return complete status')
    pairs = [token.split('=', 1) for token in lines[0].split()[1:]]
    if any(len(pair) != 2 for pair in pairs) or len({p[0] for p in pairs}) != len(pairs):
        raise ValueError('malformed Picker status fields')
    fields = dict(pairs)
    try:
        for k in ('enabled', 'active', 'cur', 'busy', 'faulted', 'outcome', 'phase', 'reason'):
            fields[k] = int(fields[k])
        for k in ('rc_fresh', 'rc_enabled'):
            fields[k] = int(fields.get(k, 0))
        for k,limit in (('recovery_ok',1),('rc_proto',2),('rc_us',2200),('cooldown_ms',300000),('switch_ms',4294967295),('acquire_ms',4294967295)):
            if k in fields:
                fields[k]=int(fields[k])
                if not 0 <= fields[k] <= limit:
                    raise ValueError('invalid Picker observation field')
        if fields['rc_fresh'] and 'rc_proto' in fields and (fields['rc_proto'] not in (1,2) or not 800 <= fields.get('rc_us',0) <= 2200):
            raise ValueError('inconsistent Picker RC observation')
        if any(fields[k] not in (0, 1) for k in ('enabled', 'busy', 'faulted', 'rc_fresh', 'rc_enabled')):
            raise ValueError('invalid Picker boolean')
        # Native cur is a rack index. Only the populated, bound subset is active.
        configured = int(fields.get('configured', fields['active']))
        if not (0 <= fields['active'] <= configured <= 8 and -1 <= fields['cur'] < max(1, configured)
                and 0 <= fields['outcome'] <= 5 and 0 <= fields['phase'] <= 6 and 0 <= fields['reason'] <= 2):
            raise ValueError('invalid Picker state range')
        if fields['result'] not in ('status', 'verified', 'busy', 'failed', 'refused','quiesced'):
            raise ValueError('invalid Picker result')
        if 'lifecycle' in fields:
            fields['lifecycle']=int(fields['lifecycle']);fields['loaded']=int(fields['loaded'])
            if fields['lifecycle']!=1 or fields['loaded']not in (0,1):raise ValueError('invalid Picker lifecycle')
        for k in ('target', 'commanded', 'linked'):
            if k == 'linked' and k not in fields:
                continue
            value = fields[k]
            if value != '-' and (not re.fullmatch(r'(?:[0-9A-F]{2}:){3}[0-9A-F]{2}', value)
                                 or value in {':'.join([pair] * 4) for pair in ('00', 'FF')}):
                raise ValueError('invalid runtime identity')
            fields[k] = None if value == '-' else value
    except (KeyError, TypeError) as e:
        raise ValueError('incomplete Picker status') from e
    if fields.get('linked') and (fields['linked'] == _NO_PEER or fields['busy'] or
                                 fields['faulted'] or not fields['enabled'] or not fields.get('loaded')):
        raise ValueError('inconsistent live peer')
    if fields['target'] is not None and (not fields['enabled'] or fields['busy'] or fields['faulted']
            or fields['outcome'] != 1 or fields['phase'] != 5 or fields['cur'] < 0
            or fields['target'] != fields['commanded']):
        raise ValueError('inconsistent Picker verified identity')
    if fields['target'] is None and fields['cur'] != -1:
        raise ValueError('unverified Picker cell')
    for k in ('enabled', 'busy', 'faulted', 'rc_fresh', 'rc_enabled'):
        fields[k] = bool(fields[k])
    return fields


def quiesce(session) -> dict:
    """Obtain the receiver-owned unload barrier before stopping software."""
    try:
        reply = session.transport.run(command('QUIESCE'), timeout=20)
        if not reply or reply.get('exit', 0) != 0 or reply.get('ok') is False:
            raise ValueError('Picker runtime did not confirm the command')
        status = parse(reply.get('stdout', ''))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        raise PickerRequestError('PICKER_NOT_QUIESCED', 'Picker did not confirm it was safe to stop.') from exc
    if (status.get('result') != 'quiesced' or status.get('lifecycle') != 1
            or status.get('loaded') != 0 or status.get('busy') or status.get('faulted')):
        raise PickerRequestError('PICKER_NOT_QUIESCED', 'Picker did not confirm it was safe to stop.')
    return status


def request(session, bbid: str | None = None) -> dict:
    cmd = command('SELECT BBID ' + bbid if bbid else 'STATUS')
    try:
        reply = session.transport.run(cmd, timeout=50 if bbid else 5) or {}
    except Exception as exc:
        raise PickerRequestError(getattr(exc, 'code', 'PICKER_TRANSPORT_UNKNOWN'),
            'Picker outcome unknown; the receiver may have received or executed the request.',
            evidence={'transport_error': str(exc), **getattr(exc, 'evidence', {})}) from exc
    if not isinstance(reply, dict) or reply.get('ok') is False or reply.get('exit', 0) != 0:
        raise PickerRequestError('PICKER_TRANSPORT_UNKNOWN',
            'Picker transport did not confirm completion; receiver outcome unknown.',
            evidence={k:reply.get(k) for k in ('ok','exit','stderr')} if isinstance(reply,dict) else {})
    text = reply.get('stdout', '')
    if isinstance(text, str) and re.fullmatch(r'PICKER_IPC_UNAVAILABLE missing=(timeout|bash)\n', text):
        raise PickerRequestError('PICKER_IPC_UNAVAILABLE',
            'Receiver IPC prerequisite unavailable; no Picker command was sent.', effects='NONE', transport_result='completed')
    try:
        status = parse(text)
    except (ValueError, TypeError, AttributeError) as exc:
        raise PickerRequestError('PICKER_REPLY_UNKNOWN',
            'Picker reply is empty, malformed or incomplete; receiver outcome unknown.',
            evidence={'reply_error': str(exc)}, transport_result='completed') from exc
    result = status.get('result', 'status')
    if (bbid is None and result != 'status') or (bbid is not None and result == 'status'):
        raise PickerRequestError('PICKER_REPLY_UNKNOWN', 'Unexpected Picker reply; receiver outcome unknown.', transport_result='completed')
    if result == 'verified' and (not status['enabled'] or status['busy'] or status['faulted'] or
                                 status['target'] != bbid or status['phase'] != 5):
        raise PickerRequestError('PICKER_REPLY_UNKNOWN', 'Inconsistent Picker verification; receiver outcome unknown.', transport_result='completed')
    answer = {'ok': result == 'verified', 'outcome': result, 'runtime': status,
              'target': bbid, 'selected_target': status['target'],
              'transport_result': 'reply_received',
              'request_acceptance': 'refused' if result in ('busy', 'refused') else 'accepted',
              'verification': 'transaction_target' if result == 'verified' else 'unverified',
              'physical_effect_verified': False}
    if result != 'verified':
        answer['effects'] = 'NONE' if result in ('busy', 'refused') else 'POSSIBLE_PARTIAL'
    return answer
