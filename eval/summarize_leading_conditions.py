"""Summarize saved evidence without running or silently replacing measurements."""
import argparse
import json
from pathlib import Path
from Backend.leading_vectors_conditions import summarize_conditions,conditions_markdown


def main():
    parser=argparse.ArgumentParser(description='MVV geometry and measured preparation break-even')
    parser.add_argument('factorial',type=Path)
    parser.add_argument('--reuse',type=Path)
    parser.add_argument('--output',type=Path,required=True,help='Output stem for .json and .md')
    args=parser.parse_args()
    read=lambda path: json.loads(path.read_text(encoding='utf-8-sig'))
    result=summarize_conditions(read(args.factorial),read(args.reuse) if args.reuse else None)
    args.output.with_suffix('.json').write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
    args.output.with_suffix('.md').write_text(conditions_markdown(result),encoding='utf-8')
    print(json.dumps({'factorial_geometries':len(result['measurements']),
        'batch_measurements':result['batch_measurement_count'],
        'joint_wins':len(result['joint_wins_against_both_native']),
        'confirmed_break_even':len(result['break_even_confirmed'])}))


if __name__=='__main__': main()
