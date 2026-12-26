"""Immutable, pinned TSVC environment shared by the web and native runner."""
from __future__ import annotations
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

MARKER = '// ISAC_TSVC_CONTEXT_V1:'
BOUNDARY = '// ISAC_TSVC_KERNEL_BEGIN\n'
ROOT = Path(__file__).resolve().parents[1]

@lru_cache(maxsize=1)
def catalog():
    return json.loads((ROOT/'eval/tsvc151/catalog.json').read_text(encoding='utf-8'))

def split_context(source):
    if MARKER not in source:
        return None
    position=source.index(MARKER)
    added=source[:position]
    if any(line.strip() and not re.fullmatch(r'\s*#\s*include\s*<(?:immintrin\.h|cstdint|cstddef|cstring)>\s*',line)
           for line in added.splitlines()):
        raise ValueError('Изменён префикс среды TSVC.')
    prefix, separator, kernel=source[position:].partition(BOUNDARY)
    known_prefixes={case['prelude_sha256'] for case in catalog()['cases']}
    if not separator or hashlib.sha256((prefix+separator).encode()).hexdigest() not in known_prefixes:
        raise ValueError('Среда TSVC и исходные вспомогательные функции должны оставаться неизменными.')
    return prefix+separator, kernel

def source_case(source):
    if not split_context(source):
        return None
    sha=hashlib.sha256(source.encode()).hexdigest()
    case=next((c for c in catalog()['cases'] if c['source_sha256']==sha),None)
    if case is None:
        raise ValueError('Исходник TSVC не совпадает с закреплённым корпусом.')
    return case

def contract(source):
    case=source_case(source)
    if case is None:return None
    return {'kind':'tsvc_context','version':'tsvc151-context-v1','case_id':case['id'],
        'signature':(case['id'],'float',(('n','int'),('arg_info','void *'))),
        'size_domain':f"n is a positive multiple of 40, {case['minimum_n']} <= n <= 32000; LEN_2D=256 (fixed upstream extent)",
        'floating_point_policy':'exact numeric equality; signed zeros distinguished; NaNs compared as NaNs',
        'scope':'One unmodified upstream driver repetition; all backing arrays, observed scalar, xx/yy buffer-relative pointer state, tsvc_n and termination compared.',
        'compiler_stratum':case['compiler_stratum'],'groups':case['groups'],
        'input_recipe':'Recorded n, offset, LCG seed, branch/special profile and indirect-index pattern; original arg_info layout and values.',
        'context_policy':'Immutable environment and helpers. Six 1D arrays are distinct allocations of exactly n elements; five matrix/flat arrays have 256*256 elements. indx and arg_info index arrays are distinct. xx/yy can alias arrays as set by SOURCE; preserve these aliases.',
        'argument_policy':{'upstream_expression':case['arg_expression'],'index_arg_domain':'[0,255]' if case['matrix_index_domain'] else '[0,n-1]',
            'indx_domain':'1..5 switch tags; arg_info follows the original main argument layout/values, n1=n3=1, s1=1.0 and s2=2.0. int readers of float argument bytes retain the original bit pattern.',
            'observation':'Preserve return value, tsvc_observed_scalar assignment and global xx/yy pointer state. The runner starts the observed scalar with a sentinel and compares xx/yy by buffer identity and element offset. Helpers and environment must not be edited.'},
        'alias_policy':'Only the named base allocations are disjoint by the upstream global-array contract. Preserve xx/yy and derived pointer aliases; SIMD alignment unknown.',
        'benchmark_size':32000,'counterexample_index_unit':'element index in recorded complete backing buffer'}

def isolate_reply(code, original):
    """Accept copied trusted declarations; never alter the model function tokens.

    A model can return a whole TU despite the function-only instruction. Every
    returned outside declaration must match a declaration of the immutable
    environment. Unknown or modified declarations are rejected, not discarded.
    """
    import clang.cindex as c
    from .analyzer import setup_clang
    from .candidate_patch import HEADERS, function_contract
    context=split_context(original)
    if not context:return None
    setup_clang()
    prefix=context[0]
    _,reference_fn,_=function_contract(original)
    original_headers=set(re.findall(r'(?m)^\s*#\s*include\s*<([^>]+)>\s*$',prefix))
    added=[]
    for line in code.splitlines():
        if line.lstrip().startswith(('#','%:')):
            match=re.fullmatch(r'\s*#\s*include\s*<([^>]+)>\s*',line)
            if not match or match[1] not in HEADERS|original_headers:
                raise ValueError('В ответе разрешены только исходные или согласованные include; macros и pragma запрещены.')
            if match[1] in HEADERS:added.append(match[1])
    filename='reply.cpp'
    parse=lambda value:c.Index.create().parse(filename,args=['-x','c++','-std=c++17','-mavx2'],unsaved_files=[(filename,value)])
    own=lambda tu:[n for n in tu.cursor.get_children() if n.location.file and n.location.file.name==filename]
    identity=lambda node:tuple(t.spelling for t in node.get_tokens() if t.kind!=c.TokenKind.COMMENT)
    trusted={identity(n) for n in own(parse(prefix))}
    tu=parse(code)
    definitions=own(tu)
    targets=[n for n in definitions if n.kind==c.CursorKind.FUNCTION_DECL and n.is_definition() and n.spelling==reference_fn.spelling]
    if len(targets)!=1:raise ValueError('Нужна ровно одна заменяемая функция '+reference_fn.spelling+'.')
    target=targets[0]
    for number,line in enumerate(code.splitlines(),1):
        if line.lstrip().startswith(('#','%:')) and target.extent.start.line<=number<=target.extent.end.line:
            raise ValueError('Include должны предшествовать заменяемой функции.')
    for node in definitions:
        if node!=target and identity(node) not in trusted:
            raise ValueError('Модель добавила или изменила объявление неизменной среды TSVC: '+node.spelling)
    # Reject arbitrary top-level text, even if libclang skips it during recovery.
    intervals=[(n.extent.start.offset,n.extent.end.offset) for n in definitions]
    for token in tu.get_tokens(extent=tu.cursor.extent):
        if token.kind==c.TokenKind.COMMENT or token.spelling==';':continue
        if any(a<=token.extent.start.offset<b for a,b in intervals):continue
        # Include tokens precede declarations and have already been validated.
        if token.location.line<=len(code.splitlines()) and code.splitlines()[token.location.line-1].lstrip().startswith('#include'):continue
        raise ValueError('Ответ содержит текст вне исходных объявлений и функции.')
    raw=code.encode()
    function=raw[target.extent.start.offset:target.extent.end.offset].decode()
    return function,list(dict.fromkeys(added))

