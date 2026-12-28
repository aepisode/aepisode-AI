import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { tmpdir } from 'node:os';
import { mkdirSync, mkdtempSync, rmSync, lstatSync, readFileSync, readlinkSync, realpathSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const home = fileURLToPath(new URL('.', import.meta.url));
const names = ['be', 'ios', 'android'];
const skill = 'skills/aepisode-context/SKILL.md';
const sources = [skill, 'scripts/ai-context.mjs', 'scripts/ai-context.test.mjs'];
const text = data => data.toString('utf8').replaceAll('\r\n', '\n');
function json(name) {
  try { return JSON.parse(readFileSync(regular(home, name), 'utf8')); }
  catch { throw Error(name + ': 파일 경로와 JSON 형식을 확인하세요.'); }
}

const record = value => value && typeof value === 'object' && !Array.isArray(value);

export function settings(targets, paths, manifest, selected) {
  const expected = { be: 'BE', ios: 'iOS', android: 'ANDROID' };
  if (!record(targets) || Object.keys(targets).length !== names.length) throw Error('targets.json: be, ios, android 필수');
  for (const name of names) {
    const t = targets[name];
    if (!record(t) || t.repository !== 'aepisode/aepisode-' + expected[name] ||
        t.baseBranch !== (name === 'ios' ? 'main' : 'develop') ||
        t.claudeMode !== (name === 'ios' ? 'symlink' : 'copy')) {
      throw Error('targets.json: ' + name + ' 레포, 기본 브랜치 또는 링크 방식 오류');
    }
  }
  const versions = manifest?.versions;
  if (!Array.isArray(versions) || !versions.length || new Set(versions).size !== versions.length ||
      !versions.every(v => typeof v === 'string' && /^[a-f0-9]{64}$/.test(v))) {
    throw Error('manifest.json: 중복 없는 SHA-256 소문자 배열 필요');
  }
  if (!record(paths) || Object.keys(paths).some(n => !names.includes(n))) throw Error('paths.local.json: 대상 이름 오류');
  const roots = new Set();
  for (const name of selected) {
    const path = paths[name];
    if (typeof path !== 'string' || !isAbsolute(path)) throw Error(name + ': 로컬 절대 경로 필요');
    const root = realpathSync(path);
    const key = process.platform === 'win32' ? root.toLowerCase() : root;
    if (roots.has(key)) throw Error('paths.local.json: 중복 경로 ' + name);
    roots.add(key);
  }
  return new Set(versions);
}

export function testEnv(env) {
  const allowed = ['PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP', 'TMPDIR', 'LANG', 'LC_ALL'];
  return Object.fromEntries(Object.entries(env).filter(([key]) => allowed.includes(key.toUpperCase())));
}
const fingerprint = files => createHash('sha256').update(JSON.stringify(files.map(text))).digest('hex');

function git(root, ...args) {
  return execFileSync('git', ['--no-optional-locks', '-c', 'core.fsmonitor=false', ...args], {
    cwd: root, env: testEnv(process.env), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']
  }).trim();
}

// Only existing regular files in a trusted checkout. Never traverse a link or junction.
function regular(root, relative) {
  let path = root;
  for (const part of relative.split('/')) {
    path = join(path, part);
    if (lstatSync(path).isSymbolicLink()) throw Error('링크 경로 거부: ' + relative);
  }
  const stat = lstatSync(path);
  if (!stat.isFile() || stat.nlink !== 1) throw Error('일반 단일 파일 필요: ' + relative);
  return path;
}

function verifyLink(root) {
  const dir = lstatSync(join(root, '.claude'));
  if (!dir.isDirectory() || dir.isSymbolicLink()) throw Error('잘못된 .claude 경로');
  const file = join(root, '.claude/skills');
  const stat = lstatSync(file);
  const dest = stat.isSymbolicLink() ? readlinkSync(file)
    : stat.isFile() && git(root, 'config', '--bool', 'core.symlinks') === 'false'
      ? readFileSync(file, 'utf8') : '';
  if (dest.replaceAll('\\', '/') !== '../.agents/skills' ||
      !git(root, 'ls-files', '-s', '--', '.claude/skills').startsWith('120000 ')) {
    throw Error('iOS Skill 링크 확인 필요');
  }
}

export function checkoutGuard(root) {
  const branch = git(root, 'branch', '--show-current');
  const head = git(root, 'rev-parse', 'HEAD');
  return {
    branch,
    verify() {
      if (git(root, 'branch', '--show-current') !== branch || git(root, 'rev-parse', 'HEAD') !== head) {
        throw Error('검사 후 브랜치 또는 HEAD 변경: ' + root);
      }
    }
  };
}

function plan(name, path, config, source, known, apply) {
  const root = realpathSync(path);
  const guard = checkoutGuard(root);
  const { branch } = guard;
  const remote = git(root, 'remote', 'get-url', 'origin')
    .replace(/^(https:\/\/github\.com\/|git@github\.com:|ssh:\/\/git@github\.com\/)/i, '')
    .replace(/\.git$/i, '');
  if (realpathSync(git(root, 'rev-parse', '--show-toplevel')) !== root ||
      remote !== config.repository || !['symlink', 'copy'].includes(config.claudeMode)) {
    throw Error('레포 루트, origin 또는 대상 설정 불일치');
  }
  const link = config.claudeMode === 'symlink';
  if (link) verifyLink(root);
  const paths = ['.agents/' + skill, ...sources.slice(1)];
  if (!link) paths.push('.claude/' + skill);
  const entries = paths.map((relative, index) => {
    const file = regular(root, relative);
    const before = readFileSync(file);
    const after = source[index === 3 ? 0 : index];
    return { root, guard, relative, file, before, after, changed: text(before) !== text(after) };
  });
  const changes = entries.filter(e => e.changed);
  const dirty = git(root, 'status', '--porcelain', '--', ...paths, ...(link ? ['.claude/skills'] : []));
  const id = fingerprint(entries.slice(0, 3).map(e => e.before));
  console.log('[' + name + '] ' + (branch || 'detached'));
  for (const e of entries) console.log(e.changed ? 'UPDATE' : 'SAME  ', e.relative);
  if (link) console.log('LINK   .claude/skills');
  if (dirty && changes.length) throw Error('CONFLICT 대상 파일의 미커밋 변경을 확인하세요.');
  if (!link && text(entries[0].before) !== text(entries[3].before)) {
    throw Error('CONFLICT Codex와 Claude Skill이 다릅니다.');
  }
  if (changes.length && !known.has(id)) throw Error('CONFLICT 미등록 버전입니다. 파트별 변경을 먼저 검토하세요.');
  if (apply && changes.length && (!branch || ['main', 'develop', config.baseBranch].includes(branch))) {
    throw Error('작업 브랜치에서만 적용 가능');
  }
  return { changes, recheck() {
    if (!changes.length) return;
    guard.verify();
    if (link) verifyLink(root);
    if (git(root, 'status', '--porcelain', '--', ...paths, ...(link ? ['.claude/skills'] : []))) {
      throw Error(name + ': 검사 후 Git 상태 변경');
    }
    for (const e of entries) {
      if (!readFileSync(regular(root, e.relative)).equals(e.before)) throw Error('검사 후 변경: ' + e.file);
    }
  } };
}

export function applyChanges(changes, write = writeFileSync) {
  const touched = [];
  try {
    for (const e of changes) {
      e.guard?.verify();
      if (e.guard && git(e.root, 'status', '--porcelain', '--', e.relative)) throw Error('검사 후 Git 상태 변경: ' + e.file);
      if (!readFileSync(regular(e.root, e.relative)).equals(e.before)) throw Error('검사 후 변경: ' + e.relative);
      touched.push(e);
      write(e.file, e.after);
      if (!readFileSync(e.file).equals(e.after)) throw Error('쓰기 검증 실패');
    }
  } catch (error) {
    const failures = [];
    for (const e of touched.reverse()) {
      try {
        e.guard?.verify();
        const file = regular(e.root, e.relative);
        const current = readFileSync(file);
        if (current.equals(e.before)) continue;
        if (!current.equals(e.after)) {
          failures.push(e.file);
          continue;
        }
        writeFileSync(file, e.before);
      }
      catch { failures.push(e.file); }
    }
    if (failures.length) throw Error(error.message + ' / 외부 변경 또는 복구 실패, 수동 복구 필요: ' + failures.join(', '));
    throw error;
  }
}

// Exercise the exact bytes scheduled for distribution without executing target code.
export function validate(source = sources.map(file => readFileSync(regular(home, file)))) {
  const dir = mkdtempSync(join(tmpdir(), 'aepisode-lookup-'));
  try {
    const paths = ['.agents/' + skill, ...sources.slice(1), '.claude/' + skill];
    for (const [i, relative] of paths.entries()) {
      const file = join(dir, relative);
      mkdirSync(dirname(file), { recursive: true });
      writeFileSync(file, source[i === 3 ? 0 : i]);
    }
    const env = testEnv(process.env);
    const result = execFileSync(process.execPath, ['--test', '--test-reporter=tap', sources[2]],
      { cwd: dir, encoding: 'utf8', env });
    if (!/^# pass [1-9]\d*\s*$/m.test(result) || !/^# skipped 0\s*$/m.test(result)) {
      throw Error('원본 테스트 실행 누락');
    }
    return result.match(/^# pass \d+/m)[0];
  } finally {
    rmSync(dir, { recursive: true, force: true });
  }
}

function main(args) {
  const target = args.indexOf('--target');
  const selected = target < 0 ? names : [args.splice(target, 2)[1]];
  const mode = args[0] ?? '--dry-run';
  if (!selected.every(n => names.includes(n)) || args.length > 1 ||
      !['--check', '--dry-run', '--apply', '--fingerprint'].includes(mode)) {
    throw Error('Usage: node context/sync-context.mjs [--check|--dry-run|--apply|--fingerprint] [--target be|ios|android]');
  }
  const source = sources.map(file => readFileSync(regular(home, file)));
  if (mode === '--fingerprint') return console.log(fingerprint(source));
  const targets = json('targets.json');
  const paths = json('paths.local.json');
  const known = settings(targets, paths, json('manifest.json'), selected);
  const plans = [];
  const errors = [];
  for (const name of selected) {
    try { plans.push(plan(name, paths[name], targets[name], source, known, mode === '--apply')); }
    catch (error) { errors.push(name + ': ' + error.message); }
  }
  if (errors.length) throw Error(errors.join('\n'));
  const changes = plans.flatMap(p => p.changes);
  if (mode === '--apply' && changes.length) {
    if (!known.has(fingerprint(source))) throw Error('검증 후 원본 버전을 manifest.json에 등록하세요.');
    console.log(validate(source));
    for (const p of plans) p.recheck();
    applyChanges(changes);
  }
  console.log(mode, changes.length, 'changes', mode === '--apply' ? '(적용 완료)' : '(읽기 전용)');
  if (mode === '--check' && changes.length) process.exitCode = 1;
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { main(process.argv.slice(2)); }
  catch (error) { console.error(error.message); process.exitCode = 2; }
}
