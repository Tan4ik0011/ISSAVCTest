// OpenBLAS gemmkernel_4x4.c -- real GEMM micro-kernel, simplified standalone
// Downloaded from https://github.com/OpenMathLib/OpenBLAS
// Stripped to standalone form (no common.h dependency)
typedef long BLASLONG;
typedef double FLOAT;
typedef double IFLOAT;
#define ALPHA 1.0
#define TO_F32(x) (x)
#define TO_OUTPUT(x) (x)
#ifdef TRMMKERNEL
#define offset 0
#endif

int gemmkernel_4x4(BLASLONG bm,BLASLONG bn,BLASLONG bk,FLOAT alpha,
                   IFLOAT* ba,IFLOAT* bb,FLOAT* C,BLASLONG ldc) {
   BLASLONG i,j,k;
   FLOAT *C0,*C1,*C2,*C3;
   IFLOAT *ptrba,*ptrbb;
   FLOAT r0c0,r1c0,r2c0,r3c0;
   FLOAT r0c1,r1c1,r2c1,r3c1;
   FLOAT r0c2,r1c2,r2c2,r3c2;
   FLOAT r0c3,r1c3,r2c3,r3c3;
   IFLOAT a0,a1,a2,a3,b0,b1,b2,b3;

   for (j=0; j<bn/4; j+=1) {
        C0 = C;
        C1 = C0+ldc;
        C2 = C1+ldc;
        C3 = C2+ldc;
        ptrba = ba;
        for (i=0; i<bm/4; i+=1) {
             ptrbb = bb;
             r0c0=r1c0=r2c0=r3c0=0;
             r0c1=r1c1=r2c1=r3c1=0;
             r0c2=r1c2=r2c2=r3c2=0;
             r0c3=r1c3=r2c3=r3c3=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0]; b1=ptrbb[1]; b2=ptrbb[2]; b3=ptrbb[3];
                  a0=ptrba[0]; a1=ptrba[1]; a2=ptrba[2]; a3=ptrba[3];
                  r0c0+=a0*b0; r1c0+=a1*b0; r2c0+=a2*b0; r3c0+=a3*b0;
                  r0c1+=a0*b1; r1c1+=a1*b1; r2c1+=a2*b1; r3c1+=a3*b1;
                  r0c2+=a0*b2; r1c2+=a1*b2; r2c2+=a2*b2; r3c2+=a3*b2;
                  r0c3+=a0*b3; r1c3+=a1*b3; r2c3+=a2*b3; r3c3+=a3*b3;
                  ptrba+=4; ptrbb+=4;
             }
             C0[0]=C0[0]+r0c0; C0[1]=C0[1]+r1c0; C0[2]=C0[2]+r2c0; C0[3]=C0[3]+r3c0;
             C1[0]=C1[0]+r0c1; C1[1]=C1[1]+r1c1; C1[2]=C1[2]+r2c1; C1[3]=C1[3]+r3c1;
             C2[0]=C2[0]+r0c2; C2[1]=C2[1]+r1c2; C2[2]=C2[2]+r2c2; C2[3]=C2[3]+r3c2;
             C3[0]=C3[0]+r0c3; C3[1]=C3[1]+r1c3; C3[2]=C3[2]+r2c3; C3[3]=C3[3]+r3c3;
             C0+=4; C1+=4; C2+=4; C3+=4;
          }
        if (bm & 2) {
             ptrbb = bb;
             r0c0=r1c0=0; r0c1=r1c1=0; r0c2=r1c2=0; r0c3=r1c3=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0]; b1=ptrbb[1]; b2=ptrbb[2]; b3=ptrbb[3];
                  a0=ptrba[0]; a1=ptrba[1];
                  r0c0+=a0*b0; r1c0+=a1*b0;
                  r0c1+=a0*b1; r1c1+=a1*b1;
                  r0c2+=a0*b2; r1c2+=a1*b2;
                  r0c3+=a0*b3; r1c3+=a1*b3;
                  ptrba+=2; ptrbb+=4;
             }
             C0[0]=C0[0]+r0c0; C0[1]=C0[1]+r1c0;
             C1[0]=C1[0]+r0c1; C1[1]=C1[1]+r1c1;
             C2[0]=C2[0]+r0c2; C2[1]=C2[1]+r1c2;
             C3[0]=C3[0]+r0c3; C3[1]=C3[1]+r1c3;
             C0+=2; C1+=2; C2+=2; C3+=2;
          }
        if (bm & 1) {
             ptrbb = bb;
             r0c0=0; r0c1=0; r0c2=0; r0c3=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0]; b1=ptrbb[1]; b2=ptrbb[2]; b3=ptrbb[3];
                  a0=ptrba[0];
                  r0c0+=a0*b0; r0c1+=a0*b1; r0c2+=a0*b2; r0c3+=a0*b3;
                  ptrba+=1; ptrbb+=4;
             }
             C0[0]=C0[0]+r0c0; C1[0]=C1[0]+r0c1;
             C2[0]=C2[0]+r0c2; C3[0]=C3[0]+r0c3;
             C0+=1; C1+=1; C2+=1; C3+=1;
          }
        bb = bb + bk*4;
        C  = C  + ldc*4;
     }

   if (bn & 2) {
        C0 = C;
        C1 = C0+ldc;
        ptrba = ba;
        for (i=0; i<bm/4; i+=1) {
             ptrbb = bb;
             r0c0=r1c0=r2c0=r3c0=0;
             r0c1=r1c1=r2c1=r3c1=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0]; b1=ptrbb[1];
                  a0=ptrba[0]; a1=ptrba[1]; a2=ptrba[2]; a3=ptrba[3];
                  r0c0+=a0*b0; r1c0+=a1*b0; r2c0+=a2*b0; r3c0+=a3*b0;
                  r0c1+=a0*b1; r1c1+=a1*b1; r2c1+=a2*b1; r3c1+=a3*b1;
                  ptrba+=4; ptrbb+=2;
             }
             C0[0]=C0[0]+r0c0; C0[1]=C0[1]+r1c0;
             C0[2]=C0[2]+r2c0; C0[3]=C0[3]+r3c0;
             C1[0]=C1[0]+r0c1; C1[1]=C1[1]+r1c1;
             C1[2]=C1[2]+r2c1; C1[3]=C1[3]+r3c1;
             C0+=4; C1+=4;
          }
        if (bm & 2) {
             ptrbb = bb;
             r0c0=r1c0=0; r0c1=r1c1=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0]; b1=ptrbb[1];
                  a0=ptrba[0]; a1=ptrba[1];
                  r0c0+=a0*b0; r1c0+=a1*b0;
                  r0c1+=a0*b1; r1c1+=a1*b1;
                  ptrba+=2; ptrbb+=2;
             }
             C0[0]=C0[0]+r0c0; C0[1]=C0[1]+r1c0;
             C1[0]=C1[0]+r0c1; C1[1]=C1[1]+r1c1;
             C0+=2; C1+=2;
          }
        if (bm & 1) {
             ptrbb = bb;
             r0c0=0; r0c1=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0]; b1=ptrbb[1];
                  a0=ptrba[0];
                  r0c0+=a0*b0; r0c1+=a0*b1;
                  ptrba+=1; ptrbb+=2;
             }
             C0[0]=C0[0]+r0c0; C1[0]=C1[0]+r0c1;
             C0+=1; C1+=1;
          }
        bb = bb + bk*2;
        C  = C  + ldc*2;
     }

   if (bn & 1) {
        C0 = C;
        ptrba = ba;
        for (i=0; i<bm/4; i+=1) {
             ptrbb = bb;
             r0c0=r1c0=r2c0=r3c0=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0];
                  a0=ptrba[0]; a1=ptrba[1]; a2=ptrba[2]; a3=ptrba[3];
                  r0c0+=a0*b0; r1c0+=a1*b0; r2c0+=a2*b0; r3c0+=a3*b0;
                  ptrba+=4; ptrbb+=1;
             }
             C0[0]=C0[0]+r0c0; C0[1]=C0[1]+r1c0;
             C0[2]=C0[2]+r2c0; C0[3]=C0[3]+r3c0;
             C0+=4;
          }
        if (bm & 2) {
             ptrbb = bb;
             r0c0=r1c0=0;
             for (k=0; k<bk; k+=1) {
                  b0=ptrbb[0];
                  a0=ptrba[0]; a1=ptrba[1];
                  r0c0+=a0*b0; r1c0+=a1*b0;
                  ptrba+=2; ptrbb+=1;
             }
             C0[0]=C0[0]+r0c0; C0[1]=C0[1]+r1c0;
             C0+=2;
          }
        if (bm & 1) {
             ptrbb = bb;
             r0c0=0;
             for (k=0; k<bk; k+=1) {
                  r0c0+=ptrba[0]*ptrbb[0];
                  ptrba+=1; ptrbb+=1;
             }
             C0[0]=C0[0]+r0c0;
          }
        bb = bb + bk;
        C  = C  + ldc;
     }
   return 0;
}
