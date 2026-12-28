#!/usr/bin/env python3
"""Render a private review directory. No system changes, pip, git or network."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
B3 = ROOT / 'stick-server/testers/b3'
DEFAULT_BASE = '/srv/workout-buddy'
# Explicit paths work in an unpacked source archive. Never walk a checkout for data.
MODULES = {
    'stick-server': 'coach coach_evidence coach_history context_reader guide heights_page history liftfiles notes replay_server sheet '
                    'sheets_api today today_page uploads',
    'stick-server/testers': 'connector dashboard device_control phone_relay front installer invitations pages pairing releases runner signin_page tester',
    'lift': 'analyze analyze_v2 export_expected learn liftcal profile_wire synth',
    'lift/replay': '__init__ __main__ closed data naming page sets sides simple stood_out words',
}
NOTICES = ('about', 'privacy', 'terms')


def validate(cfg):
    if not isinstance(cfg, dict) or set(cfg) != {'base', 'origin', 'port', *NOTICES}:
        raise ValueError('expected only base, origin, port, about, privacy and terms')
    for key in ('base', 'origin', *NOTICES):
        if not isinstance(cfg[key], str) or not cfg[key].strip():
            raise ValueError(f'{key} must be nonempty text')
    # These values also appear in shell, systemd and sudoers syntax. The operator
    # checks that the target on the installation host is a canonical path.
    if not re.fullmatch(r'/(srv|opt)/[a-z][a-z0-9_-]{0,62}', cfg['base']):
        raise ValueError('base must be a single simple directory below /srv or /opt')
    label = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
    # The stick accepts an 80-character pairing URL including /pair?c= and the eight-character code.
    if len(cfg['origin']) > 64:
        raise ValueError('public HTTPS origin must fit in 64 characters for StickS3 pairing')
    if not re.fullmatch(rf'https://(?:{label}\.)+[a-z]{{2,63}}', cfg['origin']):
        raise ValueError('use https:// followed by a lowercase DNS name only')
    if type(cfg['port']) is not int or not 1024 <= cfg['port'] <= 65535:
        raise ValueError('port must be an integer from 1024 to 65535')


def stage_installer(kit, origin, put):
    # Load only our own verifier. A kit is data, never a Python import path.
    spec = importlib.util.spec_from_file_location('kit_release', ROOT / 'stick/install/release.py')
    release = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(release)
    if kit.is_symlink() or release.verify(kit)['origin'] != origin:
        raise ValueError('use a complete local kit for this exact service origin')
    for file in sorted(kit.iterdir()):
        put('installer/' + file.name, file.read_bytes())
    return release


def render(cfg, out, kit=None):
    validate(cfg)
    base, origin, port = cfg['base'], cfg['origin'], cfg['port']
    out.mkdir(mode=0o700)  # never overwrite a previous stage
    sums = []

    def source(path):
        if path.resolve() != path or not path.is_file():
            raise ValueError(f'missing or linked runtime file {path.relative_to(ROOT)}')
        return path.read_bytes()

    def put(path, data, mode=0o644):
        if isinstance(data, str):
            data = data.encode()
        if path.endswith('.py') or path in ('bin/tester-run', 'bin/tester-admin'):
            compile(data, path, 'exec')
        dst = out / path
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        dst.chmod(mode)
        sums.append(f'{hashlib.sha256(data).hexdigest()}  {path}\n')

    if kit is not None:
        release = stage_installer(kit, origin, put)
        if release.verify(out / 'installer')['origin'] != origin:
            raise ValueError('installer changed during staging')

    for folder, names in MODULES.items():
        for name in names.split():
            path = Path(folder) / (name + '.py')
            put(f'code/{path}', source(ROOT / path))

    # Privileged helpers must use fixed canonical paths even with a hostile
    # environment. Render their existing constants, including the installed/test
    # mode discriminator. Fail closed if the source no longer matches.
    for name in ('tester-admin', 'tester-run', 'wb'):
        script = source(B3 / name).decode()
        expected = ['base=' + DEFAULT_BASE] if name == 'wb' else [f"BASE = '{DEFAULT_BASE}'"]
        if name == 'tester-run':
            expected.append(f"INSTALLED = '{DEFAULT_BASE}/bin/tester-run'")
        if name == 'wb':
            marker = 'TESTERS_DIR="$svc"'
            if script.count(marker) != 1:
                raise ValueError('unexpected wb environment')
            script = script.replace(marker, f'{marker} TESTERS_BASE="$base" TESTERS_PUBLIC={origin} TESTERS_PORT={port}')
        if not all(line in script.splitlines() for line in expected):
            raise ValueError(f'unexpected {name} path settings')
        put('bin/' + name, script.replace(DEFAULT_BASE, base), 0o755)
    subprocess.run(['/bin/bash', '-n', out / 'bin/wb'], check=True)
    put('sudoers', f'wbsvc ALL=(%wbtesters) NOPASSWD: {base}/bin/tester-run ""\n', 0o440)
    unit = source(HERE / 'workout-buddy.service').decode()
    put('workout-buddy.service', unit.replace('@BASE@', base).replace('@ORIGIN@', origin).replace('@PORT@', str(port)))
    put('site.json', json.dumps({key: cfg[key] for key in NOTICES}, indent=2) + '\n')
    put('requirements.txt', source(HERE / 'requirements.txt'))
    (out / 'SHA256SUMS').write_text(''.join(sums))
    print(f'Checked {len(sums)} files for {origin} -> 127.0.0.1:{port} under {base}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('config', type=Path)
    parser.add_argument('--stage', type=Path, help='keep files in this NEW directory instead of a dry run')
    parser.add_argument('--kit', type=Path, help='include a complete verified browser installer for this origin')
    args = parser.parse_args()
    try:
        cfg = json.loads(args.config.read_text())
        if args.stage:
            render(cfg, args.stage, args.kit)
        else:
            with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
                render(cfg, Path(tmp) / 'stage', args.kit)
            print('Dry run only. Temporary stage removed.')
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    main()
