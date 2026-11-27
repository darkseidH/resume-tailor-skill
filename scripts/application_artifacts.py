"""Allocate private company/role records, revisions, and reviewed PDF deliveries."""

import argparse
import hashlib
import json
import re
import shutil
import sys
from pathlib import Path, PureWindowsPath

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.check_evidence import check


def label(value: str) -> str:
    if not value.strip() or PureWindowsPath(value).drive or '..' in re.split(r'[/\\]', value):
        raise ValueError('Supply a company or role label, not a path')
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', value).strip().rstrip('. ')[:80].rstrip('. ')
    if not name or name == '.':
        raise ValueError('A nonempty company or role label is required')
    if re.fullmatch(r'CON|PRN|AUX|NUL|COM[1-9¹²³]|LPT[1-9¹²³]', name.split('.')[0], re.I):
        name = '_' + name
    return name


def contained(path: Path, root: Path) -> Path:
    path = path.absolute()
    if path.resolve() != path or not path.is_relative_to(root.resolve()):
        raise ValueError(f'Redirected path or destination outside output directory: {path}')
    return path


def fresh(parent: Path, name: str, separator: str = '-') -> Path:
    index = 1
    while True:
        target = contained(parent / (name if index == 1 else f'{name}{separator}{index}'), parent)
        try:
            target.mkdir()
            return target
        except FileExistsError:
            index += 1


def allocate(output: Path, company: str, role: str) -> Path:
    company_name, role_name = label(company), label(role)
    output = output.absolute()
    contained(output, output)
    output.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        folder = contained(output / (company_name if index == 1 else f'{company_name}-{index}'), output)
        try:
            folder.mkdir()
            break
        except FileExistsError:
            if folder.is_dir():
                records = [contained(p, output) for p in folder.glob('*/supporting/application.json')]
                if any(json.loads(p.read_text(encoding='utf-8')).get('company') == company.strip() for p in records):
                    break
            index += 1
    root = fresh(folder, role_name)
    supporting = root / 'supporting'
    supporting.mkdir()
    record = {'root': str(root), 'company': company.strip(), 'role': role.strip()}
    (supporting / 'application.json').write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding='utf-8')
    return root


def resume(root: Path) -> Path:
    root = root.absolute()
    contained(root, root)
    if (root / 'supporting').exists():
        contained(root / 'supporting', root)
        record_path = contained(root / 'supporting/application.json', root)
        if not record_path.is_file():
            raise ValueError('Missing supporting application record; recover the saved inputs before resuming')
        record = json.loads(record_path.read_text(encoding='utf-8'))
        if record.get('root') != str(root):
            raise ValueError('Application root differs from the recorded root')
    elif not (root / 'job.md').is_file():
        raise ValueError('Missing supporting state; recover the saved inputs before resuming')
    return root


def application_record(root: Path) -> tuple[Path, dict]:
    path = contained(root / 'supporting/application.json', root)
    try:
        return path, json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as error:
        raise ValueError(f'Unreadable application record: {error}') from error


def revision(root: Path, language: str) -> Path:
    if language not in {'en', 'fr'}:
        raise ValueError('Language must be en or fr')
    root = resume(root)
    if not (root / 'supporting').is_dir():
        raise ValueError('Legacy application: retain its existing revision layout')
    parent = contained(root / 'supporting/revisions', root)
    record_path, record = application_record(root)
    parent.mkdir(exist_ok=True)
    index = 1
    while True:
        target = contained(parent / f'{language}-v{index}', root)
        try:
            target.mkdir()
        except FileExistsError:
            index += 1
            continue
        languages = record.setdefault('languages', [])
        if language not in languages:
            languages.append(language)
            record_path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding='utf-8')
        return target


