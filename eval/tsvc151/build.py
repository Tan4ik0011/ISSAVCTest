"""Inventory every upstream time_function entry and adapt one driver repetition.

Only interface adaptation: bind arrays, replace LEN_1D, retain statement order,
make C void-pointer conversions explicit in C++, preserve immutable helpers.
No optimization or candidate generation occurs here.
"""
from __future__ import annotations
import hashlib
import json
import re
from collections import Counter
from pathlib import Path
import clang.cindex as c
from Backend.analyzer import setup_clang
from Backend.ast.extractor import LoopIRExtractor

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).parent
SOURCE = ROOT / 'work/tsvc2-source/src/tsvc.c'

def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')

def build():
    raw = SOURCE.read_bytes()
    source_sha = hashlib.sha256(raw).hexdigest()
    # The complete hash is pinned in the prior untouched compiler inventory.
    old = json.loads((ROOT/'work/tsvc-confidence-20261010/original-compiler-reports.json').read_text(encoding='utf-8'))
    assert source_sha == old['source_sha256']
    setup_clang()
    tu = c.Index.create().parse(str(SOURCE), args=LoopIRExtractor(SOURCE)._build_args())
    assert not [d for d in tu.diagnostics if d.severity >= c.Diagnostic.Error]
    functions = {n.spelling:n for n in tu.cursor.get_children() if n.kind == c.CursorKind.FUNCTION_DECL and n.is_definition()}
    def text(node):
        return raw[node.extent.start.offset:node.extent.end.offset].decode().replace('\r\n','\n')
    def uncomment(value):
        return re.sub(r'//[^\n]*|/\*.*?\*/', '', value, flags=re.S)
    def statement(node):
        value = uncomment(text(node)).strip()
        return value if value.endswith((';','}')) else value+';'
    main = text(functions['main'])
    entries = re.findall(r'time_function\(&([a-zA-Z0-9_]+),\s*(.*?)\);', main)
    assert len(entries) == len(set(n for n,_ in entries)) == 151
    helper_chunks=[]
    for name in ('test','f','s471s','s151s','s152s'):
        chunk=uncomment(text(functions[name]))
        chunk=re.sub(r'\[LEN_1D\]', '[]', chunk)
        chunk=re.sub(r'\bLEN_1D\b','tsvc_n',chunk)
        helper_chunks.append(chunk)
    helpers = '\n'.join(helper_chunks)
    prelude = '''// ISAC_TSVC_CONTEXT_V1: immutable environment; arrays are bound by the runner.
#include <cmath>
using real_t = float;
constexpr int LEN_2D = 256;
int tsvc_n;
real_t tsvc_observed_scalar;
real_t *a, *b, *c, *d, *e, *x;
real_t (*aa)[LEN_2D], (*bb)[LEN_2D], (*cc)[LEN_2D], (*tt)[LEN_2D];
real_t *flat_2d_array;
int *indx;
real_t * __restrict xx;
real_t *yy;
struct tsvc_halt { int code; };
void tsvc_exit(int code) { throw tsvc_halt{code}; }
''' + helpers + '\n'
    cases=[]
    for name,arg in entries:
        fn=functions[name]
        body=next(n for n in fn.get_children() if n.kind == c.CursorKind.COMPOUND_STMT)
        top=list(body.get_children())
        drivers=[n for n in top if n.kind == c.CursorKind.FOR_STMT and re.search(r'\bint\s+nl\b',text(n))]
        assert len(drivers)==1, name
        driver=drivers[0]
        children=list(list(driver.get_children())[-1].get_children())
        dummy=[n for n in children if n.kind == c.CursorKind.CALL_EXPR and n.spelling=='dummy']
        assert len(dummy)==1 and children[-1]==dummy[0], name
        prefix=[n for n in top if n.kind == c.CursorKind.DECL_STMT and n.extent.end.offset<=driver.extent.start.offset]
        # Retain assignments outside the driver (e.g. pointer alias bindings).
        prefix += [n for n in top if n.extent.end.offset<=driver.extent.start.offset
                   and n.kind not in {c.CursorKind.DECL_STMT,c.CursorKind.CALL_EXPR}]
        prefix.sort(key=lambda n:n.extent.start.offset)
        compute='\n'.join(statement(n) for n in prefix+children[:-1])
        compute=compute.replace('func_args->arg_info','arg_info')
        # Name anonymous C records so the required void* conversion is explicit.
        record_match=re.search(r'struct\s*\{([^}]+)\}\s*\*\s*(\w+)\s*=\s*arg_info\s*;',compute)
        record_type='tsvc_args_'+name if record_match else None
        case_prelude=prelude+(f'struct {record_type} {{ {record_match[1]} }};\n' if record_match else '')+'// ISAC_TSVC_KERNEL_BEGIN\n'
        if record_match:
            compute=compute[:record_match.start()]+f'{record_type}* {record_match[2]} = static_cast<{record_type}*>(arg_info);'+compute[record_match.end():]
        compute=re.sub(r'(int\s*\*\s*(?:__restrict__\s+)?\w+\s*=)\s*arg_info\s*;',r'\1 static_cast<int*>(arg_info);',compute)
        compute=re.sub(r'\bLEN_1D\b','n',compute)
        compute=re.sub(r'\bABS\s*\(','fabsf(',compute)
        compute=re.sub(r'\bexit\s*\(','tsvc_exit(',compute)
        scalar=uncomment(text(list(dummy[0].get_arguments())[-1])).strip()
        scalar=re.sub(r'\bLEN_1D\b','n',scalar)
        # dummy's scalar is an observation even when upstream returns a checksum.
        final_return=next(n for n in reversed(top) if n.kind==c.CursorKind.RETURN_STMT)
        return_expression=uncomment(text(list(final_return.get_children())[0])).strip()
        return_expression=re.sub(r'\bLEN_1D\b','n',return_expression)
        actual_return=scalar if 'calc_checksum' in return_expression else return_expression
        code=case_prelude+f'float {name}(int n, void* arg_info) {{\n{compute}\ntsvc_observed_scalar = {scalar};\nreturn {actual_return};\n}}\n'
        path=OUT/'sources'/f'{name}.cpp';path.parent.mkdir(parents=True,exist_ok=True);path.write_text(code,encoding='utf-8')
        original_loops=[v for stmt in children[:-1] for v in stmt.walk_preorder()
                        if v.kind in {c.CursorKind.FOR_STMT,c.CursorKind.WHILE_STMT,c.CursorKind.DO_STMT}]
        statuses={}
        for report in old['reports']:
            statuses[report['compiler']]=[]
            for loop in original_loops:
                hits=[r['kind'] for r in report['remarks'] if r['line']==loop.location.line]
                statuses[report['compiler']].append('vectorized' if 'vectorized' in hits else 'missed' if 'not_vectorized' in hits else 'unresolved')
        values=[s for ss in statuses.values() for s in ss]
        stratum=('no_computation_loop' if not values else 'missed_both' if all(s=='missed' for s in values)
                 else 'compiler_simd_or_mixed' if 'vectorized' in values else 'unresolved')
        notes=uncomment(text(fn))
        comment='\n'.join(t.spelling for t in fn.get_tokens() if t.kind==c.TokenKind.COMMENT)
        groups=[]
        if re.search(r'\b(?:aa|bb|cc|tt|flat_2d_array|LEN_2D)\b',compute):groups.append('matrix_or_flat2d')
        if re.search(r'\b(?:ip|indx)\s*\[',compute):groups.append('indirect')
        if re.search(r'\b(?:if|switch|goto|break)\b',compute):groups.append('control_flow')
        if re.search(r'reduction|sum|dot product|maximum|minimum',comment,re.I):groups.append('reduction')
        if re.search(r'no dependenc|no loop.carried dependenc',comment,re.I):groups.append('independence_documented')
        elif re.search(r'recurr|recursive|dependence cycle|coupl|true dependenc|forward dependenc|backward dependenc',comment,re.I):groups.append('dependency_documented')
        if re.search(r'\b(?:xx|yy)\b',compute):groups.append('pointer_alias')
        if re.search(r'\b(?:test|f|s471s|s151s|s152s|sinf|cosf|fabsf|tsvc_exit)\s*\(',compute):groups.append('helper_or_math_call')
        if arg!='NULL':groups.append('runtime_argument')
        if 'matrix_or_flat2d' not in groups:groups.append('direct_1d')
        cases.append(dict(id=name,source=path.relative_to(ROOT).as_posix(),source_sha256=hashlib.sha256(code.encode()).hexdigest(),
            prelude_sha256=hashlib.sha256(case_prelude.encode()).hexdigest(),arg_record_type=record_type,
            legacy_adapter_equivalent=not any(n.kind!=c.CursorKind.DECL_STMT for n in prefix) and actual_return==scalar,
            arg_scalar_read_type='int' if re.search(r'\*\s*\(int\s*\*\)\s*arg_info',compute) else None,
            line=fn.location.line,original_loop_lines=[v.location.line for v in original_loops],original_status=statuses,
            compiler_stratum=stratum,groups=groups,upstream_comments=comment,arg_expression=arg,
            matrix_index_domain=bool(re.search(r'aa\[[^\]]+\]\[\s*ip\[',compute)),
            minimum_n=280 if 'matrix_or_flat2d' in groups else 40))
    save(OUT/'catalog.json',dict(schema_version=1,source_sha256=source_sha,source_revision='badf9adb2974867ac0937718d85a44dec6dec95a',
        prelude_sha256=hashlib.sha256(prelude.encode()).hexdigest(),cases=cases,
        summary=dict(functions=len(cases),strata=dict(Counter(v['compiler_stratum'] for v in cases)),groups=dict(Counter(g for v in cases for g in v['groups']))),
        adapter='One driver repetition; unchanged computation and prefix statements in original order; runtime positive multiple-of-40 n <= 32000; fixed original matrix extent 256; explicit C-to-C++ void* conversion; immutable original helpers; compare all arrays, dummy scalar and original non-checksum return; checksum observation implied by equality of all arrays; intercept process termination as an observable event.',
        limitations='Adapted codelets, not upstream timing driver. Original compiler screening and adapted object evidence are separate. Groups overlap and comments are author labels, not proven dependence facts.'))
    print(json.dumps({'functions':len(cases),'strata':dict(Counter(v['compiler_stratum'] for v in cases))}),flush=True)
    return cases

if __name__=='__main__':build()
