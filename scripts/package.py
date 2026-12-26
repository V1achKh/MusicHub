"""Build a source ZIP. Optionally add an explicitly supplied verified debug APK."""
from pathlib import Path
import argparse, hashlib, os, zipfile
ROOT=Path(__file__).resolve().parents[1]
ROOT_FILES={'.dockerignore','.env.example','.gitignore','.gitattributes','README.md','LICENSE','THIRD_PARTY.md','DATA_SOURCES.md','Dockerfile','compose.yaml','compose.acquisition.yaml'}
DIRS={'hub','imports','ingest','providers','ml','bench','web','android','docs','tests','scripts'}
SKIP={'__pycache__','.git','.gradle','.idea','.kotlin','build','target','node_modules','.venv','secrets','state','data','demo-data','managed'}
EXT={'.md','.py','.kt','.kts','.xml','.js','.css','.html','.json','.csv','.gz','.go','.rs','.c','.h','.sql','.properties','.bat','.yaml','.txt'}
SPECIAL={'Dockerfile','LICENSE','NOTICE','gradlew','.gitignore','.dockerignore','.env.example'}
WRAPPER='android/gradle/wrapper/gradle-wrapper.jar'
WRAPPER_SHA='498495120a03b9a6ab5d155f5de3c8f0d986a449153702fb80fc80e134484f17'
def digest(path):
    with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('output',type=Path);ap.add_argument('--apk',type=Path);args=ap.parse_args()
    output=args.output.resolve();output.parent.mkdir(parents=True,exist_ok=True)
    candidates=[ROOT/name for name in ROOT_FILES]
    for name in DIRS:
        directory=ROOT/name
        if directory.resolve()!=directory:continue
        for base,dirs,names in os.walk(directory):
            parent=Path(base)
            dirs[:]=[d for d in dirs if d not in SKIP and (parent/d).resolve()==parent/d]
            candidates.extend(parent/n for n in names)
    files=[]
    for path in sorted(candidates):
        if not path.is_file() or path.resolve()!=path:continue
        rel=path.relative_to(ROOT);parts=rel.parts
        if len(parts)>1:
            if path.name in ('local.properties','approved-assets.json','.env'):continue
            if rel.as_posix()==WRAPPER:
                if digest(path)!=WRAPPER_SHA:raise SystemExit('Gradle wrapper differs from reviewed hash; verify before distributing')
            elif path.suffix not in EXT and path.name not in SPECIAL:continue
        files.append(path)
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=7) as z:
        for path in files:
            relative=path.relative_to(ROOT).as_posix()
            member='MusicHub/'+relative
            if relative=='android/gradlew':
                info=zipfile.ZipInfo.from_file(path,member)
                info.create_system=3
                info.external_attr=0o100755<<16
                z.writestr(info,path.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=7)
            else:z.write(path,member)
        if args.apk:
            p=args.apk.resolve();sha=digest(p)
            if not p.is_file() or p.suffix!='.apk':raise SystemExit('Expected APK file')
            z.write(p,'MusicHub/dist/MusicHub-debug.apk');z.writestr('MusicHub/dist/SHA256SUMS.txt',sha+'  MusicHub-debug.apk\n');z.writestr('MusicHub/dist/README.md','Этот debug APK для тестирования собственного сервера MusicHub. Не релиз для магазина. Контрольная сумма — SHA256SUMS.txt. Инструкция — android/README.md, отчёт — docs/android-verification.md.\n')
    with zipfile.ZipFile(output) as z:
        if z.testzip() is not None:raise SystemExit('Corrupted ZIP')
        print(f'{len(z.infolist())} files, {output.stat().st_size} bytes, SHA-256 {digest(output)}')
if __name__=='__main__':main()