def reviewed_output(root: Path, rev: Path):
    pdf = contained(rev / 'render/cv.pdf', root)
    source = contained(rev / 'render/cv.yaml', root)
    review_path = contained(rev / 'review/review.json', root)
    record = json.loads(review_path.read_text(encoding='utf-8'))
    if not isinstance(record, dict) or any(record.get(key) != 'passed' for key in ('visual_review', 'text_review')):
        raise ValueError('Visual and extracted-text review must both pass')
    if record.get('text_extracted') is not True or type(record.get('pages')) is not int or record['pages'] < 1 or not isinstance(record.get('review_notes'), str) or not record['review_notes'].strip():
        raise ValueError('Record page count, extracted text, and actual review notes')
    pdf_bytes = pdf.read_bytes()
    if not pdf_bytes.startswith(b'%PDF-') or record.get('pdf') != str(pdf) or record.get('pdf_sha256') != hashlib.sha256(pdf_bytes).hexdigest() or record.get('yaml_sha256') != hashlib.sha256(source.read_bytes()).hexdigest():
        raise ValueError('Reviewed PDF or YAML is missing, mismatched, or changed; review again')
    artifacts = [rev / 'review/extracted.txt']
    artifacts.extend(rev / f'review/page-{index}.png' for index in range(1, record['pages'] + 1))
    if not contained(artifacts[0], root).read_text(encoding='utf-8').strip():
        raise ValueError('Missing extracted text')
    return pdf_bytes, source, {
        'pdf_sha256': record['pdf_sha256'],
        'yaml_sha256': record['yaml_sha256'],
        'artifacts': {path.name: digest(contained(path, root)) for path in artifacts},
    }


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def factual_inputs(root: Path, rev: Path, source: Path) -> dict:
    ledger = contained(rev / 'evidence.json', root)
    raw = ledger.read_bytes()
    data = json.loads(raw)
    errors = check(source, ledger)
    if errors:
        raise ValueError('Evidence check failed: ' + '; '.join(errors))
    snapshots = {}
    for fact_ids in data['claims'].values():
        for fact_id in fact_ids:
            name = data['sources'][data['facts'][fact_id]['source']]
            path = contained(rev / name, rev)
            key = path.relative_to(rev).as_posix()
            if key not in snapshots:
                snapshots[key] = digest(path)
    if raw != ledger.read_bytes():
        raise ValueError('Evidence changed during validation')
    return {'ledger_sha256': hashlib.sha256(raw).hexdigest(), 'snapshots': snapshots}


def factual_review(root: Path, rev: Path, notes: str | None = None, *, inputs: Path | None = None) -> Path:
    root = resume(root)
    rev = contained(rev, root / 'supporting/revisions')
    parent = contained(rev / 'review', root)
    _, source, output = reviewed_output(root, rev)
    current = {'output': output, 'evidence': factual_inputs(root, rev, source)}
    if notes is None:
        attempt = fresh(parent, 'factual-review')
        path = attempt / 'inputs.json'
        path.write_text(json.dumps(current, indent=2), encoding='utf-8')
        return path
    if not notes.strip():
        raise ValueError('Record factual review notes before approving')
    attempt = latest_factual_review(parent)
    expected = contained(attempt / 'inputs.json', parent)
    if inputs is None or contained(inputs, parent) != expected:
        raise ValueError('Supply the inputs.json path from the current factual review')
    previous = json.loads(expected.read_text(encoding='utf-8'))
    if current != previous:
        raise ValueError('Factual review inputs changed; start a fresh review')
    approval = contained(attempt / 'approval.json', parent)
    with approval.open('x', encoding='utf-8') as file:
        json.dump({**current, 'notes': notes}, file, indent=2)
    return approval


def latest_factual_review(parent: Path) -> Path:
    attempts = [
        path for path in parent.glob('factual-review*')
        if re.fullmatch(r'factual-review(?:-[1-9][0-9]*)?', path.name)
    ]
    if not attempts:
        raise ValueError('Start and complete factual review before publication')
    return contained(max(attempts, key=lambda p: int(p.name.removeprefix('factual-review-')) if p.name != 'factual-review' else 1), parent)


