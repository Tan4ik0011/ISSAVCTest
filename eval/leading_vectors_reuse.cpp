// Owned replacement for bench(); verification and kernels come from the factorial suite.
static double batch(int channel,const Buffer& input,Buffer& work,const Buffer& v,
                    const Case& c,int repeats,Workspace& prepared) {
    const int lda=c.n+c.pad;
    double total=0;
    if(channel>=2) {
        asm volatile("" : : "g"(&prepared) : "memory");
        const auto t0=std::chrono::steady_clock::now();
        prepare(prepared,work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n);
        asm volatile("" : : "g"(&prepared) : "memory");
        const auto t1=std::chrono::steady_clock::now();
        total+=std::chrono::duration<double,std::micro>(t1-t0).count();
    }
    for(int call=0;call<repeats;++call) {
        std::copy(input.get(),input.get()+input.size,work.get());
        asm volatile("" : : "g"(work.get()),"g"(&prepared) : "memory");
        const auto t0=std::chrono::steady_clock::now();
        if(channel==0) exp_N1(work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n);
        else if(channel==1) exp_N4(work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n);
        else if(channel==2) controlled<1,true>(work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n,prepared.geometry,&prepared);
        else controlled<4,true>(work.get()+c.ao,v.get()+c.vo,c.rows,lda,c.start,c.n,0.13/c.n,prepared.geometry,&prepared);
        asm volatile("" : : "g"(work.get()),"g"(&prepared) : "memory");
        const auto t1=std::chrono::steady_clock::now();
        total+=std::chrono::duration<double,std::micro>(t1-t0).count();
        sink+=work.get()[c.ao+c.start];
    }
    return total;
}
static void bench() {
    const char* names[]={"N1","N4","M1_prepared","M4_prepared"};
    std::cout<<"["; bool comma=false;
    for(auto c:benchmark_cases()) {
        const int lda=c.n+c.pad;
        Buffer input(c.rows*lda+c.ao),work(input.size),v(c.n+c.vo);
        for(std::size_t j=0;j<input.size;++j) input.get()[j]=value(int(j),1);
        for(std::size_t j=0;j<v.size;++j) v.get()[j]=value(int(j)+71,1);
        Workspace prepared;
        for(int repeats:{1,2,4,8,16,32}) {
            for(int w=0;w<3;++w) for(int k=0;k<4;++k) batch(k,input,work,v,c,repeats,prepared);
            std::array<std::vector<double>,4> samples;
            for(int sample=0;sample<@@SAMPLES@@;++sample) {
                double times[4]={};
                for(int pass=0;pass<2;++pass) for(int pos=0;pos<4;++pos) {
                    int k=(sample+(pass?3-pos:pos))%4;
                    times[k]+=batch(k,input,work,v,c,repeats,prepared)/2;
                }
                for(int k=0;k<4;++k) samples[k].push_back(times[k]);
            }
            if(comma)std::cout<<","; comma=true;
            std::cout<<"{\"rows\":"<<c.rows<<",\"n\":"<<c.n<<",\"lda\":"<<lda<<",\"start\":"<<c.start
                <<",\"matrix_offset\":"<<c.ao<<",\"vector_offset\":"<<c.vo<<",\"repeats\":"<<repeats<<",";
            addresses(c,work.get()+c.ao,v.get()+c.vo);
            std::cout<<",\"samples_us\":{";
            for(int k=0;k<4;++k) {
                if(k)std::cout<<","; std::cout<<"\""<<names[k]<<"\":[";
                for(std::size_t j=0;j<samples[k].size();++j) { if(j)std::cout<<","; std::cout<<samples[k][j]; }
                std::cout<<"]";
            }
            std::cout<<"}}";
        }
    }
    std::cout<<"]";
}
