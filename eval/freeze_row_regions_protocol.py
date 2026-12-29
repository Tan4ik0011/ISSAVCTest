"""Freeze new rules, preserving the original 50 sources/scopes/correctness cases."""
import argparse,hashlib,json,shutil
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
def sha(raw):return hashlib.sha256(raw).hexdigest()

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--version',type=int,default=5);args=parser.parse_args();version=args.version
    previous=ROOT/'eval/egunov_numeric_corpus/frozen-50.json'
    destination=previous.with_name(f'frozen-50-row-regions-v{version}.json')
    if destination.exists():raise ValueError('protocol already frozen; do not overwrite measured rules')
    manifest=json.loads(previous.read_text())
    rules={p.relative_to(ROOT).as_posix():sha(p.read_bytes()) for p in sorted((ROOT/'Backend').rglob('*.py'))}
    snapshot=previous.parent/f'row-regions-v{version}-rule'
    if snapshot.exists():raise ValueError('rule snapshot already exists')
    for name in rules:
        target=snapshot/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(ROOT/name,target)
    manifest.update(protocol_version=version,previous_manifest_sha256=sha(previous.read_bytes()),
        previous_rule_files=manifest['rule_files'],rule_files=rules,
        sources_scopes_and_correctness_cases_unchanged=True,replacement_sources_after_evaluation=0,
        rule_snapshot=snapshot.relative_to(ROOT).as_posix(),
        post_evaluation_revisions=[
            'Prioritize N1/N4/MVV over compiler hints when a complete typed row region is proved in a real translation unit.',
            'Preserve surrounding functions, namespace, checks, calls, preparation and return; capture automatic scalar/pointer values at region entry.',
            'Support literal bounds and coupled square geometry in extracted regions; retain legacy standalone contracts.',
            'Release requires a proved distinct-element working set >=4 LLC on independent owned inputs; standalone programs/opaque containers without such a proof keep original.',
            'Compare every streaming bank natively between complete functions, all argument storage and return, errno and FP flags, GCC/Clang optimized/sanitizer/forced original.',
            'Only measured row geometry and coefficient use SIMD; other geometries retain the exact original region.',
            '31 alternating paired samples, pinned CPU, timed batch >=2ms, robust CV<=0.10 and CI lower>1 in both compilers; independent confirmation.'
            ,'Local arithmetic helpers supported; opaque/stateful callees require a separate streaming observer and keep original.'
            ,'Streaming ownership requires unchanged public pointer roots; const pointers/records do not prove deep global state immutable.'
            ,'Use the real compilation working directory and relative includes; canonical float/double typedefs supported, including volatile rejection.'
            ,'Separate read-only dot phase: complete zero-seed/dot/return functions over std::array<float/double,N>, with standard system-header accessor proof, can use N1/N4/MVV.'
            ,'Dot streaming uses independent fixed-array owners, counts only referenced elements, permits up to 1048576 inputs within 512MiB allocation budget, and consumes every scalar return inside timing.'
            ,'For multiple kernels, generate measured candidates only for the region owning the selected streaming profile and instrument that region; other kernels remain original.'
            ,'Typed leaf phases: N1/N4 over independent scalar reductions, moments/variance, diagonal exclusions, exact-address gathers and alias-versioned contiguous writes; retain outer order and scalar coefficient sites.'
            ,'Leading-vector phase candidates pack independent contiguous input views to the primary view alignment at each loop entry; allocation, preparation and release remain inside the whole operation.'
            ,'Bundle nonoverlapping eligible phase regions per N1/N4/MVV variant, qualify complete frozen scopes in C99/C++17, and report actual fast-path activity separately from fallback-only correctness.'
            ,'Fixed-array straightline phase functions can stream distinct owned inputs >=4 LLC within the existing memory budget; every bank is compared including modified arrays and FP environment before timing.'
            ,'FP32 phase reductions vectorize term calculation and retain the original scalar addition/subtraction order; N4 unrolls four product blocks without changing the FP32 sum chain.'
            ,'Standalone programs retain the scalar reduction chain in FP64 too, so decimal console rounding and subsequent scalar coefficients remain stable; callable FP64 reductions may use validated SIMD partial sums.'
            ,'Count actual vector-block entries rather than only entry into a guarded loop; diagonal-excluded blocks and scalar tails are not counted as SIMD application.'
        ],control_sources_excluded=['examples/e50_general_row_region.cpp','examples/e51_phase_moments.cpp'])
    destination.write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps({'manifest':str(destination),'sources':len(manifest['records']),'rules':len(rules),'replacement_sources':0}))

if __name__=='__main__':main()
