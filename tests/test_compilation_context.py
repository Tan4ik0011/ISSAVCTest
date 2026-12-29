"""A build directory must resolve includes without changing the process cwd."""
import os
from pathlib import Path

import pytest

from Backend.numeric_discovery import CompilationContext, discover_numeric_loops
from Backend.numeric_kernel_patterns import discover_kernel_patterns
from Backend.numeric_row_regions import discover_row_regions

SOURCE = '''#include "element.hpp"
void rows(element* matrix, const element* vector,
          int count, int pitch, int begin, int end, element gain) {
    for (int row=0; row<count; ++row) {
        element dot=0;
        for (int i=begin; i<end; ++i) { dot+=matrix[row*pitch+i]*vector[i]; }
        dot*=gain;
        for (int i=begin; i<end; ++i) { matrix[row*pitch+i]-=dot*vector[i]; }
    }
}
'''


@pytest.mark.parametrize('parser', [discover_numeric_loops, discover_kernel_patterns, discover_row_regions])
@pytest.mark.parametrize('missing_header', [False, True])
def test_build_context_does_not_change_cwd_on_success_or_parse_error(tmp_path, parser, missing_header):
    project = tmp_path/'project'
    (project/'include').mkdir(parents=True)
    (project/'src').mkdir()
    if not missing_header:
        (project/'include'/'element.hpp').write_text('using element=double;\n')
    path = project/'src'/'kernel.cpp'
    path.write_text(SOURCE)
    context = CompilationContext(('-x','c++','-std=c++17','-Iinclude'),str(project))
    original_cwd = Path.cwd()
    try:
        result = parser(path,context)
        assert Path.cwd() == original_cwd
        if parser is discover_numeric_loops:
            assert result['parse_success'] is not missing_header
        elif parser is discover_kernel_patterns:
            assert bool(result['errors']) is missing_header
            if not missing_header:
                assert result['patterns']
        else:
            regions, refusals = result
            assert bool(regions) is not missing_header
            if missing_header:
                assert refusals[0]['reason'] == 'parse_failed'
    finally:
        # Also keep the regression isolated when run against the old parser.
        os.chdir(original_cwd)


def test_context_rebases_split_joined_and_forced_include_paths(tmp_path):
    (tmp_path/'config.hpp').write_text('#define LENGTH 16\n')
    arguments = ('-Iinclude','-isystem','system','-iquotequoted','-include','config.hpp',
                 '--sysroot=sdk','-I=/usr/include','-DCOUNT=16','-working-directory','ignored')
    context = CompilationContext(arguments,str(tmp_path))
    assert context.clang_arguments() == [
        '-I'+str(tmp_path/'include'),'-isystem',str(tmp_path/'system'),'-iquote'+str(tmp_path/'quoted'),
        '-include',str(tmp_path/'config.hpp'),'--sysroot='+str(tmp_path/'sdk'),'-I=/usr/include','-DCOUNT=16']
    assert context.arguments == arguments


def test_response_file_include_paths_are_relative_to_build_context(tmp_path):
    (tmp_path/'include dir').mkdir()
    (tmp_path/'include dir'/'element.hpp').write_text('using element=double;\n')
    (tmp_path/'nested.rsp').write_text('-I "include dir" -DCOUNT=16')
    (tmp_path/'flags.rsp').write_text('-std=c++17 @nested.rsp')
    path=tmp_path/'kernel.cpp'
    path.write_text(SOURCE)
    context=CompilationContext(('-x','c++','@flags.rsp'),str(tmp_path))
    original_cwd=Path.cwd()
    result=discover_numeric_loops(path,context)
    assert result['parse_success'] and result['loops']
    assert Path.cwd()==original_cwd
