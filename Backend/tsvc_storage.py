"""Original global array storage for TSVC timing; numerical bodies stay unchanged."""

from .generated_tsvc import build_wrapper


def legacy_wrapper_with_globals(original, candidate, full_source, engine):
    """Unchanged legacy pointer kernels called with TSVC global arrays.

    Only the administrative call boundary differs. This does not restore the
    complete upstream driver and must be labelled separately from full kernels.
    """
    from .candidate_patch import function_contract
    from .tsvc_context import source_case, split_context

    case = source_case(full_source)
    prefix = split_context(full_source)[0]
    _, function, _ = function_contract(original)
    arguments = []
    for parameter in function.get_arguments():
        if parameter.spelling == "n" and parameter.type.spelling == "int":
            arguments.append("n")
        elif (
            parameter.spelling in {"a", "b", "c", "d", "e", "x"}
            and "*" in parameter.type.spelling
        ):
            arguments.append(parameter.spelling)
        else:
            raise ValueError(
                "Unsupported legacy global-array argument: " + parameter.spelling
            )
    invocation = "legacy::" + function.spelling + "(" + ",".join(arguments) + ");"
    if function.result_type.spelling == "void":
        invocation += "return 0.0f;"
    elif function.result_type.spelling == "float":
        invocation = "return " + invocation
    else:
        raise ValueError("Unsupported legacy return type")
    bridge = (
        "\nfloat "
        + case["id"]
        + "(int n,void* arg_info){tsvc_observed_scalar=0.0f;"
        + invocation
        + "}\n"
    )
    reference = prefix + "\nnamespace legacy {\n" + original + "\n}\n" + bridge
    transformed = prefix + "\nnamespace legacy {\n" + candidate + "\n}\n" + bridge
    return wrapper_with_globals(reference, transformed, case, engine)


def wrapper_with_globals(
    original, candidate, case, engine, *, independent_specials=False, public_replay=False
):
    wrapper = build_wrapper(
        original,
        candidate,
        case,
        engine,
        independent_specials=independent_specials,
        public_replay=public_replay,
    )
    declarations = {
        "real_t *a, *b, *c, *d, *e, *x;": "alignas(64) real_t a[32000],b[32000],c[32000],d[32000],e[32000],x[32000];",
        "real_t (*aa)[LEN_2D], (*bb)[LEN_2D], (*cc)[LEN_2D], (*tt)[LEN_2D];": "alignas(64) real_t aa[LEN_2D][LEN_2D],bb[LEN_2D][LEN_2D],cc[LEN_2D][LEN_2D],tt[LEN_2D][LEN_2D];",
        "real_t *flat_2d_array;": "alignas(64) real_t flat_2d_array[LEN_2D*LEN_2D];",
        "int *indx;": "alignas(64) int indx[32000];",
    }
    for before, after in declarations.items():
        assert wrapper.count(before) == 2
        wrapper = wrapper.replace(before, after)
    helpers = ""
    for owner in ("reference", "candidate"):
        loads = []
        stores = []
        for i, name in enumerate(("a", "b", "c", "d", "e", "x")):
            binding = f"{owner}::{name}=s.arrays[{i}].data()+offset;"
            assert wrapper.count(binding) == 1
            wrapper = wrapper.replace(binding, "")
            loads.append(
                f"std::memcpy({owner}::{name},s.arrays[{i}].data(),n*sizeof(float));"
            )
            stores.append(
                f"std::memcpy(s.arrays[{i}].data(),{owner}::{name},n*sizeof(float));"
            )
        for i, name in enumerate(("aa", "bb", "cc", "tt")):
            binding = f"{owner}::{name}=s.matrices[{i}].data->rows;"
            assert wrapper.count(binding) == 1
            wrapper = wrapper.replace(binding, "")
            loads.append(
                f"std::memcpy({owner}::{name},s.matrices[{i}].data->rows,sizeof({owner}::{name}));"
            )
            stores.append(
                f"std::memcpy(s.matrices[{i}].data->rows,{owner}::{name},sizeof({owner}::{name}));"
            )
        for name, storage, count in (
            ("flat_2d_array", "s.arrays[10].data()", "65536"),
            ("indx", "s.indices.data()", "n"),
        ):
            binding = f"{owner}::{name}={storage}+offset;"
            assert wrapper.count(binding) == 1
            wrapper = wrapper.replace(binding, "")
            loads.append(
                f"std::memcpy({owner}::{name},{storage},{count}*sizeof({owner}::{name}[0]));"
            )
            stores.append(
                f"std::memcpy({storage},{owner}::{name},{count}*sizeof({owner}::{name}[0]));"
            )
        helpers += (
            f"void load_{owner}(State& s,int n,int offset) {{ if(offset!=0)std::abort();"
            + "".join(loads)
            + "}\n"
        )
        helpers += f"void save_{owner}(State& s,int n) {{" + "".join(stores) + "}\n"
    wrapper = wrapper.replace("volatile float sink;", helpers + "volatile float sink;")
    before = "Observation oa=call_reference(a,n,offset),ob=call_candidate(b,n,offset);"
    assert wrapper.count(before) == 1
    wrapper = wrapper.replace(
        before,
        "load_reference(a,n,offset);load_candidate(b,n,offset);"
        + before
        + "save_reference(a,n);save_candidate(b,n);",
    )
    before = "State& s=candidate_side?b:a;s=initial;"
    assert wrapper.count(before) == 1
    wrapper = wrapper.replace(
        before,
        before
        + "if(candidate_side)load_candidate(s,n,offset);else load_reference(s,n,offset);",
    )
    wrapper = wrapper.replace(
        "sink=out.scalar+s.arrays[0][offset];",
        "sink=out.scalar+(candidate_side?candidate::a[0]:reference::a[0]);",
    )
    return wrapper
