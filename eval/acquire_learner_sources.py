"""Fetch immutable learner/educational snapshots; never execute downloaded code."""
import hashlib,io,json,tarfile,urllib.request
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]/'eval/learner_numeric_corpus'
REPOS=('TheAdnan-1/Numerical-Methods-Lab-GroupProject','anupamsaikia/nmcp','TheAlgorithms/C-Plus-Plus','twomathematicians-code/ccp_numerical_methods','chrundle/gram-schmidt')
def fetch(url):
    request=urllib.request.Request(url,headers={'User-Agent':'ISAC-source-research/1','Accept':'application/vnd.github+json'})
    with urllib.request.urlopen(request,timeout=45) as response:data=response.read(32*1024*1024+1)
    if len(data)>32*1024*1024:raise ValueError('download too large')
    return data
def main():
    ROOT.mkdir(exist_ok=True);archives=ROOT/'archives';archives.mkdir(exist_ok=True)
    record=ROOT/'snapshots.json';snapshots=json.loads(record.read_text())['snapshots'] if record.exists() else []
    for repo in REPOS:
        if any(s['repo']==repo for s in snapshots):continue
        owner,name=repo.split('/');meta=json.loads(fetch('https://api.github.com/repos/'+repo))
        commit=json.loads(fetch('https://api.github.com/repos/'+repo+'/commits/'+meta['default_branch']))['sha']
        data=fetch('https://codeload.github.com/'+repo+'/tar.gz/'+commit)
        archive=archives/(owner+'--'+name+'.tar.gz');archive.write_bytes(data)
        dest=ROOT/'upstream'/owner/name;dest.mkdir(parents=True,exist_ok=True);files=[]
        with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as tar:
            for member in tar.getmembers():
                if not member.isfile():continue
                rel=member.name.split('/',1)[-1]
                # Keep source, headers, sample data and provenance, not binaries.
                if Path(rel).suffix.lower() not in ('.c','.cpp','.h','.hpp','.txt','.md','.csv','.dat') and not Path(rel).name.lower().startswith(('license','copying')):continue
                target=(dest/rel).resolve()
                if not target.is_relative_to(dest.resolve()):raise ValueError('archive path escapes snapshot')
                raw=tar.extractfile(member).read()
                if len(raw)>2*1024*1024:continue
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
                files.append({'path':target.relative_to(ROOT).as_posix(),'upstream_path':rel,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)})
        snapshots.append({'repo':repo,'commit':commit,'homepage':'https://github.com/'+repo,'archive_sha256':hashlib.sha256(data).hexdigest(),'files':files,'license':meta.get('license')})
        print(json.dumps({'repo':repo,'commit':commit,'files':len(files)}),flush=True)
    gist='fb9564b3757796599d55369f9543afa2'
    if any(s['repo']=='sorowar-cse/'+gist for s in snapshots):
        record.write_text(json.dumps({'snapshots':snapshots,'policy':'verbatim bytes; no source edits; no downloaded build scripts executed'},indent=2),encoding='utf-8');return
    obj=json.loads(fetch('https://api.github.com/gists/'+gist));files=[]
    for name,entry in obj['files'].items():
        if not name.endswith(('.cpp','.c')):continue
        raw=fetch(entry['raw_url']);target=ROOT/'upstream'/'sorowar-cse'/gist/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(raw)
        files.append({'path':target.relative_to(ROOT).as_posix(),'upstream_path':name,'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)})
    snapshots.append({'repo':'sorowar-cse/'+gist,'commit':obj['history'][0]['version'],'homepage':obj['html_url'],'files':files,'license':None})
    (ROOT/'snapshots.json').write_text(json.dumps({'snapshots':snapshots,'policy':'verbatim bytes; no source edits; no downloaded build scripts executed'},indent=2),encoding='utf-8')
if __name__=='__main__':main()
