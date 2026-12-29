"""Development controls for the generic route; never counted as internet sources."""
import json
import os
from pathlib import Path
import tempfile
from Backend.numeric_discovery import CompilationContext
from Backend.egunov_optimizer import NumericExperiment

CONTROLS = {
    "context.c": """#include <stdio.h>
double apply(double *a,const double *b,int rows,int n,int stride,double seed) {
 double last=seed; int lo=0; const int hi=n;
 for(int j=0;j<rows;++j){ double s=seed;
  for(int i=lo;i<hi;++i) s += a[j*stride+i]*b[i];
 double coeff=(double)(float)(s*0.75); last=coeff;
  for(int i=lo;i<hi;++i) a[j*stride+i] -= coeff*b[i];
 }
 return last + seed;
}
int main(void){return 0;}
""",
    "containers.cpp": """#include <vector>
double calculate(std::vector<double>& a,const std::vector<double>& b,int begin,int end){
 double sum=3.0;
 for(int i=begin;i<end;++i) sum += a[i]*b[i];
 for(int i=begin;i<end;++i) a[i] -= (float)sum*b[i];
 if(end>begin)a.push_back(sum);
 return sum;
}
int main(){return 0;}
""",
    "qualified.cpp": """namespace another_author {
float change(float *a,const float *v,const int& first,const int& last){
 float result=1.25f;
 for(int i=first;i<last;++i)result += a[i]*v[i];
 for(float *p=a+first;p<a+last;++p)*p-=result*0.25f;
 return result;
}}
int main(){return 0;}
""",
    "program.c": """#include <stdio.h>
int main(void){int n; double a[64]; if(scanf("%d",&n)!=1)return 2;
 for(int i=0;i<n;++i){if(scanf("%lf",&a[i])!=1)return 3;a[i]=a[i]*0.5+2.;}
 double sum=0.;for(int i=0;i<n;++i)sum+=a[i];printf("%.15g\\n",sum);
}
""",
    "observed.c": """#include <stdio.h>
double calculate(double *a,int n) {
 printf("%s:%d\\n",__FILE__,__LINE__);
 for(int i=0;i<n;++i) a[i] = a[i]*0.7+1.0;
 printf("%s:%d\\n",__FILE__,__LINE__);
 return n?a[n-1]:7.5;
}
int main(void){return 0;}
"""
}

def main():
 out=Path("/results");out.mkdir(exist_ok=True);results=[]
 with tempfile.TemporaryDirectory(prefix="isac-numeric-controls-") as tmp:
  root=Path(tmp);os.chown(root,10002,10002)
  for name,code in CONTROLS.items():
   source=root/name;source.write_text(code);language="c++" if source.suffix==".cpp" else "c"
   flags=["-x",language,"-std=c++17" if language=="c++" else "-std=c99","-D_DEFAULT_SOURCE"]
   if language=="c++":flags += ["-isystem","/usr/include/c++/12","-isystem","/usr/include/x86_64-linux-gnu/c++/12"]
   try:
    exp=NumericExperiment(source,CompilationContext(tuple(flags),str(root)),root/(name+"-run"))
    cases=exp.cases();base,outputs=exp.baseline(cases)
    proof=exp.verify("candidate",exp.candidate(4,"balanced"),cases,base.get("valid_case_indices",[]),outputs) if base["qualified"] else None
    result={"control":name,"baseline":base,"correctness":proof,"cases":cases,"builds":exp.builds}
    if proof and proof["correct"] and not exp.fn.get("program_harness"):
     sample=next(c for c in reversed(cases) if c["n"]>0 and c.get("zero_argument") is None and c.get("alias",0)==0)
     sample={**sample,"batch_count":32};checks=[]
     for compiler in ("GCC","Clang"):
      ref=exp.execute("original",compiler,"optimized",sample)
      for mode in ("optimized","asan_ubsan","forced_fallback"):
       from Backend.numeric_harness import compare_observables
       trial=exp.execute("candidate",compiler,mode,sample)
       checks.append({"compiler":compiler,"mode":mode,"returncode":trial.returncode,**compare_observables(ref.stdout+"\nISAC_STDERR\n"+ref.stderr,trial.stdout+"\nISAC_STDERR\n"+trial.stderr)})
     result["batch_checks"]=checks
   except Exception as exc:result={"control":name,"error":repr(exc)}
   results.append(result);(out/(name+".json")).write_text(json.dumps(result,indent=2))
   print(json.dumps({"control":name,"error":result.get("error"),"correct":(result.get("correctness") or {}).get("correct"),"qualified":result.get("baseline",{}).get("qualified")}),flush=True)
 (out/"summary.json").write_text(json.dumps(results,indent=2))

if __name__=="__main__":main()
