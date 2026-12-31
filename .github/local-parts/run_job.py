#!/usr/bin/env python3
"""Run the job of openapi-breaking-changes.yaml on two given versions of api/swagger.yml, without network.
usage: run_job.py WORKFLOW OLD.yml NEW.yml WORKDIR [extra 'with' key=value ...]
The checkout steps are replaced by copies of OLD and NEW; every other step comes from the workflow file.
'uses: oasdiff/oasdiff-action/X@main' runs the image built from that action's Dockerfile, with the inputs as INPUT_* like GitHub does."""
import sys, os, re, shutil, subprocess, yaml
wf, old, new, wd, extra = sys.argv[1], sys.argv[2], sys.argv[3], os.path.abspath(sys.argv[4]), dict(a.split('=',1) for a in sys.argv[5:])
ACT = os.environ['ACTION_DIR']  # checkout of oasdiff/oasdiff-action; its images are built as oasdiff-breaking and oasdiff-changelog
shutil.rmtree(wd, ignore_errors=True)
ws = wd + '/ws'
for d in ('changed/api', 'base/api'): os.makedirs(ws + '/' + d)
shutil.copy(old, ws + '/base/api/swagger.yml'); shutil.copy(new, ws + '/changed/api/swagger.yml')
for f in extra.pop('files', '').split(','):
    if f: src, dst = f.split('>'); os.makedirs(os.path.dirname(ws + '/' + dst), exist_ok=True); shutil.copy(src, ws + '/' + dst)
job = next(iter(yaml.safe_load(open(wf))['jobs'].values()))
outputs, result, log = {}, 'success', open(wd + '/log.txt', 'w')
def parse(path):
    r, lines, i = {}, open(path).read().split('\n'), 0
    while i < len(lines):
        m = re.match(r'^([\w-]+)<<(.+)$', lines[i])
        if m:
            j = lines.index(m[2], i + 1); r[m[1]] = '\n'.join(lines[i+1:j]); i = j
        elif '=' in lines[i]: k, v = lines[i].split('=', 1); r[k] = v
        i += 1
    return r
for n, st in enumerate(job['steps']):
    uses = st.get('uses', '')
    if uses.startswith('actions/checkout@'): continue
    if result != 'success': print(f"SKIPPED | {st['name']}"); continue
    for f in ('out', 'summary'): open(f'{wd}/{f}{n}', 'w').close(); os.chmod(f'{wd}/{f}{n}', 0o666)
    base = ['docker', 'run', '--rm', '--network', 'none', '-v', ws + ':/github/workspace', '-w', '/github/workspace', '-v', f'{wd}:/wd']
    if uses:
        m = re.match(r'oasdiff/oasdiff-action/(\w+)@main$', uses); meta = yaml.safe_load(open(f'{ACT}/{m[1]}/action.yml'))
        inp = {k: str(v.get('default') or '') for k, v in meta['inputs'].items()}
        unknown = [k for k in st['with'] if k not in inp]
        if unknown: log.write(f'WARNING Unexpected input(s) {unknown}\n')
        inp.update({k: (str(v).lower() if isinstance(v, bool) else str(v)) for k, v in st['with'].items()})
        inp.update({'review': 'false', 'github-token': ''})          # nothing is uploaded or posted
        if m[1] == 'breaking': inp.update(extra)
        env = {'INPUT_' + k.upper(): v for k, v in inp.items()}
        env.update({k: str(v) for k, v in meta['runs']['env'].items()})
        env.update(OASDIFF_INTERNAL='1', GITHUB_ACTIONS='true', GITHUB_WORKSPACE='/github/workspace', GITHUB_REF='refs/pull/1/merge',
                   GITHUB_REPOSITORY='example/example', GITHUB_OUTPUT=f'/wd/out{n}', GITHUB_STEP_SUMMARY=f'/wd/summary{n}')
        cmd = base + [x for k, v in env.items() for x in ('-e', f'{k}={v}')] + ['oasdiff-' + m[1]]
    else:
        text = re.sub(r'\$\{\{\s*steps\.(\w+)\.outputs\.(\w+)\s*\}\}', lambda m: outputs.get(m[1], {}).get(m[2], ''), st['run'])
        open(f'{wd}/script{n}.sh', 'w').write(text)
        cmd = base + ['debian:trixie-slim', 'bash', '-e', f'/wd/script{n}.sh']
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    log.write(f"### {st['name']}\n{p.stdout}\n### exit {p.returncode}\n")
    if uses: outputs[st['id']] = parse(f'{wd}/out{n}')
    print(f"exit {p.returncode}  | {st['name']}")
    if p.returncode: result = 'failure'
print('JOB', result)
sys.exit(0 if result == 'success' else 1)
