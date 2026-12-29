"""Acquire an immutable educational source pool; execute no downloaded scripts."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "eval/egunov_numeric_corpus"
REPOS = (
    "TheAlgorithms/C", "fazrigading/NumericalMethods",
    "DilipKumarGangwar/Numerical-Methods-CBNST", "jishanshaikh4/lib-math",
    "phyulwin/numerical-methods", "MaryiaBabinskaya/Numerical_methods-UJ",
    "Sakib-008/Numerical-Lab-Project", "Smipe-a/Student-Works", "baranwalayush/NumLA",
)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent":"ISAC-source-research/2","Accept":"application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=45) as response:
        raw = response.read(32*1024*1024+1)
    if len(raw)>32*1024*1024:
        raise ValueError("archive size limit")
    return raw


def main():
    p=argparse.ArgumentParser(); p.add_argument("--repo",action="append"); args=p.parse_args()
    DATA.mkdir(exist_ok=True)
    index=DATA/"pool.json"
    pool=json.loads(index.read_text()) if index.exists() else {"snapshots":[],"failures":[]}
    # Existing sources remain at their original immutable locations. They are
    # labelled previously seen; they cannot become an independent holdout.
    old=json.loads((ROOT/"eval/learner_numeric_corpus/snapshots.json").read_text())
    for snap in old["snapshots"]:
        if any(s["repo"]==snap["repo"] for s in pool["snapshots"]): continue
        files=[{**f,"path":(Path("eval/learner_numeric_corpus")/f["path"]).as_posix()} for f in snap["files"]]
        pool["snapshots"].append({**snap,"files":files,"previously_seen":True})
    for repo in args.repo or REPOS:
        if any(s["repo"]==repo for s in pool["snapshots"]): continue
        try:
            meta=json.loads(fetch("https://api.github.com/repos/"+repo))
            commit=json.loads(fetch("https://api.github.com/repos/"+repo+"/commits/"+meta["default_branch"]))["sha"]
            raw=fetch("https://codeload.github.com/"+repo+"/tar.gz/"+commit)
            base=DATA/"upstream"/repo
            base.mkdir(parents=True,exist_ok=True)
            files=[]
            with tarfile.open(fileobj=io.BytesIO(raw),mode="r:gz") as tar:
                for member in tar.getmembers():
                    if not member.isfile() or member.size>2*1024*1024: continue
                    rel=member.name.split("/",1)[-1]
                    if Path(rel).suffix.lower() not in (".c",".cpp",".cc",".cxx",".h",".hpp",".hh",".inc",".inl",".txt",".md",".csv",".dat") and not Path(rel).name.lower().startswith(("license","copying")):continue
                    dest=(base/rel).resolve()
                    if not dest.is_relative_to(base.resolve()): raise ValueError("unsafe archive path")
                    data=tar.extractfile(member).read()
                    dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
                    files.append({"path":dest.relative_to(ROOT).as_posix(),"upstream_path":rel,"sha256":hashlib.sha256(data).hexdigest(),"bytes":len(data)})
            pool["snapshots"].append({"repo":repo,"commit":commit,"homepage":meta["html_url"],"description":meta.get("description"),
                                      "archive_sha256":hashlib.sha256(raw).hexdigest(),"files":files,"license":meta.get("license"),"previously_seen":False})
            print(json.dumps({"repo":repo,"files":len(files),"commit":commit}),flush=True)
        except Exception as exc:
            pool["failures"].append({"repo":repo,"reason":str(exc)})
            print(json.dumps({"repo":repo,"acquisition_error":str(exc)}),flush=True)
        pool["policy"]="verbatim originals; no downloaded scripts executed; no optimization-outcome screening"
        index.write_text(json.dumps(pool,indent=2),encoding="utf-8")
    index.write_text(json.dumps(pool,indent=2),encoding="utf-8")


if __name__=="__main__":main()
