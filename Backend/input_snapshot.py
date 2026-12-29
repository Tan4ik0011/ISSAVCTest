"""Bounded pre-execution inputs for generated harnesses, outside timed calls.

Object bytes preserve signed zeros, NaN payloads and float rounding. Small
buffers are complete; larger buffers are explicitly marked as truncated.
"""
from __future__ import annotations

import json


CPP_HELPERS = r'''
template<class T> static void hpc_snapshot_buffer(const char* name,const char* type,const T* data,std::size_t count) {
    const std::size_t shown=std::min(count,std::size_t(32));
    const char* hex="0123456789abcdef";
    std::cerr << '"' << name << "\":{\"element_type\":\"" << type
              << "\",\"length_elements\":" << count << ",\"truncated\":" << (shown<count?"true":"false")
              << ",\"values\":[";
    for(std::size_t i=0;i<shown;++i) { if(i)std::cerr<<','; std::cerr<<'"'<<std::setprecision(21)<<static_cast<long double>(data[i])<<'"'; }
    std::cerr << "],\"object_bytes_hex\":[";
    for(std::size_t i=0;i<shown;++i) {
        if(i)std::cerr<<',';std::cerr<<'"';
        const auto* bytes=reinterpret_cast<const unsigned char*>(data+i);
        for(std::size_t j=0;j<sizeof(T);++j)std::cerr<<hex[bytes[j]>>4]<<hex[bytes[j]&15];
        std::cerr<<'"';
    }
    std::cerr << "]}";
}
static void hpc_snapshot_pointer(const char* name,const char* buffer,std::size_t offset) {
    std::cerr<<'"'<<name<<"\":{\"buffer_id\":\""<<buffer<<"\",\"offset_elements\":"<<offset<<'}';
}
static const char* hpc_snapshot_byte_order() {
    unsigned short value=1;
    return *reinterpret_cast<const unsigned char*>(&value)==1?"little":"big";
}
'''


def _literal(text):
    return json.dumps(text)


def snapshot_code(parameters, pointers, buffers, controls):
    """Expressions describe original harness state, never candidate assumptions.

    parameters/controls: {name: C++ expression}; pointers: (name, buffer_expr,
    offset_expr); buffers: (name, scalar_type, data_expr, count_expr).
    Only fixed C++ identifiers from validated signatures are interpolated.
    """
    lines = ['std::cerr<<"__HPC_REPLAY__ {\\\"version\\\":\\\"input_snapshot_v1\\\",\\\"byte_order\\\":\\\""<<hpc_snapshot_byte_order()<<"\\\",\\\"parameters\\\":{";']
    for index, (name, expression) in enumerate(parameters.items()):
        prefix = ("," if index else "") + json.dumps(name) + ':"'
        lines.append(f'std::cerr<<{_literal(prefix)}<<std::setprecision(21)<<({expression})<<"\\\"";')
    lines.append('std::cerr<<"},\\\"pointers\\\":{";')
    for index, (name, buffer, offset) in enumerate(pointers):
        if index:
            lines.append("std::cerr<<',';")
        lines.append(f'hpc_snapshot_pointer({_literal(name)},{buffer},{offset});')
    lines.append('std::cerr<<"},\\\"buffers\\\":{";')
    for index, (name, dtype, data, count) in enumerate(buffers):
        if index:
            lines.append("std::cerr<<',';")
        lines.append(f'hpc_snapshot_buffer({_literal(name)},{_literal(dtype)},{data},{count});')
    lines.append('std::cerr<<"},\\\"harness_controls\\\":{";')
    for index, (name, expression) in enumerate(controls.items()):
        prefix = ("," if index else "") + json.dumps(name) + ":"
        lines.append(f'std::cerr<<{_literal(prefix)}<<({expression});')
    lines.append('std::cerr<<"}}\\n"<<std::flush;')
    return "\n".join(lines)