def publish(root: Path, rev: Path, language: str, user_signoff: str) -> Path:
    if not isinstance(user_signoff, str) or not user_signoff.strip():
        raise ValueError('Record the user approval of the final CV before publication')
    root = resume(root)
    rev = contained(rev, root / 'supporting/revisions')
    if language not in {'en', 'fr'} or not re.fullmatch(f'{language}-v[1-9][0-9]*', rev.name):
        raise ValueError('Choose the matching en or fr revision')
    pdf = contained(rev / 'render/cv.pdf', root)
    pdf_bytes, source, output = reviewed_output(root, rev)
    evidence = factual_inputs(root, rev, source)
    parent = contained(rev / 'review', root)
    attempt = latest_factual_review(parent)
    path = contained(attempt / 'approval.json', parent)
    if not path.is_file():
        raise ValueError('Complete factual review before publication')
    approval = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(approval, dict) or not str(approval.get('notes', '')).strip():
        raise ValueError('Missing factual approval notes')
    if approval.get('output') != output or approval.get('evidence') != evidence:
        raise ValueError('Factual review inputs changed; start a fresh review')
    yaml_bytes = source.read_bytes()
    if hashlib.sha256(yaml_bytes).hexdigest() != output['yaml_sha256']:
        raise ValueError('Reviewed YAML changed during delivery; review again')
    candidate = yaml.safe_load(yaml_bytes)['cv'].get('name')
    _, application = application_record(root)
    company = application.get('company')
    if {'en', 'fr'} <= set(application.get('languages', [])):
        other = 'fr' if language == 'en' else 'en'
        verification = contained(root / 'supporting/verification.md', root)
        text = verification.read_text(encoding='utf-8') if verification.is_file() else ''
        if not re.search(rf'\b{rev.name}\b', text) or not re.search(rf'\b{other}-v[1-9][0-9]*\b', text):
            raise ValueError(f'Record the en/fr comparison naming {rev.name} and the {other} revision in supporting/verification.md')
    if not isinstance(candidate, str) or not isinstance(company, str):
        raise ValueError('Publication requires a candidate name and recorded company')
    candidate_name = '_'.join(label(candidate).split())
    company_name = '_'.join(label(company).split())
    language_name = {'en': 'English', 'fr': 'French'}[language]
    stem = f'{candidate_name}_{company_name}_{language_name}'
    index = 1
    while True:
        name = stem + ('' if index == 1 else f'-v{index}') + '.pdf'
        target = contained(root / name, root)
        try:
            destination = target.open('xb')
        except FileExistsError:
            index += 1
            continue
        try:
            with destination, pdf.open('rb') as original:
                shutil.copyfileobj(original, destination)
            if target.read_bytes() != pdf_bytes:
                raise ValueError('PDF changed during delivery; review again')
            # One sign-off file per published PDF; 'x' never overwrites an earlier note.
            signoff = {'published': target.name, 'note': user_signoff.strip()}
            with contained(parent / f'user-approval-{target.stem}.json', parent).open('x', encoding='utf-8') as record:
                json.dump(signoff, record, indent=2, ensure_ascii=False)
        except BaseException:
            target.unlink()
            raise
        return target


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    new = commands.add_parser('allocate')
    new.add_argument('output', type=Path)
    new.add_argument('company')
    new.add_argument('role')
    continuing = commands.add_parser('resume')
    continuing.add_argument('root', type=Path)
    rev = commands.add_parser('revision')
    rev.add_argument('root', type=Path)
    rev.add_argument('language', choices=('en', 'fr'))
    fact = commands.add_parser('factual-review')
    fact.add_argument('root', type=Path)
    fact.add_argument('revision', type=Path)
    fact.add_argument('--approve', metavar='NOTES')
    fact.add_argument('--inputs', type=Path)
    final = commands.add_parser('publish')
    final.add_argument('root', type=Path)
    final.add_argument('revision', type=Path)
    final.add_argument('language', choices=('en', 'fr'))
    final.add_argument('--user-approved', required=True, metavar='NOTE', help="User's explicit approval of the final CV")
    args = parser.parse_args()
    try:
        if args.command == 'allocate':
            print(allocate(args.output, args.company, args.role))
        elif args.command == 'resume':
            print(resume(args.root))
        elif args.command == 'revision':
            print(revision(args.root, args.language))
        elif args.command == 'factual-review':
            print(factual_review(args.root, args.revision, args.approve, inputs=args.inputs))
        else:
            print(publish(args.root, args.revision, args.language, args.user_approved))
    except (OSError, ValueError) as error:
        parser.exit(1, f'Artifact storage failed: {error}\n')


if __name__ == '__main__':
    main()
