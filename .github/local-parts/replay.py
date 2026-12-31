#!/usr/bin/env python3
"""Replay API changes through the workflow of the base and of the branch. Exits 1 unless every result is as expected."""
import os, re, subprocess, sys, yaml
from concurrent.futures import ThreadPoolExecutor
H, R, BASE, BRANCH = os.path.dirname(os.path.abspath(__file__)), 'repo', os.environ['BASE'], os.environ['BRANCH']
WF, SPEC = '.github/workflows/openapi-breaking-changes.yaml', 'api/swagger.yml'
CHECK = 'Check lakeFS swagger YAML backward compatibility'
def git(*a): return subprocess.run(['git', '-C', R, *a], check=True, capture_output=True, text=True).stdout
def put(p, t):
    os.makedirs(os.path.dirname(p), exist_ok=True); open(p, 'w').write(t); return p
wf = {'master': put('wf/master.yaml', git('show', f'{BASE}:{WF}')), 'branch': put('wf/branch.yaml', git('show', f'{BRANCH}:{WF}'))}
wf['WARN'] = put('wf/WARN.yaml', open(wf['branch']).read().replace('fail-on: ERR', 'fail-on: WARN'))
assert open(wf['WARN']).read() != open(wf['branch']).read() and 'fail-on-diff: true' in open(wf['master']).read()
bad = []
def expect(what, got, want):
    ok = got == want; print(f"{'ok ' if ok else 'BAD'} {what}: {got}" + ('' if ok else f', expected {want}'), flush=True)
    if not ok: bad.append(what)
def run(side, name, old, new):
    """-> (passes or fails, errors listed by the breaking check)"""
    d = f'out/{name}-{side}'
    p = subprocess.run([sys.executable, f'{H}/run_job.py', wf[side], old, new, d], capture_output=True, text=True)
    first = p.stdout.splitlines()[0] if p.stdout else p.stderr
    assert re.match(r'exit [01]  \| ' + CHECK + '$', first) and p.returncode in (0, 1), (name, side, p.stdout, p.stderr)
    # a failing job must fail in the breaking check, not somewhere else
    assert (p.returncode == 1) == first.startswith('exit 1'), (name, side, p.stdout)
    part = open(d + '/log.txt').read().split('\n### exit')[0]
    return ('fails' if p.returncode else 'passes'), len(re.findall(r'(?m)^::error ', part)), len(re.findall(r'(?m)^::warning ', part))
def at(c, name): return put(f'specs/{name}.yml', git('show', f'{c}:{SPEC}'))

print('=== single changes')
rm, back = '4d684e449', '6700f98b3'
for c in (rm, back): print(git('log', '-1', '--format=%H %cI %s', c).strip())
o, n = at(rm + '^', 'rm-old'), at(rm, 'rm-new')
d = yaml.safe_load(open(o)); path = d['paths']['/repositories/{repository}/metadata']
ops = [k for k in path if k in ('get', 'post', 'delete', 'put', 'patch')]
for k in ops: path[k]['deprecated'] = True
dep = put('specs/deprecated.yml', yaml.safe_dump(d, sort_keys=False))
expect('operations removed by #10364', len(ops), 3)
same = at(BASE, 'master')
for what, a, b, m, br in [('#10364, removes three operations', o, n, ('passes', 3), ('fails', 3)),
                          ('#10365, puts them back', at(back + '^', 'back-old'), at(back, 'back-new'), ('passes', 0), ('passes', 0)),
                          ('no change', same, same, ('passes', 0), ('passes', 0)),
                          ('the operations of #10364 marked deprecated', o, dep, ('passes', 0), ('passes', 0)),
                          ('the same operations removed after that', dep, n, ('passes', 0), ('passes', 0))]:
    for side, want in (('master', m), ('branch', br)):
        expect(f'{what}, {side}', run(side, re.sub(r'\W+', '-', what), a, b)[:2], want)
print('--- log of #10364 on the branch'); print(open('out/-10364-removes-three-operations-branch/log.txt').read())

print('=== each commit to api/swagger.yml since the input was renamed')
commits = git('log', '--since=2024-05-09T19:02:49Z', '--format=%h', BASE, '--', SPEC).split()
def one(c):
    o, n = at(c + '^', c + '-old'), at(c, c + '-new')
    return c, {s: run(s, c, o, n) for s in wf}
got = {s: [] for s in wf}
with ThreadPoolExecutor(4) as ex:
    for c, r in ex.map(one, commits):
        subject = git('log', '-1', '--format=%cs %s', c).strip()
        print(c, ' '.join(f'{s}={v[0]}({v[1]} errors, {v[2]} warnings)' for s, v in r.items()), '|', subject[:100], flush=True)
        for s, v in r.items():
            if v[0] == 'fails': got[s].append(int(re.search(r'\(#(\d+)\)$', subject)[1]))
ERR = [8126, 8190, 8207, 8212, 9423, 10364, 10370, 10532]
expect('commits replayed', len(commits), 60)
expect('commits that fail, master', sorted(got['master']), [])
expect('commits that fail, branch (ERR)', sorted(got['branch']), ERR)
expect('commits that fail, WARN', sorted(got['WARN']), sorted(ERR + [8198, 10603]))

print('=== open pull requests that change files in api/')
for pr in (10376, 10488, 10508):
    git('fetch', '-q', 'https://github.com/treeverse/lakeFS.git', f'refs/pull/{pr}/head:pr{pr}', '+refs/heads/master:upstream')
    mb = git('merge-base', 'upstream', f'pr{pr}').strip(); a, b = at(mb, f'pr{pr}-old'), at(f'pr{pr}', f'pr{pr}-new')
    expect(f"#{pr} at {git('rev-parse', '--short', f'pr{pr}').strip()} (specification {'unchanged' if open(a).read() == open(b).read() else 'changed'}), branch", run('branch', f'pr{pr}', a, b)[0], 'passes')

print('=== oasdiff alone, as in the pull request text')
for extra, want in (['--fail-on', 'ERR'], 1), ([], 0):
    p = subprocess.run(['docker', 'run', '--rm', '-v', f'{os.getcwd()}/specs:/specs', 'tufin/oasdiff:v1.46.0', 'breaking', '/specs/rm-old.yml', '/specs/rm-new.yml', *extra], capture_output=True, text=True)
    print(p.stdout, p.stderr); expect(f"exit code with {' '.join(extra) or 'no --fail-on'}", p.returncode, want)
    expect('removed operations listed', len(re.findall('api-path-removed-without-deprecation', p.stdout)), 3)
print('RESULT', 'all as expected' if not bad else f'{len(bad)} NOT AS EXPECTED: {bad}')
sys.exit(bool(bad))
