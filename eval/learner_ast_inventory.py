"""Descriptive native C/C++ inventory, never a transformation legality proof.

Invoked as an unprivileged limited process, since learner headers are outside
the closed compile context of the checked transformation routes.
"""
import argparse,json
from pathlib import Path
import clang.cindex as c
from Backend.analyzer import setup_clang
def main():
    parser=argparse.ArgumentParser();parser.add_argument('source');parser.add_argument('--include',action='append',default=[]);args=parser.parse_args()
    setup_clang();path=Path(args.source);cpp=path.suffix=='.cpp';flags=['-x','c++' if cpp else 'c','-std=c++17' if cpp else '-std=c99']
    if cpp:flags += ['-I/usr/include/c++/12','-I/usr/include/x86_64-linux-gnu/c++/12']
    for inc in args.include:flags+=['-I',inc]
    tu=c.Index.create().parse(str(path),args=flags)
    errors=[str(d) for d in tu.diagnostics if d.severity>=c.Diagnostic.Error];counts={};functions=[]
    def visit(node):
        if node.kind!=c.CursorKind.TRANSLATION_UNIT and (not node.location.file or Path(node.location.file.name).resolve()!=path.resolve()):return
        if node.kind in (c.CursorKind.FUNCTION_DECL,c.CursorKind.CXX_METHOD,c.CursorKind.FUNCTION_TEMPLATE) and node.is_definition():functions.append(node.spelling)
        if node.kind in (c.CursorKind.FOR_STMT,c.CursorKind.WHILE_STMT,c.CursorKind.DO_STMT,c.CursorKind.CXX_FOR_RANGE_STMT,c.CursorKind.CALL_EXPR,c.CursorKind.IF_STMT):counts[node.kind.name]=counts.get(node.kind.name,0)+1
        for child in node.get_children():visit(child)
    visit(tu.cursor)
    print(json.dumps({'parse_success':not errors,'errors':errors[:3],'functions':functions,'counts':counts,'numeric_legality_proof':False}))
if __name__=='__main__':main()
