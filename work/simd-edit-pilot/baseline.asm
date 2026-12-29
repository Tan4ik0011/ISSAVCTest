
baseline.o:     file format elf64-x86-64


Disassembly of section .text:

0000000000000000 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)>:
   0:	55                   	push   %rbp
   1:	41 57                	push   %r15
   3:	41 56                	push   %r14
   5:	41 55                	push   %r13
   7:	41 54                	push   %r12
   9:	53                   	push   %rbx
   a:	4c 8b 54 24 38       	mov    0x38(%rsp),%r10
   f:	49 c7 02 00 00 00 00 	movq   $0x0,(%r10)
  16:	4d 85 c9             	test   %r9,%r9
  19:	0f 84 22 01 00 00    	je     141 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x141>
  1f:	4d 85 c0             	test   %r8,%r8
  22:	0f 84 19 01 00 00    	je     141 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x141>
  28:	4d 89 c7             	mov    %r8,%r15
  2b:	49 83 e7 f0          	and    $0xfffffffffffffff0,%r15
  2f:	45 31 db             	xor    %r11d,%r11d
  32:	c5 f9 ef c0          	vpxor  %xmm0,%xmm0,%xmm0
  36:	45 31 f6             	xor    %r14d,%r14d
  39:	eb 21                	jmp    5c <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x5c>
  3b:	0f 1f 44 00 00       	nopl   0x0(%rax,%rax,1)
  40:	48 63 c5             	movslq %ebp,%rax
  43:	49 01 c3             	add    %rax,%r11
  46:	4d 89 1a             	mov    %r11,(%r10)
  49:	48 01 f7             	add    %rsi,%rdi
  4c:	48 01 ca             	add    %rcx,%rdx
  4f:	49 83 c6 01          	add    $0x1,%r14
  53:	4d 39 ce             	cmp    %r9,%r14
  56:	0f 84 e5 00 00 00    	je     141 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x141>
  5c:	49 83 f8 10          	cmp    $0x10,%r8
  60:	73 0e                	jae    70 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x70>
  62:	45 31 ed             	xor    %r13d,%r13d
  65:	31 ed                	xor    %ebp,%ebp
  67:	e9 a1 00 00 00       	jmp    10d <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x10d>
  6c:	0f 1f 40 00          	nopl   0x0(%rax)
  70:	c5 f1 ef c9          	vpxor  %xmm1,%xmm1,%xmm1
  74:	31 c0                	xor    %eax,%eax
  76:	c5 e9 ef d2          	vpxor  %xmm2,%xmm2,%xmm2
  7a:	66 0f 1f 44 00 00    	nopw   0x0(%rax,%rax,1)
  80:	c4 e2 7d 31 1c 07    	vpmovzxbd (%rdi,%rax,1),%ymm3
  86:	c4 e2 7d 31 64 07 08 	vpmovzxbd 0x8(%rdi,%rax,1),%ymm4
  8d:	c4 e2 7d 31 2c 02    	vpmovzxbd (%rdx,%rax,1),%ymm5
  93:	c4 e2 7d 31 74 02 08 	vpmovzxbd 0x8(%rdx,%rax,1),%ymm6
  9a:	c5 e5 fa dd          	vpsubd %ymm5,%ymm3,%ymm3
  9e:	c5 dd fa e6          	vpsubd %ymm6,%ymm4,%ymm4
  a2:	c5 d5 72 e3 08       	vpsrad $0x8,%ymm3,%ymm5
  a7:	c5 cd 72 e4 08       	vpsrad $0x8,%ymm4,%ymm6
  ac:	c5 d5 df fb          	vpandn %ymm3,%ymm5,%ymm7
  b0:	c5 4d df c4          	vpandn %ymm4,%ymm6,%ymm8
  b4:	c5 fd fa db          	vpsubd %ymm3,%ymm0,%ymm3
  b8:	c5 fd fa e4          	vpsubd %ymm4,%ymm0,%ymm4
  bc:	c5 d5 db db          	vpand  %ymm3,%ymm5,%ymm3
  c0:	c5 e5 fe c9          	vpaddd %ymm1,%ymm3,%ymm1
  c4:	c5 f5 fe cf          	vpaddd %ymm7,%ymm1,%ymm1
  c8:	c5 cd db dc          	vpand  %ymm4,%ymm6,%ymm3
  cc:	c5 e5 fe d2          	vpaddd %ymm2,%ymm3,%ymm2
  d0:	c5 bd fe d2          	vpaddd %ymm2,%ymm8,%ymm2
  d4:	48 83 c0 10          	add    $0x10,%rax
  d8:	49 39 c7             	cmp    %rax,%r15
  db:	75 a3                	jne    80 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x80>
  dd:	c5 ed fe c9          	vpaddd %ymm1,%ymm2,%ymm1
  e1:	c4 e3 7d 39 ca 01    	vextracti128 $0x1,%ymm1,%xmm2
  e7:	c5 f1 fe ca          	vpaddd %xmm2,%xmm1,%xmm1
  eb:	c5 f9 70 d1 ee       	vpshufd $0xee,%xmm1,%xmm2
  f0:	c5 f1 fe ca          	vpaddd %xmm2,%xmm1,%xmm1
  f4:	c5 f9 70 d1 55       	vpshufd $0x55,%xmm1,%xmm2
  f9:	c5 f1 fe ca          	vpaddd %xmm2,%xmm1,%xmm1
  fd:	c5 f9 7e cd          	vmovd  %xmm1,%ebp
 101:	4d 89 fd             	mov    %r15,%r13
 104:	4d 39 c7             	cmp    %r8,%r15
 107:	0f 84 33 ff ff ff    	je     40 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x40>
 10d:	41 89 ec             	mov    %ebp,%r12d
 110:	42 0f b6 2c 2f       	movzbl (%rdi,%r13,1),%ebp
 115:	42 0f b6 1c 2a       	movzbl (%rdx,%r13,1),%ebx
 11a:	29 dd                	sub    %ebx,%ebp
 11c:	89 e8                	mov    %ebp,%eax
 11e:	c1 f8 08             	sar    $0x8,%eax
 121:	89 c3                	mov    %eax,%ebx
 123:	f7 d3                	not    %ebx
 125:	21 eb                	and    %ebp,%ebx
 127:	f7 dd                	neg    %ebp
 129:	21 c5                	and    %eax,%ebp
 12b:	44 01 e5             	add    %r12d,%ebp
 12e:	01 dd                	add    %ebx,%ebp
 130:	49 83 c5 01          	add    $0x1,%r13
 134:	41 89 ec             	mov    %ebp,%r12d
 137:	4d 39 e8             	cmp    %r13,%r8
 13a:	75 d4                	jne    110 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x110>
 13c:	e9 ff fe ff ff       	jmp    40 <Simd::Base::AbsDifferenceSum(unsigned char const*, unsigned long, unsigned char const*, unsigned long, unsigned long, unsigned long, unsigned long*)+0x40>
 141:	5b                   	pop    %rbx
 142:	41 5c                	pop    %r12
 144:	41 5d                	pop    %r13
 146:	41 5e                	pop    %r14
 148:	41 5f                	pop    %r15
 14a:	5d                   	pop    %rbp
 14b:	c5 f8 77             	vzeroupper
 14e:	c3                   	ret
