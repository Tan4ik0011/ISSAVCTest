"""Numerical mapping checks, including the actual Eigen 3.4.0 header branch.

LAPACK and Gram-Schmidt adapters are checked against an independent dense
formula, not a claim of executing the complete upstream procedures.
"""
import hashlib
import json
import os
from pathlib import Path
import tarfile
import tempfile
from Backend.benchmarker import BenchmarkEngine
from eval.build_real_row_corpus import ROOT

CODE=r'''
#include <Eigen/Dense>
#include <algorithm>
#include <cmath>
#include <cstring>
#include <iostream>
#include <vector>
ADAPTERS
template<class T,class F> int dense(F f,bool unit_coefficient,bool implicit_first){
 int cases=0;
 for(int rows:{1,3,7})for(int n:{1,2,7,8,17,33})for(int start:{0,1})for(int pad:{0,3})for(int profile:{0,1}){
  if(start>=n)continue;
  int lda=n+pad;std::vector<T> input(rows*lda+8),a,v(n+8);
  for(std::size_t i=0;i<input.size();++i)input[i]=T(std::sin(double(i)*1.21+profile)*0.31);
  for(std::size_t i=0;i<v.size();++i)v[i]=T(std::cos(double(i)*1.37+profile)*0.21);
  if(implicit_first)v[start]=1;
  T tau=unit_coefficient?T(1):T(0.13/n);a=input;auto saved=v;
  f(a.data(),v.data(),rows,lda,start,n,tau);
  if(std::memcmp(saved.data(),v.data(),v.size()*sizeof(T)))return -1;
  for(int r=0;r<rows;++r){
   long double dot=0;for(int j=start;j<n;++j)dot+=static_cast<long double>(input[r*lda+j])*v[j];
   for(int j=0;j<lda;++j){
    int index=r*lda+j;
    if(j<start || j>=n){if(std::memcmp(&input[index],&a[index],sizeof(T)))return -2;}
    else{
     long double expected=input[index]-dot*tau*v[j],error=std::fabs(expected-a[index]);
     long double atol=sizeof(T)==8?1e-12L:1e-6L,rtol=sizeof(T)==8?1e-10L:1e-5L;
     if(error>atol+rtol*std::fabs(expected))return -3;
    }
   }
  }
  for(std::size_t i=rows*lda;i<a.size();++i)if(std::memcmp(&a[i],&input[i],sizeof(T)))return -4;
  ++cases;
 }
 return cases;
}
int eigen_check(){
 int cases=0;
 for(int rows:{1,3,7})for(int n:{1,2,7,8,17,33})for(int start:{0,1})for(int pad:{0,3}){
  if(start>=n)continue;
  int lda=n+pad;std::vector<double> a(rows*lda+8),b,v(n),workspace(rows);
  for(std::size_t i=0;i<a.size();++i)a[i]=std::sin(double(i)*1.17)*0.31;
  for(int i=0;i<n;++i)v[i]=std::cos(i*1.37)*0.21;v[start]=1;b=a;
  double tau=0.13/n;eigen_right_double(a.data(),v.data(),rows,lda,start,n,tau);
  using Matrix=Eigen::Matrix<double,Eigen::Dynamic,Eigen::Dynamic,Eigen::RowMajor>;
  Eigen::Map<Matrix,0,Eigen::OuterStride<>> mapped(b.data(),rows,n,Eigen::OuterStride<>(lda));
  Eigen::Map<Eigen::VectorXd> vector(v.data(),n);
  mapped.block(0,start,rows,n-start).applyHouseholderOnTheRight(vector.segment(start+1,n-start-1),tau,workspace.data());
  for(std::size_t i=0;i<a.size();++i)if(std::fabs(a[i]-b[i])>1e-12+1e-10*std::fabs(b[i]))return -5;
  ++cases;
 }
 return cases;
}
int main(){
 int counts[]={dense<double>(lapack_right_double,false,false),dense<float>(lapack_right_float,false,false),
  dense<double>(eigen_right_double,false,true),dense<double>(poly_projection_double,true,false),eigen_check()};
 for(int c:counts)if(c<=0){std::cerr<<"mapping failed: "<<c;return 2;}
 std::cout<<"{\"verified\":true,\"dense_cases\":["<<counts[0]<<","<<counts[1]<<","<<counts[2]<<","<<counts[3]
  <<"],\"actual_eigen_cases\":"<<counts[4]<<"}";
}
'''

def verify():
    if os.name!='posix' or not Path('/.dockerenv').exists(): raise RuntimeError('isolated runner required')
    sources=json.loads((ROOT/'sources.json').read_text());package=next(p for p in sources['packages'] if p['project']=='eigen')
    archive=ROOT/'archives/eigen-3.4.0.tar.gz'
    if hashlib.sha256(archive.read_bytes()).hexdigest()!=package['archive_sha256']: raise ValueError('changed Eigen archive')
    adapters=sorted((ROOT/'adapters').glob('*.cpp'));code=CODE.replace('ADAPTERS','\n'.join(p.read_text() for p in adapters))
    engine=BenchmarkEngine(sandbox_uid=10002,sandbox_gid=10002);results=[]
    with tempfile.TemporaryDirectory(prefix='isac-real-adapter-') as directory:
        cwd=Path(directory);os.chown(cwd,10002,10002)
        # Extract regular Eigen include files only, no archive links or arbitrary paths.
        with tarfile.open(archive) as tar:
            for member in tar:
                relative=Path(*Path(member.name).parts[1:])
                if not relative.parts or relative.parts[0]!='Eigen' or not member.isfile(): continue
                target=(cwd/relative).resolve()
                if not target.is_relative_to(cwd.resolve()) or member.size>2*1024*1024: raise ValueError('unsafe archive member')
                target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(tar.extractfile(member).read())
        src=cwd/'mapping.cpp';src.write_text(code)
        def run(command,memory=1024*1024*1024):
            result=engine._run_process(command,cwd=cwd,timeout=120,memory_limit=memory,cpu_limit=120)
            if result.returncode: raise RuntimeError((result.stderr or result.stdout)[-3000:])
            return result.stdout
        for name,binary in (('GCC','g++'),('Clang','clang++')):
            for mode,flags in (('optimized',('-O3','-mavx2','-std=c++17','-ffp-contract=off')),('asan_ubsan',('-O1','-mavx2','-std=c++17','-ffp-contract=off','-fsanitize=address,undefined','-fno-sanitize-recover=all','-fno-pie','-no-pie'))):
                exe=cwd/(name+mode);run([binary,*flags,'-I',str(cwd),str(src),'-o',str(exe)])
                result=json.loads(run([str(exe)],memory=None if mode=='asan_ubsan' else 1024*1024*1024))
                results.append({'compiler':name,'mode':mode,**result})
    return {'success':True,'eigen_archive_sha256':package['archive_sha256'],'wrapper_sha256':hashlib.sha256(code.encode()).hexdigest(),
        'adapter_hashes':{p.stem:hashlib.sha256(p.read_bytes()).hexdigest() for p in adapters},'verification':results,
        'scope':'Prepared real dense buffers. Actual Eigen right branch tested. LAPACK dense operation and Gram-Schmidt A projection checked against long-double formula; no full Fortran/BLAS or QR equivalence claim. Gram-Schmidt coefficient=1; R output omitted.'}

if __name__=='__main__': print(json.dumps(verify(),ensure_ascii=True,indent=2))
